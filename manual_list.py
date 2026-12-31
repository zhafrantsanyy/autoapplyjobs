#!/usr/bin/env python3
"""Daftar lowongan yang HARUS dilamar manual: skor tinggi, perusahaan jelas, tapi
lamarannya dialihkan ke situs employer (bukan Easy Apply / bukan form JobStreet).

Dipakai untuk notifikasi harian:
    .venv/bin/python manual_list.py --min-score 58 --limit 12
"""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "data" / "jobs.db"

# nama yang bukan perusahaan asli / agregator — jangan tampilkan sebagai "perusahaan ternama"
AGGREGATORS = (
    "private advertiser", "dealls", "jobs, cv & mentoring", "jobstreet",
    "glints", "kalibrr", "linkedin", "anonymous", "confidential",
)


def is_real_company(name: str | None) -> bool:
    n = (name or "").strip().lower()
    if len(n) < 3:
        return False
    return not any(a in n for a in AGGREGATORS)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-score", type=float, default=58)
    ap.add_argument("--limit", type=int, default=12)
    args = ap.parse_args()

    conn = sqlite3.connect(DB, timeout=30)
    conn.row_factory = sqlite3.Row

    # kandidat: skor tinggi + CV match, tapi lamarannya manual
    rows = conn.execute(
        """
        SELECT j.portal, j.job_id, j.title, j.company, j.score, j.cv_id, j.location,
               COALESCE(a.result, '') AS app_result,
               COALESCE(j.easy_apply, -1) AS easy
        FROM jobs j
        LEFT JOIN applications a ON a.portal = j.portal AND a.job_id = j.job_id
        WHERE j.cv_id IS NOT NULL
          AND j.status IN ('scored')
          AND j.score >= ?
          AND (a.result IS NULL OR a.result IN ('draft', 'external_site'))
          AND ((j.portal = 'linkedin' AND COALESCE(j.easy_apply, -1) = 0)
               OR (j.portal = 'jobstreet' AND a.result = 'external_site'))
        ORDER BY j.score DESC
        LIMIT ?
        """,
        (args.min_score, args.limit * 3),
    ).fetchall()

    picked = []
    for r in rows:
        if not is_real_company(r["company"]):
            continue
        if r["portal"] == "linkedin" and r["easy"] == 1:
            continue
        if any(w in (r["title"] or "").lower() for w in ("mandarin", "cantonese", "japanese", "korean")):
            continue
        picked.append(r)
        if len(picked) >= args.limit:
            break

    if not picked:
        return 0  # diam = tidak ada yang perlu dilaporkan

    print("Lowongan bagus yang perlu dilamar MANUAL (lamaran dialihkan ke situs employer):")
    for r in picked:
        url = (f"https://id.jobstreet.com/job/{r['job_id']}"
               if r["portal"] == "jobstreet"
               else f"https://www.linkedin.com/jobs/view/{r['job_id']}/")
        print(f"  [{r['score']:.0f}] {r['title'][:56]} — {r['company'][:30]} "
              f"({r['location'] or '-'})")
        print(f"        CV: {r['cv_id']} | {url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
