import base64
import json
import mimetypes
import os
import re
from email.message import EmailMessage
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.send",
]


def get_gmail_service(
    credentials_path: str = "credentials.json",
    token_path: str = "token.json",
):
    """Authenticates with Gmail API (supports Codespaces + GitHub Actions)."""
    creds = None
    token_file = Path(token_path)

    # 1. Support GitHub Actions secret (GMAIL_TOKEN_JSON)
    if os.getenv("GMAIL_TOKEN_JSON"):
        creds = Credentials.from_authorized_user_info(
            json.loads(os.environ["GMAIL_TOKEN_JSON"]), SCOPES
        )
    elif token_file.exists():
        creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)

    # 2. Refresh or run first-time OAuth flow
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not Path(credentials_path).exists():
                raise FileNotFoundError(
                    "Missing credentials.json in root folder. "
                    "Download your Desktop OAuth JSON from Google Cloud Console."
                )
            flow = InstalledAppFlow.from_client_secrets_file(
                credentials_path, SCOPES, redirect_uri="http://localhost"
            )
            auth_url, _ = flow.authorization_url(
                access_type="offline", prompt="consent"
            )
            print("\n1. Open this URL in your browser and approve access:\n")
            print(auth_url)
            print(
                "\n2. After approving, your browser will redirect to a blank/error "
                "'http://localhost/?...' page. Copy that ENTIRE URL from the address bar."
            )
            redirect_response = input("\n3. Paste the full redirect URL here: ").strip()
            os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
            flow.fetch_token(authorization_response=redirect_response)
            creds = flow.credentials

        # Save token locally (ignored by git)
        if not os.getenv("GMAIL_TOKEN_JSON"):
            token_file.write_text(creds.to_json(), encoding="utf-8")

    return build("gmail", "v1", credentials=creds)


def _extract_plain_text(payload: dict) -> str:
    """Recursively extracts plain text from a Gmail message payload."""
    if payload.get("mimeType") == "text/plain" and payload.get("body", {}).get("data"):
        return base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", errors="ignore")
    for part in payload.get("parts", []):
        text = _extract_plain_text(part)
        if text:
            return text
    return ""


def get_sent_emails(service, query: str = "in:sent", max_results: int = 15) -> list[dict]:
    """Fetches recent sent emails so Gemini can learn your writing style."""
    results = service.users().messages().list(
        userId="me", q=query, maxResults=max_results
    ).execute()
    messages = results.get("messages", [])
    sent_list = []

    for msg in messages:
        detail = service.users().messages().get(userId="me", id=msg["id"], format="full").execute()
        headers = {h["name"].lower(): h["value"] for h in detail["payload"].get("headers", [])}
        body = _extract_plain_text(detail["payload"]).strip()
        if body:
            sent_list.append({
                "to": headers.get("to", ""),
                "subject": headers.get("subject", ""),
                "body": body[:2000],
            })
    return sent_list


def extract_hr_emails_from_inbox(service, max_results: int = 30) -> list[str]:
    """Scans recent inbox messages for HR/recruiter/careers email addresses."""
    query = "(HR OR recruiter OR careers OR hiring OR interview OR application)"
    results = service.users().messages().list(
        userId="me", q=query, maxResults=max_results
    ).execute()
    found = set()
    email_regex = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")

    for msg in results.get("messages", []):
        detail = service.users().messages().get(
            userId="me", id=msg["id"], format="metadata", metadataHeaders=["From", "Reply-To"]
        ).execute()
        for header in detail["payload"].get("headers", []):
            for match in email_regex.findall(header["value"]):
                addr = match.lower()
                if not any(skip in addr for skip in ["noreply", "no-reply", "notifications", "linkedin.com", "naukri.com"]):
                    found.add(addr)
    return sorted(found)


def create_draft(
    service,
    to_email: str,
    subject: str,
    body: str,
    attachment_path: str | None = None,
) -> dict:
    """Creates a Gmail Draft (never auto-sends) with your resume attached."""
    message = EmailMessage()
    message["To"] = to_email
    message["Subject"] = subject
    message.set_content(body)

    if attachment_path and Path(attachment_path).exists():
        file_path = Path(attachment_path)
        ctype, _ = mimetypes.guess_type(str(file_path))
        maintype, subtype = (ctype or "application/pdf").split("/", 1)
        message.add_attachment(
            file_path.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=file_path.name,  # Preserves your exact resume filename
        )

    encoded = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
    draft = service.users().drafts().create(
        userId="me", body={"message": {"raw": encoded}}
    ).execute()
    return draft


def send_reminder_email(service, to_email: str, subject: str, body: str) -> dict:
    """Sends your evening digest reminder email."""
    message = EmailMessage()
    message["To"] = to_email
    message["Subject"] = subject
    message.set_content(body)

    encoded = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
    return service.users().messages().send(
        userId="me", body={"raw": encoded}
    ).execute()


if __name__ == "__main__":
    svc = get_gmail_service()
    profile = svc.users().getProfile(userId="me").execute()
    print(f"Connected to Gmail as: {profile['emailAddress']}")
    hr_found = extract_hr_emails_from_inbox(svc, max_results=10)
    print(f"Sample HR/recruiter emails found in inbox: {hr_found[:5]}")