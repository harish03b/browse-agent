import json
import os
from pathlib import Path
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

CAPABILITIES_CONTEXT = """
Current Agent Stack & Capabilities:
- Job Boards: LinkedIn, Naukri, Indeed, Glassdoor via python-jobspy (2h-48h window, 5-6 locations).
- Company Career Pages: HTTP/BeautifulSoup scraper + Browser Use Cloud fallback.
- Email: Official Gmail API (read Sent/Inbox, create Drafts with resume attached, send evening reminder). Never auto-sends.
- AI Brain: Gemini API (resume matching, style learning, email drafting, parsing extra profile fields).
- Scheduler: GitHub Actions (daily free cron).
- Limitations: Cannot bypass paywalls, auto-solve CAPTCHAs, or send WhatsApp/SMS without paid APIs.
"""

MODELS_TO_TRY = ["gemini-3.5-flash-lite", "gemini-3.8-flash"]


def _render_markdown(data: dict) -> str:
    lines = ["### 1. Auto-Applied Profile Fields"]
    for k, v in data.get("profile_fields", {}).items():
        lines.append(f"- **{k}:** {v}")

    lines.append("\n### 2. Active Rules")
    for rule in data.get("active_rules", []):
        lines.append(f"- {rule}")

    lines.append("\n### 3. Feasibility & Workarounds")
    for item in data.get("feasibility", []):
        icon = "✅" if item.get("possible") else "⚠️"
        lines.append(f"- {icon} **{item.get('suggestion')}**")
        if item.get("workaround"):
            lines.append(f"  - *Workaround:* {item['workaround']}")

    return "\n".join(lines) + "\n"


def review_suggestions(
    suggestions_path: str = "data/suggestions.md",
    parsed_json_path: str = "data/parsed_suggestions.json",
    feedback_md_path: str = "data/agent_feedback.md",
) -> dict:
    suggestions_file = Path(suggestions_path)
    json_file = Path(parsed_json_path)

    if not suggestions_file.exists() or not suggestions_file.read_text(encoding="utf-8").strip():
        return {"profile_fields": {}, "active_rules": [], "feasibility": []}

    suggestions_text = suggestions_file.read_text(encoding="utf-8")
    client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

    prompt = f"""
Review the user's suggestions.md against our system capabilities and return ONLY valid JSON matching this exact structure:
{{
  "profile_fields": {{"Field Name": "Value"}},
  "active_rules": ["Concise rule for job filtering or email drafting"],
  "feasibility": [
    {{
      "suggestion": "The user's feature/behavior suggestion",
      "possible": true,
      "workaround": ""
    }}
  ]
}}

{CAPABILITIES_CONTEXT}

User's suggestions.md:
---
{suggestions_text}
---
"""

    for model_name in MODELS_TO_TRY:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json"
                ),
            )
            parsed = json.loads(response.text)
            json_file.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
            Path(feedback_md_path).write_text(_render_markdown(parsed), encoding="utf-8")
            print(f"Synced suggestions using {model_name} -> {parsed_json_path}")
            return parsed
        except Exception as e:
            print(f"{model_name} failed ({e}), trying next...")

    # Graceful fallback so the daily pipeline never breaks
    if json_file.exists():
        print("Warning: All models unavailable. Falling back to cached parsed_suggestions.json.")
        return json.loads(json_file.read_text(encoding="utf-8"))

    return {"profile_fields": {}, "active_rules": [], "feasibility": []}


if __name__ == "__main__":
    result = review_suggestions()
    print(Path("data/agent_feedback.md").read_text(encoding="utf-8"))