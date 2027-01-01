import argparse
import csv
import json
import re
import time
from datetime import datetime
from pathlib import Path

from connectors.gemini_connector import (
    DEFAULT_STYLE_GUIDE,
    draft_application_email,
    evaluate_job,
    extract_resume_text,
)
from connectors.gmail_connector import (
    create_draft,
    get_gmail_service,
    send_reminder_email,
)
from connectors.jobspy_connector import fetch_recent_jobs
from connectors.startup_boards_connector import fetch_startup_jobs
from connectors.style_learner import learn_writing_style
from connectors.suggestion_advisor import review_suggestions

EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
MATCHED_CSV_PATH = "data/matched_jobs.csv"
CSV_HEADERS = [
    "Date",
    "Score",
    "Application Type",
    "Title",
    "Company",
    "Location",
    "Source",
    "Matching Skills",
    "Reason",
    "Recruiter Email",
    "Apply Link",
]

# Pre-filter patterns (evaluated locally in less than 1ms before calling Gemini)
SENIOR_TITLE_REGEX = re.compile(
    r"(?:\b(?:senior|lead|staff|principal|manager|director|architect|head of|vp|chief|avp|sde[- ]?[23]|ii|iii|iv)\b|\bsr\.?(?:\s|$))",
    re.IGNORECASE,
)
INDIA_LOC_REGEX = re.compile(
    r"\b(india|pune|bengaluru|bangalore|mumbai|hyderabad|ahmedabad|delhi|ncr|noida|gurgaon|gurugram|chennai|kolkata|nashik|maharashtra|karnataka|telangana|gujarat|mh|ka|ts|gj|dl|tn)\b",
    re.IGNORECASE,
)
FOREIGN_ONLY_REGEX = re.compile(
    r"\b(us|usa|united states|san francisco|new york|nyc|seattle|austin|boston|chicago|los angeles|bay area|redmond|bellevue|fort worth|uk|united kingdom|london|canada|toronto|europe|germany|berlin|australia|singapore|dubai)\b",
    re.IGNORECASE,
)
RESTRICTED_REMOTE_REGEX = re.compile(
    r"(remote\s*\(us\)|us\s*remote|remote\s*-\s*us|remote,\s*us|us\s*/\s*remote|uk\s*remote|eu\s*remote)",
    re.IGNORECASE,
)


def _load_json(path: str, default):
    file_path = Path(path)
    if not file_path.exists():
        return default
    try:
        text = file_path.read_text(encoding="utf-8").strip()
        return json.loads(text) if text else default
    except (json.JSONDecodeError, OSError):
        return default


def _save_json(path: str, data) -> None:
    Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")


def _extract_valid_email(raw_emails: str) -> str | None:
    """Returns the first valid non-noreply email address from a job listing."""
    if not raw_emails or str(raw_emails).lower() in ("none", "nan", "[]"):
        return None
    for match in EMAIL_REGEX.findall(str(raw_emails)):
        addr = match.lower()
        if not any(skip in addr for skip in ("noreply", "no-reply", "donotreply")):
            return addr
    return None


def _dedupe_jobs(jobs: list[dict]) -> list[dict]:
    """Removes duplicate job listings across multiple connectors by URL."""
    unique = []
    seen = set()
    for job in jobs:
        url = str(job.get("job_url", "") or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        unique.append(job)
    return unique


def _prefilter_skip_reason(job: dict) -> str | None:
    """Returns a skip reason if the job is obviously senior or non-India/non-global-remote."""
    title = str(job.get("title", "") or "").strip()
    location = str(job.get("location", "") or "").strip()

    if SENIOR_TITLE_REGEX.search(title):
        return f"seniority title ({title})"

    if location and not INDIA_LOC_REGEX.search(location):
        loc_lower = location.lower()
        if "remote" in loc_lower:
            if RESTRICTED_REMOTE_REGEX.search(location) or FOREIGN_ONLY_REGEX.search(location):
                return f"region-locked remote ({location})"
        elif FOREIGN_ONLY_REGEX.search(location):
            return f"non-India location ({location})"

    return None


def _append_matched_jobs_csv(
    csv_path: str,
    drafts_created: list[dict],
    portal_matches: list[dict],
) -> int:
    """Appends new matched jobs to a single CSV file without duplicating URLs."""
    path = Path(csv_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    existing_urls = set()
    file_exists = path.exists() and path.stat().st_size > 0
    if file_exists:
        try:
            with open(path, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    url = (row.get("Apply Link") or "").strip()
                    if url:
                        existing_urls.add(url)
        except OSError:
            pass

    today_str = datetime.now().strftime("%Y-%m-%d")
    rows_to_add = []

    for item in drafts_created:
        url = str(item.get("job_url", "") or "").strip()
        if url and url in existing_urls:
            continue
        existing_urls.add(url)
        rows_to_add.append({
            "Date": today_str,
            "Score": item.get("score", ""),
            "Application Type": "Gmail Draft Created",
            "Title": item.get("title", ""),
            "Company": item.get("company", ""),
            "Location": item.get("location", ""),
            "Source": item.get("site", ""),
            "Matching Skills": ", ".join(item.get("skills", [])),
            "Reason": item.get("reason", ""),
            "Recruiter Email": item.get("to_email", ""),
            "Apply Link": url,
        })

    for item in portal_matches:
        url = str(item.get("job_url", "") or "").strip()
        if url and url in existing_urls:
            continue
        existing_urls.add(url)
        rows_to_add.append({
            "Date": today_str,
            "Score": item.get("score", ""),
            "Application Type": "Apply via Portal Link",
            "Title": item.get("title", ""),
            "Company": item.get("company", ""),
            "Location": item.get("location", ""),
            "Source": item.get("site", ""),
            "Matching Skills": ", ".join(item.get("skills", [])),
            "Reason": item.get("reason", ""),
            "Recruiter Email": "",
            "Apply Link": url,
        })

    with open(path, "a", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_HEADERS)
        if not file_exists:
            writer.writeheader()
        for row in rows_to_add:
            writer.writerow(row)

    return len(rows_to_add)


def _build_digest_body(
    total_scanned: int,
    prefiltered_count: int,
    drafts_created: list[dict],
    portal_matches: list[dict],
    feedback_text: str,
) -> str:
    today = datetime.now().strftime("%d %b %Y")
    lines = [
        f"Job Agent Daily Digest — {today}",
        "=" * 45,
        f"New jobs evaluated by AI: {total_scanned}",
        f"Auto-skipped locally (senior/non-India): {prefiltered_count}",
        f"Gmail Drafts created (ready to review & send): {len(drafts_created)}",
        f"Top portal jobs to apply directly: {len(portal_matches)}",
        "Attached: matched_jobs.csv (all saved job details and apply links)",
        "",
    ]

    if drafts_created:
        lines.append("1. GMAIL DRAFTS READY IN YOUR DRAFTS FOLDER")
        lines.append("-" * 45)
        for item in drafts_created:
            lines.append(
                f"- [{item['score']}/100] {item['title']} @ {item['company']} ({item['location']}) [{item['site']}]\n"
                f"  To: {item['to_email']}\n"
                f"  Why: {item['reason']}\n"
                f"  Link: {item['job_url']}\n"
            )

    if portal_matches:
        lines.append("2. TOP PORTAL MATCHES (APPLY VIA LINK)")
        lines.append("-" * 45)
        for item in portal_matches:
            lines.append(
                f"- [{item['score']}/100] {item['title']} @ {item['company']} ({item['location']}) [{item['site']}]\n"
                f"  Skills: {', '.join(item['skills'])}\n"
                f"  Why: {item['reason']}\n"
                f"  Apply: {item['job_url']}\n"
            )

    if not drafts_created and not portal_matches:
        lines.append("No high-scoring matches met your threshold today.")

    if feedback_text.strip():
        lines.append("\n3. AGENT SUGGESTIONS & RULES STATUS")
        lines.append("-" * 45)
        lines.append(feedback_text.strip())

    return "\n".join(lines)


def run_pipeline(limit: int | None = None, dry_run: bool = False) -> None:
    print("=== Starting Job Application Agent ===")

    # 1. Load config & sync suggestions
    config = _load_json("data/config.json", {})
    min_score = int(config.get("min_match_score", 70))
    reminder_email = config.get("reminder_email", "").strip()
    resume_path = Path("data") / config.get("resume_filename", "resume.pdf")

    print("[1/5] Syncing suggestions & rules...")
    suggestions = review_suggestions()
    active_rules = suggestions.get("active_rules", [])
    profile_fields = suggestions.get("profile_fields", {})

    # 2. Load resume & writing style
    print("[2/5] Loading resume and writing style...")
    resume_text = extract_resume_text(str(resume_path))
    style_path = Path("data/writing_style.md")
    if style_path.exists() and style_path.read_text(encoding="utf-8").strip():
        style_guide = style_path.read_text(encoding="utf-8")
    else:
        try:
            style_guide = learn_writing_style()
        except Exception as e:
            print(f"  Warning: Could not learn style ({e}). Using default style.")
            style_guide = DEFAULT_STYLE_GUIDE

    # 3. Connect to Gmail (unless dry-run)
    gmail_service = None
    if not dry_run:
        print("[3/5] Connecting to Gmail...")
        try:
            gmail_service = get_gmail_service()
        except Exception as e:
            print(f"  Warning: Gmail unavailable ({e}). Continuing without drafts or reminder email.")
    else:
        print("[3/5] Dry-run enabled: skipping Gmail connection.")

    # 4. Scrape job boards + startup boards
    print("[4/5] Scanning job boards & startup boards...")
    raw_jobs = []
    try:
        raw_jobs.extend(fetch_recent_jobs(results_per_query=4 if limit else 6))
    except Exception as e:
        print(f"  Warning: JobSpy scan failed ({e}). Continuing with startup boards...")

    try:
        raw_jobs.extend(fetch_startup_jobs())
    except Exception as e:
        print(f"  Warning: Startup boards scan failed ({e}). Continuing with collected jobs...")

    raw_jobs = _dedupe_jobs(raw_jobs)

    seen_urls = _load_json("data/seen_jobs.json", [])
    seen_set = set(seen_urls)

    # Local pre-filter before calling Gemini
    jobs = []
    prefiltered_count = 0
    for job in raw_jobs:
        skip_reason = _prefilter_skip_reason(job)
        if skip_reason:
            prefiltered_count += 1
            url = str(job.get("job_url", "") or "").strip()
            if url and url not in seen_set and not dry_run:
                seen_set.add(url)
                seen_urls.append(url)
            continue
        jobs.append(job)

    if prefiltered_count and not dry_run:
        _save_json("data/seen_jobs.json", seen_urls)

    print(
        f"  Pre-filter kept {len(jobs)} relevant jobs "
        f"(auto-skipped {prefiltered_count} senior/non-India listings)."
    )

    if limit:
        jobs = jobs[:limit]
        print(f"  --limit active: evaluating first {len(jobs)} filtered jobs.")

    drafts_created = []
    portal_matches = []

    # 5. Evaluate & draft
    print(f"[5/5] Evaluating {len(jobs)} jobs (min score: {min_score})...")
    for idx, job in enumerate(jobs, start=1):
        title = job.get("title", "Unknown")
        company = job.get("company", "Unknown")
        site = job.get("site", "unknown")
        url = job.get("job_url", "")

        print(f"  [{idx}/{len(jobs)}] Checking: {title} @ {company} [{site}]...")
        eval_result = evaluate_job(job, resume_text, active_rules, profile_fields)
        score = eval_result["match_score"]
        should_apply = eval_result["should_apply"]
        print(f"    -> Score: {score}/100 | Apply: {should_apply} | {eval_result['reason']}")

        if should_apply and score >= min_score:
            target_email = _extract_valid_email(job.get("emails", ""))
            if target_email:
                draft_data = draft_application_email(
                    job, resume_text, style_guide, active_rules, profile_fields
                )
                if draft_data["success"]:
                    if not dry_run and gmail_service:
                        create_draft(
                            gmail_service,
                            to_email=target_email,
                            subject=draft_data["subject"],
                            body=draft_data["body"],
                            attachment_path=str(resume_path),
                        )
                        draft_status = f"Gmail Draft created for {target_email}"
                    elif not dry_run:
                        draft_status = f"Gmail unavailable; application match saved for {target_email}"
                    else:
                        draft_status = f"Dry-run: Gmail draft preview prepared for {target_email}"
                    drafts_created.append({
                        "title": title,
                        "company": company,
                        "location": job.get("location", ""),
                        "site": site,
                        "score": score,
                        "skills": eval_result["key_matching_skills"],
                        "reason": eval_result["reason"],
                        "to_email": target_email,
                        "job_url": url,
                    })
                    print(f"    -> {draft_status}")
            else:
                portal_matches.append({
                    "title": title,
                    "company": company,
                    "location": job.get("location", ""),
                    "site": site,
                    "score": score,
                    "reason": eval_result["reason"],
                    "skills": eval_result["key_matching_skills"],
                    "job_url": url,
                })

        # Save progress incrementally so crashes never lose state
        if url and url not in seen_set and not dry_run:
            seen_set.add(url)
            seen_urls.append(url)
            _save_json("data/seen_jobs.json", seen_urls)

        time.sleep(1.5)

    # Sort matches highest score first
    drafts_created.sort(key=lambda x: x["score"], reverse=True)
    portal_matches.sort(key=lambda x: x["score"], reverse=True)

    # Save matched jobs to data/matched_jobs.csv
    attachment_to_send = None
    if not dry_run:
        added_rows = _append_matched_jobs_csv(MATCHED_CSV_PATH, drafts_created, portal_matches)
        print(f"Saved {added_rows} new matched job(s) to {MATCHED_CSV_PATH}")
        attachment_to_send = MATCHED_CSV_PATH

    # Send evening digest with matched_jobs.csv attached
    feedback_path = Path("data/agent_feedback.md")
    feedback_text = feedback_path.read_text(encoding="utf-8") if feedback_path.exists() else ""
    digest_body = _build_digest_body(
        len(jobs), prefiltered_count, drafts_created, portal_matches, feedback_text
    )
    digest_subject = f"Job Agent Digest: {len(drafts_created)} Drafts & {len(portal_matches)} Top Matches"

    if dry_run:
        print("\n=== DRY RUN DIGEST PREVIEW ===\n")
        print(digest_body)
    elif reminder_email and gmail_service:
        send_reminder_email(
            gmail_service,
            reminder_email,
            digest_subject,
            digest_body,
            attachment_path=attachment_to_send,
        )
        print(f"\nDigest email + {MATCHED_CSV_PATH} sent to {reminder_email}!")
    else:
        print("\nNo reminder_email set in data/config.json. Printing digest:\n")
        print(digest_body)

    print("=== Pipeline Complete ===")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Automated Job Application Agent")
    parser.add_argument("--limit", type=int, default=None, help="Max jobs to evaluate (great for testing)")
    parser.add_argument("--dry-run", action="store_true", help="Run without creating Gmail drafts or sending emails")
    args = parser.parse_args()

    run_pipeline(limit=args.limit, dry_run=args.dry_run)