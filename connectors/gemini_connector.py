import json
import os
import random
import re
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pypdf import PdfReader

load_dotenv()

MODELS_TO_TRY = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
]

DEFAULT_STYLE_GUIDE = (
    "Write concise, polite, direct engineering outreach emails. "
    "Keep paragraphs short, highlight relevant deployed projects, and end with a clean sign-off."
)


def _safe_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def _load_json_safe(path: str, default: Any) -> Any:
    file_path = Path(path)
    if not file_path.exists():
        return default
    try:
        content = file_path.read_text(encoding="utf-8").strip()
        return json.loads(content) if content else default
    except (json.JSONDecodeError, OSError):
        return default


def _parse_json_response(raw_text: str | None) -> dict:
    """Safely parses JSON even if the model wraps it in markdown fences."""
    if not raw_text or not raw_text.strip():
        raise ValueError("Empty response from Gemini.")

    cleaned = raw_text.strip()
    # Strip ```json ... ``` fences if present
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)

    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object, got {type(parsed).__name__}")
    return parsed


def extract_resume_text(resume_path: str) -> str:
    """Extracts plain text from your resume PDF with validation."""
    path = Path(resume_path)
    if not path.exists():
        raise FileNotFoundError(
            f"Resume not found at '{resume_path}'. "
            "Place your resume PDF in data/ and verify 'resume_filename' in data/config.json."
        )
    if path.stat().st_size == 0:
        raise ValueError(f"Resume file '{resume_path}' is empty (0 bytes).")

    try:
        reader = PdfReader(str(path))
        pages = [page.extract_text() or "" for page in reader.pages]
        text = "\n".join(pages).strip()
    except Exception as e:
        raise RuntimeError(f"Failed to read PDF '{resume_path}': {e}") from e

    if not text:
        raise ValueError(
            f"No selectable text found in '{resume_path}'. "
            "Make sure your resume is a text-based PDF, not a scanned image."
        )
    return text


def _call_gemini_json(prompt: str, max_retries: int = 2) -> dict:
    """Calls Gemini with JSON output, retry/backoff on transient errors, and model fallback."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise ValueError("GEMINI_API_KEY is missing in your .env file.")

    client = genai.Client(api_key=api_key)
    last_error: Exception | None = None

    for model_name in MODELS_TO_TRY:
        for attempt in range(1, max_retries + 1):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json"
                    ),
                )
                return _parse_json_response(getattr(response, "text", None))
            except Exception as e:
                last_error = e
                err_str = str(e).upper()
                is_transient = any(
                    code in err_str
                    for code in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "DEADLINE_EXCEEDED", "TIMEOUT")
                )
                is_bad_json = isinstance(e, (json.JSONDecodeError, ValueError))

                if (is_transient or is_bad_json) and attempt < max_retries:
                    wait = round(2.5 * attempt + random.uniform(0.5, 1.5), 1)
                    print(f"  {model_name} transient issue (attempt {attempt}/{max_retries}), retrying in {wait}s...")
                    time.sleep(wait)
                else:
                    print(f"  {model_name} failed ({e}), trying next model...")
                    break

    raise RuntimeError(f"All Gemini models failed. Last error: {last_error}")


def evaluate_job(
    job: dict,
    resume_text: str,
    active_rules: list[str] | None = None,
    profile_fields: dict | None = None,
) -> dict:
    """Scores a job (0-100) against the user's resume and active rules."""
    if not isinstance(job, dict):
        return {
            "match_score": 0,
            "should_apply": False,
            "reason": "Invalid job payload.",
            "key_matching_skills": [],
        }

    rules_block = "\n".join(f"- {r}" for r in (active_rules or []) if _safe_str(r)) or "None"
    profile_block = json.dumps(profile_fields or {}, indent=2)

    title = _safe_str(job.get("title"), "Unknown Role")
    company = _safe_str(job.get("company"), "Unknown Company")
    location = _safe_str(job.get("location"), "Unknown Location")
    site = _safe_str(job.get("site"), "unknown")
    description = _safe_str(job.get("description"), "No description provided.")[:3000]

    prompt = f"""
You are a strict technical recruiter evaluating whether a candidate should apply to a job.
Return ONLY valid JSON with this exact schema:
{{
  "match_score": 0,
  "should_apply": false,
  "reason": "1-2 sentence explanation",
  "key_matching_skills": ["skill1", "skill2"]
}}

Scoring Rules:
- Check the Candidate's Active Rules FIRST. If a job violates a hard rule (e.g., requires 3+ years of mandatory experience), set "should_apply": false and "match_score" below 40.
- If the job description is missing or very short (e.g., LinkedIn title-only listing), score based on job title, seniority, and location fit.

Candidate's Active Rules:
{rules_block}

Candidate's Extra Profile Fields:
{profile_block}

Candidate's Resume:
---
{resume_text[:6000]}
---

Job Listing:
- Title: {title}
- Company: {company}
- Location: {location}
- Site: {site}
- Description:
{description}
"""
    try:
        result = _call_gemini_json(prompt)

        # Sanitize and clamp score to 0..100
        raw_score = result.get("match_score", 0)
        try:
            score = max(0, min(100, int(float(raw_score))))
        except (TypeError, ValueError):
            score = 0

        # Sanitize boolean
        raw_apply = result.get("should_apply", False)
        if isinstance(raw_apply, str):
            should_apply = raw_apply.strip().lower() == "true"
        else:
            should_apply = bool(raw_apply)

        # Sanitize skills list
        raw_skills = result.get("key_matching_skills", [])
        if isinstance(raw_skills, str):
            skills = [s.strip() for s in raw_skills.split(",") if s.strip()]
        elif isinstance(raw_skills, list):
            skills = [_safe_str(s) for s in raw_skills if _safe_str(s)]
        else:
            skills = []

        return {
            "match_score": score,
            "should_apply": should_apply,
            "reason": _safe_str(result.get("reason"), "No reason provided."),
            "key_matching_skills": skills,
        }
    except Exception as e:
        return {
            "match_score": 0,
            "should_apply": False,
            "reason": f"Evaluation error: {e}",
            "key_matching_skills": [],
        }


def draft_application_email(
    job: dict,
    resume_text: str,
    style_guide: str,
    active_rules: list[str] | None = None,
    profile_fields: dict | None = None,
) -> dict:
    """Drafts a personalized application email matching the user's writing style."""
    rules_block = "\n".join(f"- {r}" for r in (active_rules or []) if _safe_str(r)) or "None"
    profile_block = json.dumps(profile_fields or {}, indent=2)
    effective_style = _safe_str(style_guide, DEFAULT_STYLE_GUIDE)

    title = _safe_str(job.get("title"), "Software Engineer")
    company = _safe_str(job.get("company"), "your team")
    location = _safe_str(job.get("location"), "")
    description = _safe_str(job.get("description"), "No description provided.")[:2500]

    prompt = f"""
Draft a concise, authentic job application email for the candidate below.
Return ONLY valid JSON with this exact schema:
{{
  "subject": "Email subject line",
  "body": "Plain text email body (no markdown formatting, no asterisks)"
}}

Strict Requirements:
1. Follow the candidate's Writing Style Guide closely (tone, greeting, length, sign-off).
2. Follow all Active Rules (such as mentioning relevant deployed projects from the resume).
3. Keep it natural and human—avoid generic AI cliches like "I am thrilled to apply" or "delve into".
4. Reference that the resume is attached.

Writing Style Guide:
---
{effective_style[:3000]}
---

Active Rules:
{rules_block}

Extra Profile Fields:
{profile_block}

Candidate's Resume:
---
{resume_text[:6000]}
---

Target Job:
- Role: {title}
- Company: {company}
- Location: {location}
- Description:
{description}
"""
    try:
        result = _call_gemini_json(prompt)
        subject = _safe_str(result.get("subject"), f"Application for {title} - {company}")
        body = _safe_str(result.get("body"))
        if not body:
            raise ValueError("Gemini returned an empty email body.")
        return {"success": True, "subject": subject, "body": body, "error": ""}
    except Exception as e:
        return {
            "success": False,
            "subject": f"Application for {title}",
            "body": "",
            "error": str(e),
        }


if __name__ == "__main__":
    config = _load_json_safe("data/config.json", {})
    resume_file = Path("data") / config.get("resume_filename", "resume.pdf")
    resume_text = extract_resume_text(str(resume_file))

    suggestions = _load_json_safe("data/parsed_suggestions.json", {})
    style_path = Path("data/writing_style.md")
    style_guide = (
        style_path.read_text(encoding="utf-8")
        if style_path.exists()
        else DEFAULT_STYLE_GUIDE
    )

    sample_job = {
        "title": "Junior Full Stack Developer (MERN)",
        "company": "Acme Tech",
        "location": "Pune, India",
        "site": "indeed",
        "description": (
            "Looking for a fresher or 0-1 year experienced Full Stack Developer "
            "skilled in React.js, Node.js, Express.js, MongoDB, and REST APIs."
        ),
    }

    score = evaluate_job(
        sample_job,
        resume_text,
        suggestions.get("active_rules", []),
        suggestions.get("profile_fields", {}),
    )
    print("Match Evaluation:", json.dumps(score, indent=2))

    if score["should_apply"]:
        draft = draft_application_email(
            sample_job,
            resume_text,
            style_guide,
            suggestions.get("active_rules", []),
            suggestions.get("profile_fields", {}),
        )
        if draft["success"]:
            print("\n--- DRAFTED EMAIL ---")
            print(f"Subject: {draft['subject']}\n")
            print(draft["body"])
        else:
            print(f"\nDrafting failed safely: {draft['error']}")