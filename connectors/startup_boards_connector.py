import json
import random
import re
import time
from pathlib import Path
from urllib.parse import quote_plus, urljoin

import requests
from bs4 import BeautifulSoup

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]


def _get_headers() -> dict:
    return {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.google.com/",
    }


def _human_pause(min_sec: float = 2.5, max_sec: float = 5.5):
    time.sleep(random.uniform(min_sec, max_sec))


def _load_json(path: str, default):
    file_path = Path(path)
    if not file_path.exists():
        return default
    try:
        return json.loads(file_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


def _normalize_job(
    title: str,
    company: str,
    location: str,
    site: str,
    job_url: str,
    description: str = "",
    date_posted: str = "",
    emails: str = "",
) -> dict:
    return {
        "title": str(title or "").strip(),
        "company": str(company or "Unknown").strip(),
        "location": str(location or "India / Remote").strip(),
        "site": site,
        "job_url": str(job_url or "").strip(),
        "date_posted": str(date_posted or "").strip(),
        "description": str(description or "").strip()[:4000],
        "emails": str(emails or "").strip(),
    }


def scrape_ycombinator(roles: list[str], max_per_role: int = 8) -> list[dict]:
    """Scrapes public Y Combinator (Work at a Startup) job listings."""
    jobs = []
    session = requests.Session()

    for role in roles[:3]:  # Keep request volume light & human-like
        url = f"https://www.ycombinator.com/jobs/role/software-engineer?query={quote_plus(role)}"
        print(f"  [YC] Scanning '{role}'...")
        try:
            resp = session.get(url, headers=_get_headers(), timeout=15)
            if resp.status_code != 200:
                print(f"  [YC] Skipped (HTTP {resp.status_code})")
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            # YC embeds job data in data-page JSON or anchor cards
            data_page_div = soup.find("div", attrs={"data-page": True})
            if data_page_div:
                payload = json.loads(data_page_div["data-page"])
                postings = payload.get("props", {}).get("jobPostings", []) or []
                for p in postings[:max_per_role]:
                    slug_url = p.get("url") or ""
                    full_url = urljoin("https://www.ycombinator.com", slug_url) if slug_url else ""
                    if not full_url:
                        continue
                    jobs.append(
                        _normalize_job(
                            title=p.get("title", role),
                            company=p.get("companyName", "YC Startup"),
                            location=p.get("location", "Remote / Global"),
                            site="ycombinator",
                            job_url=full_url,
                            description=f"YC Batch: {p.get('companyBatch', '')}. Role: {p.get('title', '')}. Type: {p.get('type', '')}.",
                            date_posted=p.get("createdAt", ""),
                        )
                    )
            else:
                for a in soup.select("a[href*='/companies/'][href*='/jobs/']")[:max_per_role]:
                    full_url = urljoin("https://www.ycombinator.com", a.get("href", ""))
                    title = a.get_text(" ", strip=True)
                    if full_url and title:
                        jobs.append(
                            _normalize_job(
                                title=title,
                                company="YC Startup",
                                location="Remote / India",
                                site="ycombinator",
                                job_url=full_url,
                            )
                        )
        except Exception as e:
            print(f"  [YC] Error on '{role}': {e}")
        _human_pause()

    return jobs


def scrape_hiringcafe(roles: list[str], locations: list[str], max_per_role: int = 8) -> list[dict]:
    """Queries Hiring.cafe public search endpoint."""
    jobs = []
    session = requests.Session()
    search_loc = "India"

    for role in roles[:3]:
        print(f"  [Hiring.cafe] Scanning '{role}' in {search_loc}...")
        try:
            api_url = "https://hiring.cafe/api/search-jobs"
            params = {"searchState": json.dumps({"searchQuery": role, "locations": [search_loc]})}
            resp = session.get(api_url, params=params, headers=_get_headers(), timeout=15)
            if resp.status_code != 200:
                print(f"  [Hiring.cafe] Skipped (HTTP {resp.status_code})")
                continue

            data = resp.json()
            results = data.get("results", []) if isinstance(data, dict) else []
            for item in results[:max_per_role]:
                job_info = item.get("job_information", {}) or {}
                v5 = item.get("v5_processed_job_data", {}) or {}
                apply_url = item.get("apply_url") or f"https://hiring.cafe/job/{item.get('id', '')}"
                if not apply_url:
                    continue
                jobs.append(
                    _normalize_job(
                        title=job_info.get("title") or v5.get("core_job_title") or role,
                        company=v5.get("company_name") or "Hiring.cafe Company",
                        location=v5.get("formatted_workplace_location") or search_loc,
                        site="hiringcafe",
                        job_url=apply_url,
                        description=job_info.get("description") or v5.get("technical_tools", ""),
                    )
                )
        except Exception as e:
            print(f"  [Hiring.cafe] Error on '{role}': {e}")
        _human_pause()

    return jobs


def scrape_wellfound(roles: list[str], locations: list[str], max_per_role: int = 6) -> list[dict]:
    """Scrapes public Wellfound role/location pages (__NEXT_DATA__ JSON) with graceful anti-bot skip."""
    jobs = []
    session = requests.Session()

    role_slugs = ["full-stack-developer", "software-engineer", "frontend-developer", "backend-developer"]
    loc_slugs = [loc.lower().replace(" ", "-") for loc in locations if loc.lower() != "remote"][:2] or ["india"]

    for r_slug in role_slugs[:2]:
        for l_slug in loc_slugs:
            url = f"https://wellfound.com/role/l/{r_slug}/{l_slug}"
            print(f"  [Wellfound] Scanning {r_slug} in {l_slug}...")
            try:
                resp = session.get(url, headers=_get_headers(), timeout=15)
                if resp.status_code in (403, 429):
                    print(f"  [Wellfound] Anti-bot protection (HTTP {resp.status_code}). Skipping Wellfound for this run.")
                    return jobs
                if resp.status_code != 200:
                    continue

                soup = BeautifulSoup(resp.text, "html.parser")
                next_data = soup.find("script", id="__NEXT_DATA__")
                if not next_data or not next_data.string:
                    continue

                data = json.loads(next_data.string)
                apollo = data.get("props", {}).get("pageProps", {}).get("apolloState", {}).get("data", {})
                count = 0
                for key, val in apollo.items():
                    if not isinstance(val, dict) or not key.startswith("JobListing"):
                        continue
                    slug = val.get("slug") or ""
                    title = val.get("title") or r_slug.replace("-", " ").title()
                    if not slug:
                        continue
                    jobs.append(
                        _normalize_job(
                            title=title,
                            company="Wellfound Startup",
                            location=l_slug.title(),
                            site="wellfound",
                            job_url=f"https://wellfound.com/jobs/{slug}",
                            description=val.get("description", ""),
                        )
                    )
                    count += 1
                    if count >= max_per_role:
                        break
            except Exception as e:
                print(f"  [Wellfound] Error: {e}")
            _human_pause(3.0, 6.0)

    return jobs


def scrape_instahyre(roles: list[str], locations: list[str], max_per_role: int = 6) -> list[dict]:
    """Scrapes public Instahyre job search pages with graceful anti-bot skip."""
    jobs = []
    session = requests.Session()

    for role in roles[:2]:
        slug = re.sub(r"[^a-z0-9]+", "-", role.lower()).strip("-")
        url = f"https://www.instahyre.com/{slug}-jobs/"
        print(f"  [Instahyre] Scanning '{role}'...")
        try:
            resp = session.get(url, headers=_get_headers(), timeout=15)
            if resp.status_code in (403, 429):
                print(f"  [Instahyre] Anti-bot protection (HTTP {resp.status_code}). Skipping Instahyre for this run.")
                return jobs
            if resp.status_code != 200:
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            for a in soup.select("a[href*='/job-']")[:max_per_role]:
                full_url = urljoin("https://www.instahyre.com", a.get("href", ""))
                title = a.get_text(" ", strip=True)
                if full_url and title:
                    jobs.append(
                        _normalize_job(
                            title=title,
                            company="Instahyre Company",
                            location="India",
                            site="instahyre",
                            job_url=full_url,
                        )
                    )
        except Exception as e:
            print(f"  [Instahyre] Error on '{role}': {e}")
        _human_pause(3.0, 6.0)

    return jobs


def fetch_startup_jobs(
    config_path: str = "data/config.json",
    seen_path: str = "data/seen_jobs.json",
) -> list[dict]:
    """Runs all 4 startup boards and returns deduplicated, unseen jobs."""
    config = _load_json(config_path, {})
    seen_urls = set(_load_json(seen_path, []))

    roles = config.get("target_roles", ["Full Stack Developer"])
    locations = config.get("locations", ["Pune", "Bengaluru", "Remote"])

    raw_jobs = []
    raw_jobs.extend(scrape_ycombinator(roles))
    raw_jobs.extend(scrape_hiringcafe(roles, locations))
    raw_jobs.extend(scrape_wellfound(roles, locations))
    raw_jobs.extend(scrape_instahyre(roles, locations))

    unique = []
    batch_urls = set()
    for job in raw_jobs:
        url = job.get("job_url", "")
        if not url or url in seen_urls or url in batch_urls:
            continue
        batch_urls.add(url)
        unique.append(job)

    print(f"Total new startup-board jobs found: {len(unique)}")
    return unique


if __name__ == "__main__":
    found = fetch_startup_jobs()
    for j in found[:10]:
        print(f"- [{j['site']}] {j['title']} @ {j['company']} ({j['location']})\n  {j['job_url']}")