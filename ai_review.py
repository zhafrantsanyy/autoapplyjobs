#!/usr/bin/env python3
"""Nilai kecocokan lowongan dengan AI (opsional, lihat ai.py).

Hanya lowongan yang sudah lolos saringan biasa dan punya deskripsi. Hasilnya disimpan,
jadi satu lowongan hanya dinilai sekali selama CV, profil, dan iklannya tidak berubah.

    .venv/bin/python ai_review.py
    .venv/bin/python ai_review.py --limit 3
"""
from __future__ import annotations

import argparse
import json

import ai
import core
import score

MAX_ERRORS = 3


def candidates(conn, profile: dict, cv_texts: dict[str, str]) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM jobs WHERE status='scored' AND cv_id IS NOT NULL AND score >= ?"
        " AND COALESCE(description,'') != '' ORDER BY score DESC", (ai.MIN_BASE_SCORE,)).fetchall()
    return [dict(r) for r in rows
            if r["cv_id"] in cv_texts
            and r["ai_key"] != ai.review_key(profile, cv_texts[r["cv_id"]], dict(r))
            and not core.already_processed(conn, r["portal"], r["job_id"])]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="maksimal per run; default = sisa jatah harian")
    args = ap.parse_args()
    opt = ai.options(core.load_config())
    if not opt["review"]:
        print("Penilaian AI tidak aktif (Pengaturan > AI).")
        return 0
    profile, conn = core.load_profile(), core.connect()
    left = ai.remaining(conn, "review", opt["daily_limit"])
    if args.limit is not None:
        left = min(left, max(0, args.limit))
    cv_texts = score.cv_texts(conn)
    todo = candidates(conn, profile, cv_texts)
    print(f"perlu dinilai AI: {len(todo)} | jatah tersisa hari ini: {left}")
    done = errors = 0
    for job in todo[:left]:
        cv_text = cv_texts[job["cv_id"]]
        try:
            res = ai.review(conn, opt["model"], profile, cv_text, job)
        except ai.AiError as exc:
            print(f"  ! {(job['title'] or '')[:44]}: {exc}")
            errors += 1
            if exc.fatal or errors >= MAX_ERRORS:
                print("Penilaian AI dihentikan. Lowongan lain memakai skor biasa.")
                break
            continue
        job.update(ai_score=res["score"], ai_reason=res["reason"],
                   ai_key=ai.review_key(profile, cv_text, job))
        base, base_reason, _skip = score.score_job(job, profile)
        final, reason = score.with_ai(job, base, base_reason, job["ai_key"])
        conn.execute("UPDATE jobs SET ai_score=?, ai_reason=?, ai_key=?, score=?, reason=?"
                     " WHERE portal=? AND job_id=?",
                     (job["ai_score"], job["ai_reason"], job["ai_key"], final, reason,
                      job["portal"], job["job_id"]))
        conn.commit()
        done += 1
        print(f"  [{base:.0f} → {final:.0f}] {(job['title'] or '')[:44]} | {res['reason'][:90]}")
    print(json.dumps({"dinilai": done, "gagal": errors}))
    return 1 if errors and not done else 0


if __name__ == "__main__":
    raise SystemExit(main())
