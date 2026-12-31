#!/usr/bin/env python3
"""Batch apply JobStreet untuk semua lowongan yang match CV.

Aturan:
- hanya status='scored', punya cv_id, skor >= --min-score (default 60)
- tidak mengulang lowongan yang sudah ada di tabel applications
- batas harian dari config.yaml (daily_apply_limit)
- jeda acak antar lamaran (--min-gap .. --max-gap detik), default 45-120
- pertanyaan yang tidak dikenali → lowongan dilewati (needs_review), batch lanjut

    .venv/bin/python batch_apply.py --limit 5 --min-score 65
    .venv/bin/python batch_apply.py --limit 5 --dry-run     # siapkan saja, tidak submit
"""
from __future__ import annotations

import argparse
import json
import random
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from playwright.sync_api import sync_playwright

import jobstreet_apply as jsa

HERE = Path(__file__).resolve().parent
DB = HERE / "data" / "jobs.db"
OUT = HERE / "out"


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def already_applied(conn: sqlite3.Connection, job_id: str) -> bool:
    """Draft surat BUKAN lamaran — hanya hitung result yang benar-benar terkirim/diproses."""
    return bool(
        conn.execute(
            "SELECT 1 FROM applications WHERE portal='jobstreet' AND job_id=?"
            " AND result NOT IN ('draft','needs_review')",
            (job_id,),
        ).fetchone()
    )


def submitted_today(conn: sqlite3.Connection) -> int:
    """Kuota dihitung per 24 jam terakhir (applied_at disimpan UTC, bukan tanggal lokal)."""
    since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
    row = conn.execute(
        "SELECT COUNT(*) FROM applications WHERE portal='jobstreet'"
        " AND result='submitted' AND applied_at >= ?",
        (since,),
    ).fetchone()
    return row[0] if row else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None,
                    help="maksimal per run; default = sisa kuota harian dari config")
    ap.add_argument("--min-score", type=float, default=60)
    ap.add_argument("--min-gap", type=int, default=45)
    ap.add_argument("--max-gap", type=int, default=120)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--cdp", default="http://127.0.0.1:9222")
    args = ap.parse_args()

    cfg = yaml.safe_load((HERE / "config.yaml").read_text()) or {}
    screen = yaml.safe_load((HERE / "screening.yaml").read_text()) or {}
    daily_cap = int(cfg.get("daily_apply_limit") or 10)

    conn = sqlite3.connect(DB, timeout=60)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=60000")

    done_today = submitted_today(conn)
    budget = max(0, daily_cap - done_today)
    want = budget if args.limit is None else min(args.limit, budget)
    print(f"kuota harian {daily_cap} | terpakai {done_today} | akan diproses {want}")

    rows = conn.execute(
        "SELECT * FROM jobs WHERE portal='jobstreet' AND status='scored' AND cv_id IS NOT NULL"
        " AND score >= ? ORDER BY score DESC",
        (args.min_score,),
    ).fetchall()
    queue = [r for r in rows if not already_applied(conn, r["job_id"])][:want]
    print(f"kandidat match: {len(rows)} | masuk antrean: {len(queue)}")
    if not queue:
        print("tidak ada yang perlu dilamar")
        return 0

    results = []
    skip_words = ("mandarin", "cantonese", "mandarin speaker")
    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(args.cdp, timeout=20000)
        for i, row in enumerate(queue, 1):
            if any(w in (row["title"] or "").lower() for w in skip_words):
                print(f"\n[{i}/{len(queue)}] {row['title'][:48]} — skip (butuh bahasa yang belum dikonfirmasi)")
                conn.execute(
                    "INSERT INTO applications (portal, job_id, applied_at, cv_path, cover_letter, result, evidence)"
                    " VALUES ('jobstreet',?,?,?,?, 'skipped', 'butuh bahasa Mandarin')",
                    (row["job_id"], time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
                     row["cv_id"], ""),
                )
                conn.commit()
                results.append({"job": row["job_id"], "title": row["title"], "result": "skipped"})
                continue
            letter_file = OUT / "coverletters" / f"jobstreet-{row['job_id']}.md"
            letter = letter_file.read_text().split("---", 1)[-1].strip() if letter_file.exists() else ""
            if not letter:
                print(f"[{i}/{len(queue)}] {row['title'][:40]} → skip (surat belum ada)")
                continue

            print(f"\n[{i}/{len(queue)}] {row['title'][:48]} — {row['company'][:26]} "
                  f"(skor {row['score']:.0f}, {row['cv_id']})")
            page = None
            for attempt in range(1, 7):
                try:
                    if not browser.is_connected():
                        raise RuntimeError("browser disconnected")
                    if not browser.contexts:
                        raise RuntimeError("context belum siap")
                    page = browser.contexts[0].new_page()
                    break
                except Exception as exc:  # noqa: BLE001
                    print(f"   ⟳ koneksi Chrome putus ({str(exc)[:50]}) — tunggu 45s lalu sambung ulang "
                          f"[{attempt}/6]")
                    time.sleep(45)
                    try:
                        browser = pw.chromium.connect_over_cdp(args.cdp, timeout=20000)
                    except Exception as exc2:  # noqa: BLE001
                        print(f"      gagal menyambung: {str(exc2)[:60]}")
            if page is None:
                print("   ↯ Chrome tetap tidak terjangkau, lowongan ini dilewati")
                results.append({"job": row["job_id"], "title": row["title"], "result": "conn_lost"})
                continue
            try:
                info = jsa.run_flow(page, row["job_id"], row, letter, screen, submit=not args.dry_run)
            except Exception as exc:  # noqa: BLE001
                info = {"result": "error", "error": str(exc)[:120]}
            finally:
                try:
                    page.close()
                except Exception:  # noqa: BLE001
                    pass

            print("   →", info.get("result"), info.get("resume", ""), "|",
                  "jawaban:", info.get("answered", 0),
                  "| belum:", len(info.get("unresolved") or []))
            for u in (info.get("unresolved") or [])[:3]:
                print("      ?", u[:100])

            if info.get("result") in ("submitted", "needs_review", "external_site"):
                conn.execute(
                    "INSERT INTO applications (portal, job_id, applied_at, cv_path, cover_letter, result, evidence)"
                    " VALUES (?,?,?,?,?,?,?)",
                    ("jobstreet", row["job_id"],
                     datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     row["cv_id"], str(letter_file), info["result"], info.get("shot", "")),
                )
                if info["result"] == "submitted":
                    conn.execute("UPDATE jobs SET status='applied' WHERE portal='jobstreet' AND job_id=?",
                                 (row["job_id"],))
                conn.commit()

            results.append({"job": row["job_id"], "title": row["title"], "result": info.get("result")})

            if i < len(queue):
                gap = random.randint(args.min_gap, args.max_gap)
                print(f"   jeda {gap}s…")
                time.sleep(gap)

    summary = {
        "submitted": sum(1 for r in results if r["result"] == "submitted"),
        "needs_review": sum(1 for r in results if r["result"] == "needs_review"),
        "other": sum(1 for r in results if r["result"] not in ("submitted", "needs_review")),
        "results": results,
    }
    (OUT / "batch-report.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print("\n=== RINGKASAN ===")
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
