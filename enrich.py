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
import random
import re
import sys
import time

import requests

import core

DB = core.DB
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
DESC_LIMIT = 8000


def strip_html(raw: str) -> str:
    raw = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    raw = re.sub(r"<br\s*/?>|</p>|</li>", "\n", raw, flags=re.I)
    raw = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"[ \t]+", " ", html.unescape(raw)).strip()


def is_external(raw: str) -> bool:
    """Halaman lowongan LinkedIn yang tombol lamarnya menuju situs perusahaan."""
    return bool(re.search(r'<code\b[^>]*\bid=["\']applyUrl["\']', raw or ""))


def fetch(portal: str, job_id: str, max_attempts: int = 3) -> tuple[str, bool]:
    """(deskripsi, lamaran di situs perusahaan); ('', False) bila gagal setelah retry terbatas."""
    if portal != "linkedin":
        return "", False
    url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"
    for attempt in range(1, max_attempts + 1):
        try:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=25)
        except requests.RequestException as exc:
            print(f"    ! jaringan: {str(exc)[:60]}", file=sys.stderr)
            if attempt < max_attempts:
                time.sleep(random.uniform(2, 5) * attempt)
            continue
        if r.status_code == 200:
            return strip_html(r.text)[:DESC_LIMIT], is_external(r.text)
        if r.status_code in (429, 999):
            if attempt == max_attempts:
                print(f"    ! {r.status_code} terus ({attempt}/{max_attempts}), lewati dulu", file=sys.stderr)
                return "", False
            wait = random.uniform(40, 70) if r.status_code == 429 else 15 * attempt
            print(f"    ~ {r.status_code}, dibatasi LinkedIn, tunggu {wait:.0f}s ({attempt}/{max_attempts})",
                  file=sys.stderr)
            time.sleep(wait)
            continue
        if r.status_code >= 500 and attempt < max_attempts:
            time.sleep(random.uniform(2, 5) * attempt)
            continue
        print(f"    ! HTTP {r.status_code}", file=sys.stderr)
        return "", False
    return "", False


def progress(done: int, total: int, elapsed: float, delay: float) -> str:
    """Baris progres yang dibaca dash_runner.PROGRESS untuk ditampilkan di dashboard."""
    line = f"progres {done}/{total}"
    if 0 < done < total:
        # jeda sesudah lowongan terakhir belum termasuk di elapsed, padahal akan dijalani
        left = (elapsed + delay) / done * (total - done)
        line += ", sisa " + ("kurang dari 1 menit" if left < 60 else f"sekitar {round(left / 60)} menit")
    return line


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--portal", default="linkedin")
    ap.add_argument("--limit", type=int, default=40)
    args = ap.parse_args()

    cfg = core.load_config()
    delay = float(cfg.get("linkedin_request_delay", 20))
    conn = core.connect()

    rows = conn.execute(
        "SELECT job_id,title FROM jobs WHERE portal=?"
        " AND (description IS NULL OR description='')"
        " AND status IN ('new','scored') AND COALESCE(detail_tries,0) < 3"
        " ORDER BY CASE WHEN score IS NULL THEN 0 ELSE 1 END, score DESC LIMIT ?",
        (args.portal, args.limit),
    ).fetchall()
    print(f"{len(rows)} lowongan {args.portal} perlu di-enrich")
    if rows and delay > 0:
        print(f"jeda antar request: {delay:.0f}s (linkedin_request_delay di config.yaml)")

    if rows:
        print(progress(0, len(rows), 0, delay))

    ok = 0
    started = time.monotonic()
    for idx, row in enumerate(rows):
        desc, external = fetch(args.portal, row["job_id"])
        if not desc:
            conn.execute(
                "UPDATE jobs SET detail_tries=COALESCE(detail_tries,0)+1 WHERE portal=? AND job_id=?",
                (args.portal, row["job_id"]),
            )
            conn.commit()
        else:
            conn.execute(
                "UPDATE jobs SET description=?, snippet=CASE WHEN snippet IS NULL OR snippet='' "
                "THEN ? ELSE snippet END WHERE portal=? AND job_id=?",
                (desc, desc[:400], args.portal, row["job_id"]),
            )
            if external:      # tidak perlu dibuka satu per satu oleh --probe
                conn.execute(
                    "UPDATE jobs SET easy_apply=0 WHERE portal=? AND job_id=? AND easy_apply IS NULL",
                    (args.portal, row["job_id"]),
                )
            conn.commit()
            ok += 1
            print(f"  + {(row['title'] or '')[:50]} ({len(desc)} char)")
        print(progress(idx + 1, len(rows), time.monotonic() - started, delay))
        if delay > 0 and idx + 1 < len(rows):
            time.sleep(delay + random.uniform(0, 3))

    print(f"\n{ok}/{len(rows)} ter-enrich")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
