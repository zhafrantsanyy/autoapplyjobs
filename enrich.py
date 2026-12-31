#!/usr/bin/env python3
"""Enrich: ambil deskripsi lengkap lowongan LinkedIn (guest API), isi kolom description.

Kenapa perlu: kartu hasil search LinkedIn tidak membawa deskripsi, jadi matching skill
jadi buta dan skornya mentok. Satu request per lowongan, dengan jeda + backoff 429.

    .venv/bin/python enrich.py --limit 40
    .venv/bin/python enrich.py --portal linkedin --limit 10
"""
from __future__ import annotations

import argparse
import html
import re
import sqlite3
import sys
import time

import requests

DB = "data/jobs.db"
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def strip_html(raw: str) -> str:
    raw = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    raw = re.sub(r"<br\s*/?>|</p>|</li>", "\n", raw, flags=re.I)
    raw = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"[ \t]+", " ", html.unescape(raw)).strip()


def fetch(portal: str, job_id: str) -> str:
    if portal != "linkedin":
        return ""
    url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"
    for attempt in range(3):
        r = requests.get(url, headers={"User-Agent": UA}, timeout=25)
        if r.status_code == 200:
            return strip_html(r.text)[:4000]
        if r.status_code in (429, 999):
            wait = 15 * (attempt + 1)
            print(f"    ~ {r.status_code}, tunggu {wait}s", file=sys.stderr)
            time.sleep(wait)
            continue
        print(f"    ! HTTP {r.status_code}", file=sys.stderr)
        return ""
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--portal", default="linkedin")
    ap.add_argument("--limit", type=int, default=40)
    args = ap.parse_args()

    conn = sqlite3.connect(DB)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    if "description" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN description TEXT")
        conn.commit()

    rows = conn.execute(
        "SELECT job_id,title FROM jobs WHERE portal=? AND (description IS NULL OR description='')"
        " ORDER BY score DESC LIMIT ?",
        (args.portal, args.limit),
    ).fetchall()
    print(f"{len(rows)} lowongan {args.portal} perlu di-enrich")

    ok = 0
    for job_id, title in rows:
        desc = fetch(args.portal, job_id)
        if not desc:
            continue
        conn.execute(
            "UPDATE jobs SET description=?, snippet=CASE WHEN snippet IS NULL OR snippet='' "
            "THEN ? ELSE snippet END WHERE portal=? AND job_id=?",
            (desc, desc[:400], args.portal, job_id),
        )
        conn.commit()
        ok += 1
        print(f"  + {title[:50]} ({len(desc)} char)")
        time.sleep(2.5)

    print(f"\n{ok}/{len(rows)} ter-enrich")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
