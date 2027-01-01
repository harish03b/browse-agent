# Browse Agent

Browse Agent is a Python-based job application assistant. It searches recent job listings, filters roles that are not suitable, scores matches with Gemini, creates Gmail drafts, and sends a daily digest.

## Features

- Searches LinkedIn, Indeed, and Naukri through `python-jobspy`.
- Scrapes startup job boards for additional opportunities.
- Searches for jobs posted within the configured time window.
- Avoids previously evaluated job URLs.
- Filters senior and location-ineligible listings before AI evaluation.
- Skips listings that require **2+ years of mandatory experience**.
- Scores each remaining job against the candidate's resume and active rules.
- Creates Gmail draft emails for listings that provide a recruiter email.
- Saves portal-only matches and apply links in `data/matched_jobs.csv`.
- Sends or prints a daily job digest.
- Runs automatically through GitHub Actions.

## How It Works

1. Loads candidate settings from `data/config.json`.
2. Loads and extracts text from the configured resume PDF.
3. Syncs active rules from `data/suggestions.md`.
4. Searches job boards for each role and location combination.
5. Removes duplicate and previously seen listings.
6. Pre-filters senior, foreign-only, and region-locked listings.
7. Uses Gemini to evaluate job descriptions against the resume.
8. Keeps jobs that meet the configured minimum match score.
9. Creates a Gmail draft or saves a direct application link.
10. Updates seen-job and matched-job state files.

## Requirements

- Python 3.11 or newer
- A Google Gemini API key
- A Gmail account
- Gmail OAuth credentials
- GitHub Actions or another scheduler for automated runs

Python dependencies are listed in `requirements.txt`.

## Local Setup

```bash
git clone https://github.com/harish03b/browse-agent.git
cd browse-agent
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Create a `.env` file in the repository root:

```env
GEMINI_API_KEY=your_gemini_api_key
```

Place the Gmail OAuth files at:

- `credentials.json`
- `token.json`

Place the candidate resume PDF in `data/` and set `resume_filename` in `data/config.json`.

Gmail OAuth setup is performed by `connectors/gmail_connector.py`. On the first run, a browser may open for account authorization.

## Configuration

Update `data/config.json` to customize the search:

```json
{
  "resume_filename": "Harish_Thakre_9209261859.pdf",
  "target_roles": [
    "Junior Full Stack Developer",
    "MERN Stack Developer",
    "Software Engineer",
    "React Developer",
    "Node.js Developer"
  ],
  "locations": [
    "Pune",
    "Bengaluru",
    "Mumbai",
    "Hyderabad",
    "Ahmedabad",
    "Remote"
  ],
  "hours_old": 24,
  "min_match_score": 70,
  "reminder_email": "recipient@example.com"
}
```

- `resume_filename`: Resume PDF stored in `data/`.
- `target_roles`: Job titles used in search queries.
- `locations`: Locations or `Remote`.
- `hours_old`: Maximum posting age in hours.
- `min_match_score`: Minimum score required before a job is considered a match.
- `reminder_email`: Recipient for the daily digest.

## Experience and Matching Rules

The primary experience rule is maintained in `data/suggestions.md` and parsed into `data/parsed_suggestions.json`.

```text
Skip any job posting that requires 2+ years of mandatory experience.
```

Gemini receives this rule as an active candidate rule and rejects listings that explicitly require 2 or more years of mandatory experience.

The job title pre-filter may also reject obvious senior roles such as Senior, Lead, Staff, Principal, Manager, Director, Architect, or Head of positions.

## Running the Agent

Run a normal dry test without Gmail drafts or email delivery:

```bash
python main.py --dry-run --limit 5
```

Run the complete pipeline:

```bash
python main.py
```

Limit the number of filtered jobs evaluated:

```bash
python main.py --limit 25
```

Useful `main.py` arguments:

- `--dry-run`: Skips Gmail connection, draft creation, digest email, and matched-job updates.
- `--limit N`: Evaluates only the first `N` filtered jobs.

## GitHub Actions

The workflow in `.github/workflows/daily_agent.yml` runs the agent daily at 13:30 UTC and can also be started manually.

Configure these GitHub Actions secrets:

- `GEMINI_API_KEY`
- `GMAIL_CREDENTIALS_JSON`
- `GMAIL_TOKEN_JSON`

The workflow installs dependencies, restores secret-backed files, runs the agent, and commits updated job state back to the repository.

If Gmail authorization expires or is revoked, the workflow cannot open an OAuth browser. Run
`python connectors/gmail_connector.py` locally and complete the Google authorization flow, then
replace the `GMAIL_TOKEN_JSON` Actions secret with the updated `token.json` contents.

## Project Files

| Path | Purpose |
| --- | --- |
| `main.py` | Main job search and application pipeline |
| `connectors/jobspy_connector.py` | LinkedIn, Indeed, and Naukri search |
| `connectors/startup_boards_connector.py` | Startup board job collection |
| `connectors/gemini_connector.py` | Resume extraction, job scoring, and draft generation |
| `connectors/gmail_connector.py` | Gmail authorization, drafts, and digest email |
| `connectors/suggestion_advisor.py` | Parses and applies active candidate rules |
| `data/config.json` | Roles, locations, resume, score, and email settings |
| `data/suggestions.md` | Source candidate profile fields and matching rules |
| `data/parsed_suggestions.json` | Parsed active rules and profile fields |
| `data/seen_jobs.json` | Previously evaluated job URLs |
| `data/matched_jobs.csv` | Saved matched jobs and application links |
| `data/agent_feedback.md` | Generated rule and profile summary |
| `.github/workflows/daily_agent.yml` | Daily and manual workflow schedule |