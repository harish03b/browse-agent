import json
import random
import time
from pathlib import Path
from jobspy import scrape_jobs


def _load_json(path: str, default):
    file_path = Path(path)
    if not file_path.exists():
        return default
    try:
        return json.loads(file_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def _human_pause(min_sec: float = 4.0, max_sec: float = 9.0):
    """Sleeps for a randomized human-like interval."""
    delay = random.uniform(min_sec, max_sec)
    time.sleep(delay)


def fetch_recent_jobs(
    config_path: str = "data/config.json",
    seen_path: str = "data/seen_jobs.json",
    results_per_query: int = 6,
) -> list[dict]:
    config = _load_json(config_path, {})
    seen_urls = set(_load_json(seen_path, []))

    roles = config.get("target_roles", ["Full Stack Developer"])
    locations = config.get("locations", ["Pune", "Remote"])
    hours_old = int(config.get("hours_old", 24))

    # Build and shuffle (role, location) pairs so traffic never looks robotic
    queries = [(role, loc) for role in roles for loc in locations]
    random.shuffle(queries)

    collected = []
    batch_urls = set()
    linkedin_blocked = False

    for idx, (role, loc) in enumerate(queries, start=1):
        is_remote = loc.strip().lower() == "remote"
        search_loc = "India" if is_remote else f"{loc}, India"
        print(f"[{idx}/{len(queries)}] Scanning '{role}' in {search_loc} (last {hours_old}h)...")

        # 1. Indeed + Naukri (safe to fetch full descriptions)
        try:
            df_main = scrape_jobs(
                site_name=["indeed", "naukri"],
                search_term=role,
                location=search_loc,
                results_wanted=results_per_query,
                hours_old=hours_old,
                country_indeed="India",
                is_remote=is_remote,
                fetch_description=True,
                verbose=0,
            )
        except Exception as e:
            print(f"  Indeed/Naukri skipped ({role} / {loc}): {e}")
            df_main = None

        # 2. LinkedIn (fast list-only fetch to avoid 429 blocks; skips if circuit breaker tripped)
        df_li = None
        if not linkedin_blocked:
            try:
                _human_pause(2.0, 4.5)
                li_kwargs = {
                    "site_name": ["linkedin"],
                    "search_term": f"{role} remote" if is_remote else role,
                    "location": search_loc,
                    "results_wanted": results_per_query,
                    "hours_old": hours_old,
                    "fetch_description": False,  # Prevents per-job page requests that trigger 429
                    "verbose": 0,
                }
                df_li = scrape_jobs(**li_kwargs)
            except Exception as e:
                err_str = str(e)
                if "429" in err_str:
                    print("  LinkedIn rate-limited (429). Pausing LinkedIn for the rest of this run.")
                    linkedin_blocked = True
                else:
                    print(f"  LinkedIn skipped ({role} / {loc}): {e}")

        # Merge results cleanly
        for df in (df_main, df_li):
            if df is None or df.empty:
                continue
            for _, row in df.iterrows():
                url = str(row.get("job_url", "") or "").strip()
                if not url or url in seen_urls or url in batch_urls:
                    continue

                batch_urls.add(url)
                collected.append({
                    "title": str(row.get("title", "") or ""),
                    "company": str(row.get("company", "") or ""),
                    "location": str(row.get("location", loc) or loc),
                    "site": str(row.get("site", "") or ""),
                    "job_url": url,
                    "date_posted": str(row.get("date_posted", "") or ""),
                    "description": str(row.get("description", "") or "")[:4000],
                    "emails": str(row.get("emails", "") or ""),
                })

        # Human-like pacing between queries (longer break every 6 queries)
        if idx < len(queries):
            if idx % 6 == 0:
                print("  Taking a short human-like cooldown pause...")
                _human_pause(10.0, 16.0)
            else:
                _human_pause(4.0, 8.5)

    print(f"Total new unique jobs found: {len(collected)}")
    return collected


if __name__ == "__main__":
    jobs = fetch_recent_jobs(results_per_query=3)
    for j in jobs[:5]:
        print(f"- [{j['site']}] {j['title']} @ {j['company']} ({j['location']})\n  {j['job_url']}")