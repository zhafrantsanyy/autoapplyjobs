#!/usr/bin/env python3
"""Daftar lowongan yang HARUS dilamar manual: skor tinggi, perusahaan jelas, tapi
lamarannya dialihkan ke situs employer (bukan Easy Apply / bukan form JobStreet).

Dipakai untuk notifikasi harian:
    .venv/bin/python manual_list.py --min-score 58 --limit 12
"""
from __future__ import annotations

import argparse
import re

import core

HERE = core.HERE
DB = core.DB

# nama yang bukan perusahaan asli / agregator — jangan tampilkan sebagai "perusahaan ternama"
AGGREGATORS = (
    "private advertiser", "dealls", "jobs, cv & mentoring", "jobstreet",
    "glints", "kalibrr", "linkedin", "anonymous", "confidential",
)


def is_real_company(name: str | None) -> bool:
    n = re.sub(r"\s+", " ", (name or "").strip().lower())
    if len(n) < 3:
        return False
    return not any(a in n for a in AGGREGATORS)


def job_url(r) -> str:
    """Link lowongan; kalau kosong di DB, dibentuk dari portal + job_id."""
    keys = r.keys() if hasattr(r, "keys") else ()
    url = (r["job_url"] if "job_url" in keys else r["url"] if "url" in keys else "") or ""
    if url:
        return url
    if r["portal"] == "jobstreet":
        return f"https://id.jobstreet.com/job/{r['job_id']}"
    if r["portal"] == "linkedin":
        return f"https://www.linkedin.com/jobs/view/{r['job_id']}/"
    if r["portal"] == "glints":
        return f"https://glints.com/id/opportunities/jobs/{r['job_id']}"
    return f"https://dealls.com/loker/{r['job_id']}"


def pick_manual(conn, min_score: float = 58, limit: int = 12) -> list:
    """Lowongan skor tinggi yang tidak bisa dilamar bot (dipakai CLI & dashboard)."""
    # kandidat: skor tinggi + CV match, tapi lamarannya manual
    rows = conn.execute(
        """
        SELECT j.portal, j.job_id, j.title, j.company, j.score, j.cv_id, j.location,
               j.url AS job_url, COALESCE(j.easy_apply, -1) AS easy
        FROM jobs j
        WHERE j.cv_id IS NOT NULL
          AND j.status = 'scored'
          AND j.score >= ?
          AND NOT EXISTS (
              SELECT 1 FROM applications a
              WHERE a.portal = j.portal AND a.job_id = j.job_id AND a.result = 'submitted'
          )
          AND (
              (j.portal = 'linkedin' AND COALESCE(j.easy_apply, -1) = 0)
              OR (j.portal = 'jobstreet' AND EXISTS (
                  SELECT 1 FROM applications a2
                  WHERE a2.portal = j.portal AND a2.job_id = j.job_id
                    AND a2.result = 'external_site'
              ))
              OR j.portal IN ('glints', 'dealls', 'kalibrr', 'karirhub', 'himalayas')
          )
          AND NOT EXISTS (
              SELECT 1 FROM applications a3
              WHERE a3.portal = j.portal AND a3.job_id = j.job_id
                AND a3.result IN ('submitted', 'skipped')
          )
        ORDER BY j.score DESC
        """,
        (min_score,),
    ).fetchall()

    picked = []
    for r in rows:
        if not is_real_company(r["company"]):
            continue
        if r["portal"] == "linkedin" and r["easy"] == 1:
            continue
        if any(w in (r["title"] or "").lower()
               for w in ("mandarin", "cantonese", "japanese", "korean")):
            continue
        picked.append(r)
        if len(picked) >= limit:
            break
    return picked


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-score", type=float, default=58)
    ap.add_argument("--limit", type=int, default=12)
    args = ap.parse_args()

    conn = core.connect()
    picked = pick_manual(conn, args.min_score, args.limit)

    if not picked:
        return 0  # diam = tidak ada yang perlu dilaporkan

    print("Lowongan bagus yang perlu dilamar MANUAL (lamaran dialihkan ke situs employer):")
    for r in picked:
        url = job_url(r)
        print(f"  [{r['score']:.0f}] {(r['title'] or '')[:56]} — {(r['company'] or '')[:30]} "
              f"({r['location'] or '-'})")
        print(f"        CV: {r['cv_id']} | {url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
