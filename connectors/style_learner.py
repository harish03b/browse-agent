import os
from pathlib import Path
from dotenv import load_dotenv
from google import genai

from connectors.gmail_connector import get_gmail_service, get_sent_emails

load_dotenv()

MODELS_TO_TRY = ["gemini-3.5-flash-lite", "gemini-3.8-flash"]


def learn_writing_style(
    output_path: str = "data/writing_style.md",
    max_emails: int = 15,
    force_refresh: bool = False,
) -> str:
    style_file = Path(output_path)
    if style_file.exists() and style_file.read_text(encoding="utf-8").strip() and not force_refresh:
        print(f"Loaded cached writing style from {output_path}")
        return style_file.read_text(encoding="utf-8")

    service = get_gmail_service()
    # Prioritize job/application/internship emails; fall back to any recent sent emails
    sent = get_sent_emails(
        service,
        query="in:sent (application OR resume OR role OR developer OR intern OR hiring)",
        max_results=max_emails,
    )
    if len(sent) < 3:
        sent = get_sent_emails(service, query="in:sent", max_results=max_emails)

    if not sent:
        fallback = "Write concise, polite, direct engineering outreach emails. Keep paragraphs short, highlight relevant projects, and end with a clean sign-off."
        style_file.write_text(fallback, encoding="utf-8")
        return fallback

    samples = "\n\n---\n\n".join(
        f"Subject: {e['subject']}\nBody:\n{e['body']}" for e in sent
    )

    prompt = f"""
Analyze these sent emails written by the user and create a concise, actionable Writing Style Guide
that an AI can follow to draft job application emails that sound authentically like them.

Include:
1. **Tone & Voice** (e.g., direct, warm, formal, enthusiastic)
2. **Typical Greeting & Sign-off** (exact phrasing patterns)
3. **Structure & Length** (how many paragraphs, how they introduce themselves and their projects)
4. **Phrases to Use / Avoid**

Sent Email Samples:
---
{samples[:12000]}
---
"""

    client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
    for model_name in MODELS_TO_TRY:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
            )
            style_guide = response.text or ""
            style_file.write_text(style_guide, encoding="utf-8")
            print(f"Saved writing style guide using {model_name} -> {output_path}")
            return style_guide
        except Exception as e:
            print(f"{model_name} failed ({e}), trying next...")

    raise RuntimeError("All Gemini models failed while learning writing style.")


if __name__ == "__main__":
    print(learn_writing_style(force_refresh=True))