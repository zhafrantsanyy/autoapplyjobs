#!/usr/bin/env python3
"""Ringkasan cepat status pipeline, kuota, antrean LinkedIn, dan pertanyaan macet.

Pakai:
    .venv/bin/python report.py
    .venv/bin/python report.py --json
    .venv/bin/python report.py --questions 10
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import core


def db_report(conn, cfg: dict | None = None) -> dict:
    cfg = cfg if cfg is not None else core.load_config()
    jobs = conn.execute(
        "SELECT COALESCE(portal,'') AS portal, COALESCE(status,'') AS status, COUNT(*) AS n"
        " FROM jobs GROUP BY 1, 2"
    ).fetchall()
    apps = conn.execute(
        "SELECT COALESCE(portal,'') AS portal, COALESCE(result,'') AS result, COUNT(*) AS n"
        " FROM applications GROUP BY 1, 2"
    ).fetchall()
    top = conn.execute(
        "SELECT portal, job_id, title, company, score, cv_id FROM jobs"
        " WHERE status='scored' AND cv_id IS NOT NULL AND score IS NOT NULL"
        " ORDER BY score DESC LIMIT 5"
    ).fetchall()
    cap = core.daily_cap(cfg)
    used = core.submitted_last_24h(conn)
    cvs = conn.execute("SELECT COUNT(*) FROM cvs").fetchone()[0]
    queue = conn.execute(
        "SELECT COUNT(*) FROM applications WHERE portal='linkedin' AND result IN ('queued','needs_review')"
    ).fetchone()[0]
    return {
        "jobs_by_portal_status": {f"{r['portal']}:{r['status']}": r["n"] for r in jobs},
        "applications_by_result": {f"{r['portal']}:{r['result']}": r["n"] for r in apps},
        "quota": {"cap": cap, "used_24h": used, "remaining": max(0, cap - used)},
        "cvs": cvs,
        "linkedin_waiting": queue,
        "top_jobs": [
            {"portal": r["portal"], "job_id": r["job_id"], "title": r["title"],
             "company": r["company"], "score": r["score"], "cv": r["cv_id"]}
            for r in top
        ],
    }


def question_stats(path, limit: int = 10) -> list[tuple[str, str, int]]:
    """Hitung pertanyaan yang unresolved/blocked/error paling sering muncul."""
    counts: Counter[tuple[str, str]] = Counter()
    p = Path(path)
    if not p.is_file():
        return []
    try:
        content = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    for line in content.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        if rec.get("status") in ("unresolved", "blocked", "error"):
            counts[(str(rec.get("status") or ""), str(rec.get("q") or "")[:120])] += 1
    return [(status, q, n) for (status, q), n in counts.most_common(limit)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true", help="cetak JSON mentah")
    ap.add_argument("--questions", type=int, default=5, help="tampilkan N pertanyaan macet terbanyak")
    args = ap.parse_args()

    conn = core.connect()
    try:
        data = db_report(conn)
    finally:
        conn.close()

    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0

    q = data["quota"]
    print("=== AutoApply — ringkasan ===")
    print(f"CV terindeks        : {data['cvs']}")
    print(f"Kuota 24 jam        : terpakai {q['used_24h']} / {q['cap']} | sisa {q['remaining']}")
    print(f"Antrean LinkedIn    : {data['linkedin_waiting']} (queued/needs_review)")
    print("\nLowongan per portal:status")
    for k, v in sorted(data["jobs_by_portal_status"].items()):
        print(f"  {k:<28} {v}")
    if not data["jobs_by_portal_status"]:
        print("  (belum ada lowongan)")
    print("\nLamaran per portal:hasil")
    for k, v in sorted(data["applications_by_result"].items()):
        print(f"  {k:<34} {v}")
    if not data["applications_by_result"]:
        print("  (belum ada lamaran)")

    if data["top_jobs"]:
        print("\nTop lowongan siap dilamar:")
        for j in data["top_jobs"]:
            print(f"  [{(j['score'] or 0):.0f}] {j['portal']} | {(j['title'] or '')[:44]} — "
                  f"{(j['company'] or '')[:24]} (CV: {j['cv']})")

    if args.questions > 0:
        stats = question_stats(core.OUT / "questions.jsonl", args.questions)
        if stats:
            print("\nPertanyaan yang perlu aturan/cek manual:")
            for status, qt, n in stats:
                print(f"  {n}x [{status}] {qt}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
