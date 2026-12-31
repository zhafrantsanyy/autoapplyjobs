#!/usr/bin/env python3
"""AutoApply discovery layer.

Menarik daftar lowongan dari portal yang bisa diakses langsung dari VPS
(Kalibrr, LinkedIn guest API), menyimpannya ke SQLite, dan menandai duplikat.

Pakai:
    python discover.py                 # ambil sesuai config.yaml
    python discover.py --dry-run       # print saja, tidak menulis DB
    python discover.py -k "data analyst" -l Jakarta
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import yaml

HERE = Path(__file__).resolve().parent
DB_PATH = HERE / "data" / "jobs.db"
CONFIG_PATH = HERE / "config.yaml"

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/html;q=0.9,*/*;q=0.8",
    "Accept-Language": "id-ID,id;q=0.9,en;q=0.8",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    portal       TEXT NOT NULL,
    job_id       TEXT NOT NULL,
    title        TEXT,
    company      TEXT,
    location     TEXT,
    url          TEXT,
    salary       TEXT,
    posted       TEXT,
    keyword      TEXT,
    snippet      TEXT,
    first_seen   TEXT,
    last_seen    TEXT,
    status       TEXT DEFAULT 'new',   -- new|scored|skipped|applied|failed|archived
    score        REAL,
    reason       TEXT,
    cv_id        TEXT,                 -- CV yang dipilih untuk lowongan ini
    description  TEXT,
    PRIMARY KEY (portal, job_id)
);
CREATE INDEX IF NOT EXISTS idx_status ON jobs(status);
CREATE TABLE IF NOT EXISTS applications (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    portal      TEXT,
    job_id      TEXT,
    applied_at  TEXT,
    cv_path     TEXT,
    cover_letter TEXT,
    result      TEXT,
    evidence    TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


# ---------------------------------------------------------------- Kalibrr
def fetch_kalibrr(keyword: str, location: str, pages: int) -> list[dict]:
    """Kalibrr KJS search API — publik, tidak butuh login."""
    out: list[dict] = []
    for page in range(pages):
        params = {"limit": 30, "offset": page * 30, "text": keyword}
        try:
            r = requests.get(
                "https://www.kalibrr.com/kjs/job_board/search",
                params=params,
                headers=HEADERS,
                timeout=25,
            )
            if r.status_code != 200:
                print(f"  ! kalibrr HTTP {r.status_code}", file=sys.stderr)
                break
            payload = r.json()
        except Exception as exc:  # noqa: BLE001
            print(f"  ! kalibrr error: {exc}", file=sys.stderr)
            break

        jobs = payload.get("jobs") or []
        if not jobs:
            break
        for j in jobs:
            g = j.get("google_location") or {}
            if isinstance(g, dict):
                ac = g.get("address_components") or {}
                city = clean(ac.get("city") or ac.get("region") or "")
            else:
                city = clean(g)
            if location and location.lower() not in ("indonesia", ""):
                if location.lower() not in city.lower():
                    continue
            sal = ""
            if j.get("salary_shown") and j.get("base_salary"):
                sal = f"{j.get('salary_currency','IDR')} {j['base_salary']}-{j.get('maximum_salary','')}"
            out.append(
                {
                    "portal": "kalibrr",
                    "job_id": str(j.get("id")),
                    "title": clean(j.get("name")),
                    "company": clean(j.get("company_name")),
                    "location": city,
                    "url": f"https://www.kalibrr.com/c/{j.get('company',{}).get('code','')}/jobs/{j.get('id')}",
                    "salary": sal,
                    "posted": clean(j.get("activation_date", ""))[:10],
                    "keyword": keyword,
                    "snippet": clean(j.get("description", ""))[:400],
                }
            )
        time.sleep(0.8)
    return out


# ---------------------------------------------------------------- LinkedIn
LI_TITLE = re.compile(r'<span class="sr-only">\s*(.*?)\s*</span>', re.S)
LI_COMPANY = re.compile(
    r'class="hidden-nested-link[^"]*"[^>]*>(.*?)</a>', re.S
)
LI_TAG = re.compile(r"<[^>]+>")
LI_LOC = re.compile(r'class="job-search-card__location">\s*(.*?)\s*<', re.S)
LI_URL = re.compile(r'href="(https://[a-z]{2}\.linkedin\.com/jobs/view/[^"?]+)')
LI_ID = re.compile(r'-(\d{6,})$')


def fetch_linkedin(keyword: str, location: str, pages: int) -> list[dict]:
    """LinkedIn guest job search API — tanpa login, hasil parsial (25/halaman)."""
    out: list[dict] = []
    for page in range(pages):
        params = {"keywords": keyword, "location": location, "start": page * 25}
        try:
            r = requests.get(
                "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search",
                params=params,
                headers=HEADERS,
                timeout=25,
            )
            if r.status_code == 429:
                wait = 20 * (page + 1)
                print(f"  ~ linkedin 429, tunggu {wait}s", file=sys.stderr)
                time.sleep(wait)
                r = requests.get(
                    "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search",
                    params=params,
                    headers=HEADERS,
                    timeout=25,
                )
            if r.status_code != 200:
                print(f"  ! linkedin HTTP {r.status_code}", file=sys.stderr)
                break
            body = r.text
        except Exception as exc:  # noqa: BLE001
            print(f"  ! linkedin error: {exc}", file=sys.stderr)
            break

        if "base-search-card" not in body:
            break

        titles = [clean(t) for t in LI_TITLE.findall(body)]
        companies = [clean(LI_TAG.sub(" ", c)) for c in LI_COMPANY.findall(body)]
        locs = [clean(l) for l in LI_LOC.findall(body)]
        urls = LI_URL.findall(body)

        n = min(len(titles), len(urls))
        if n == 0:
            break
        for i in range(n):
            url = urls[i]
            m = LI_ID.search(url.rstrip("/"))
            job_id = m.group(1) if m else str(abs(hash(url)) % 10**12)
            out.append(
                {
                    "portal": "linkedin",
                    "job_id": job_id,
                    "title": titles[i] if i < len(titles) else "",
                    "company": companies[i] if i < len(companies) else "",
                    "location": locs[i] if i < len(locs) else "",
                    "url": url,
                    "salary": "",
                    "posted": "",
                    "keyword": keyword,
                    "snippet": "",
                }
            )
        time.sleep(1.2)
    return out


FETCHERS = {"kalibrr": fetch_kalibrr, "linkedin": fetch_linkedin}


# ---------------------------------------------------------------- store
def excluded(title: str, cfg: dict) -> bool:
    t = title.lower()
    if any(bad in t for bad in (cfg.get("exclude_title") or [])):
        return True
    must = cfg.get("must_include_title") or []
    if must and not any(good in t for good in must):
        return True
    return False


def upsert(conn: sqlite3.Connection, job: dict) -> str:
    cur = conn.execute(
        "SELECT status FROM jobs WHERE portal=? AND job_id=?", (job["portal"], job["job_id"])
    )
    row = cur.fetchone()
    ts = now()
    if row:
        conn.execute(
            "UPDATE jobs SET last_seen=?, title=COALESCE(NULLIF(?,''),title),"
            " company=COALESCE(NULLIF(?,''),company), location=COALESCE(NULLIF(?,''),location),"
            " salary=COALESCE(NULLIF(?,''),salary) WHERE portal=? AND job_id=?",
            (ts, job["title"], job["company"], job["location"], job["salary"],
             job["portal"], job["job_id"]),
        )
        return "dupe"
    conn.execute(
        "INSERT INTO jobs (portal, job_id, title, company, location, url, salary, posted,"
        " keyword, snippet, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (job["portal"], job["job_id"], job["title"], job["company"], job["location"],
         job["url"], job["salary"], job["posted"], job["keyword"], job["snippet"], ts, ts),
    )
    return "new"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-k", "--keyword", action="append", help="override keyword (bisa diulang)")
    ap.add_argument("-l", "--location", help="override lokasi")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("-p", "--portal", action="append", help="batasi portal (bisa diulang)")
    args = ap.parse_args()

    cfg = yaml.safe_load(CONFIG_PATH.read_text())
    keywords = args.keyword or cfg.get("keywords") or []
    location = args.location or cfg.get("location") or "Indonesia"
    pages = int(cfg.get("max_pages") or 1)
    portals = args.portal or cfg.get("portals") or ["kalibrr"]

    conn = None if args.dry_run else sqlite3.connect(DB_PATH)
    if conn:
        conn.executescript(SCHEMA)

    totals = {"new": 0, "dupe": 0, "filtered": 0}
    collected: list[dict] = []

    for portal in portals:
        fn = FETCHERS.get(portal)
        if not fn:
            print(f"  ! portal {portal} tidak punya fetcher", file=sys.stderr)
            continue
        portal_pages = pages
        if portal == "linkedin" and cfg.get("max_pages_linkedin"):
            portal_pages = int(cfg["max_pages_linkedin"])
        for kw in keywords:
            print(f"[{portal}] '{kw}' @ {location} ...", flush=True)
            jobs = fn(kw, location, portal_pages)
            print(f"  {len(jobs)} hasil")
            for job in jobs:
                if excluded(job["title"], cfg):
                    totals["filtered"] += 1
                    continue
                if args.dry_run:
                    totals["new"] += 1
                    collected.append(job)
                else:
                    totals[upsert(conn, job)] += 1

    if conn:
        conn.commit()

    print("\n=== ringkasan ===")
    print(f"baru: {totals['new']} | duplikat: {totals['dupe']} | difilter: {totals['filtered']}")
    if args.dry_run:
        for j in collected[:15]:
            print(f"  - [{j['portal']}] {j['title'][:60]} | {j['company'][:28]} | {j['location'][:24]}")
    else:
        rows = conn.execute(
            "SELECT portal, COUNT(*) FROM jobs WHERE status='new' GROUP BY portal"
        ).fetchall()
        print("status=new di DB:", dict(rows))
        print("total lowongan tersimpan:", conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
