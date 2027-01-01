import base64
import mimetypes
import sys
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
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
    """Authenticates with Gmail API, refreshing or regenerating token.json as needed."""
    creds = None
    token_file = Path(token_path)
    creds_file = Path(credentials_path)

    if token_file.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
        except Exception as e:
            print(f"  Warning: Could not read {token_path} ({e}). Re-authenticating...")
            creds = None

    refresh_error = None
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as e:
                print(f"  Warning: Token refresh failed ({e}).")
                refresh_error = e
                creds = None

        if not creds or not creds.valid:
            if not creds_file.exists():
                raise FileNotFoundError(
                    f"Missing '{credentials_path}'. Download your OAuth client JSON from Google Cloud Console."
                )
            if not sys.stdin.isatty():
                raise RuntimeError(
                    "Gmail authentication is missing or expired, and this process cannot open an "
                    "interactive OAuth flow. Run `python connectors/gmail_connector.py` locally, "
                    "complete Google authorization, then update the GMAIL_TOKEN_JSON GitHub Actions "
                    "secret with the contents of token.json."
                ) from refresh_error
            flow = InstalledAppFlow.from_client_secrets_file(str(creds_file), SCOPES)
            creds = flow.run_local_server(port=0)

        token_file.write_text(creds.to_json(), encoding="utf-8")

    return build("gmail", "v1", credentials=creds)


def _decode_base64_text(data: str | None) -> str:
    """Safely decodes Gmail base64url-encoded body data."""
    if not data:
        return ""
    try:
        padded = data + "=" * (-len(data) % 4)
        return base64.urlsafe_b64decode(padded.encode("utf-8")).decode("utf-8", errors="ignore").strip()
    except Exception:
        return ""


def _extract_plain_body(payload: dict) -> str:
    """Recursively extracts plain-text content from a Gmail message payload."""
    if not isinstance(payload, dict):
        return ""

    mime_type = payload.get("mimeType", "")
    body_data = payload.get("body", {}).get("data")
    if mime_type == "text/plain" and body_data:
        return _decode_base64_text(body_data)

    for part in payload.get("parts", []) or []:
        text = _extract_plain_body(part)
        if text:
            return text

    if body_data:
        return _decode_base64_text(body_data)
    return ""


def get_sent_emails(service, max_results: int = 15) -> list[dict]:
    """Fetches recent sent emails for writing style analysis."""
    try:
        resp = (
            service.users()
            .messages()
            .list(userId="me", labelIds=["SENT"], maxResults=max_results)
            .execute()
        )
    except Exception as e:
        print(f"  Warning: Could not list sent emails ({e}).")
        return []

    messages = resp.get("messages", []) or []
    sent_emails = []

    for msg in messages:
        msg_id = msg.get("id")
        if not msg_id:
            continue
        try:
            detail = (
                service.users()
                .messages()
                .get(userId="me", id=msg_id, format="full")
                .execute()
            )
            payload = detail.get("payload", {}) or {}
            headers = payload.get("headers", []) or []
            subject = next(
                (h.get("value", "") for h in headers if h.get("name", "").lower() == "subject"),
                "",
            )
            body = _extract_plain_body(payload) or detail.get("snippet", "")
            if body.strip():
                sent_emails.append({"subject": subject.strip(), "body": body.strip()})
        except Exception as e:
            print(f"  Warning: Skipping sent message {msg_id} ({e}).")

    return sent_emails


def _build_mime_message(
    to_email: str,
    subject: str,
    body: str,
    attachment_path: str | None = None,
) -> dict:
    """Builds a base64url-encoded Gmail MIME payload with optional file attachment."""
    recipient = str(to_email or "").strip()
    if not recipient:
        raise ValueError("Recipient email address is required.")

    message = MIMEMultipart()
    message["to"] = recipient
    message["subject"] = str(subject or "Job Application").strip()
    message.attach(MIMEText(str(body or ""), "plain", "utf-8"))

    if attachment_path:
        file_path = Path(attachment_path)
        if file_path.exists() and file_path.is_file() and file_path.stat().st_size > 0:
            mime_type, _ = mimetypes.guess_type(str(file_path))
            main_type, sub_type = (mime_type or "application/octet-stream").split("/", 1)
            with open(file_path, "rb") as f:
                part = MIMEBase(main_type, sub_type)
                part.set_payload(f.read())
            encoders.encode_base64(part)
            part.add_header(
                "Content-Disposition",
                f'attachment; filename="{file_path.name}"',
            )
            message.attach(part)
        else:
            print(
                f"  Warning: Attachment '{attachment_path}' not found or empty. Proceeding without attachment."
            )

    raw = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
    return {"raw": raw}


def create_draft(
    service,
    to_email: str,
    subject: str,
    body: str,
    attachment_path: str | None = None,
):
    """Creates a Gmail Draft (never auto-sends) with optional resume attachment."""
    payload = _build_mime_message(to_email, subject, body, attachment_path)
    return service.users().drafts().create(userId="me", body={"message": payload}).execute()


def send_reminder_email(
    service,
    to_email: str,
    subject: str,
    body: str,
    attachment_path: str | None = None,
):
    """Sends the daily digest email, optionally attaching data/matched_jobs.csv."""
    payload = _build_mime_message(to_email, subject, body, attachment_path)
    return service.users().messages().send(userId="me", body=payload).execute()


if __name__ == "__main__":
    gmail = get_gmail_service()
    profile = gmail.users().getProfile(userId="me").execute()
    print(f"Gmail connected successfully as: {profile.get('emailAddress')}")