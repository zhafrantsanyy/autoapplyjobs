#!/usr/bin/env python3
"""Batch apply JobStreet untuk semua lowongan yang match CV.

Aturan:
- hanya status='scored', punya cv_id, skor >= --min-score (default: min_apply_score di config.yaml)
- tidak mengulang lowongan yang sudah diproses (ada di tabel applications);
  pakai --retry-failed untuk mencoba ulang yang gagal karena error teknis
- batas harian dari config.yaml (daily_apply_limit, dihitung 24 jam, semua portal)
- jeda acak antar lamaran (--min-gap .. --max-gap detik), default 45-120
- pertanyaan yang tidak dikenali → lowongan dilewati (needs_review), batch lanjut;
  dicoba lagi otomatis setelah screening.yaml/profile.yaml diubah
- sesi login habis / captcha / Chrome mati → batch BERHENTI (exit 2), lowongan yang
  belum diproses tidak ditandai apa pun

    .venv/bin/python batch_apply.py --limit 5 --min-score 65
    .venv/bin/python batch_apply.py --limit 5 --dry-run     # siapkan saja, tidak submit
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sqlite3
import time
from datetime import datetime, timezone

from playwright.sync_api import sync_playwright

import core
import coverletter
import jobstreet_apply as jsa
import score

HERE = core.HERE
DB = core.DB
OUT = core.OUT


def submitted_today(conn: sqlite3.Connection) -> int:
    """Kuota per 24 jam terakhir dihitung lintas portal (applied_at disimpan UTC)."""
    return core.submitted_last_24h(conn)


def already_applied(conn: sqlite3.Connection, job_id: str, retry_failed: bool = False,
                    retry_review: bool = False) -> bool:
    """True bila lowongan sudah diproses (draft surat BUKAN lamaran)."""
    return core.already_processed(conn, "jobstreet", job_id, retry_failed=retry_failed,
                                  retry_review=retry_review)


def _open_page(pw, browser, cdp: str, attempts: int = 6):
    """Buka tab baru dengan reconnect berbatas; tidak tidur setelah percobaan terakhir."""
    for attempt in range(1, attempts + 1):
        try:
            if not browser.is_connected():
                raise RuntimeError("browser disconnected")
            if not browser.contexts:
                raise RuntimeError("context belum siap")
            return browser, core.open_tab(browser)
        except Exception as exc:  # noqa: BLE001
            print(f"   ⟳ koneksi Chrome putus ({str(exc)[:50]}) [{attempt}/{attempts}]")
            if attempt >= attempts:
                break
            time.sleep(45)
            try:
                browser = pw.chromium.connect_over_cdp(cdp, timeout=20000)
            except Exception as exc2:  # noqa: BLE001
                print(f"      gagal menyambung: {str(exc2)[:60]}")
    return browser, None


def wait_for_quota(conn, cap: int, minutes: int, attempts: int) -> int:
    """Sisa kuota; kalau habis, tunggu sampai terbuka lagi selama tidak lebih dari `minutes`.

    Kuota dihitung 24 jam bergulir. Tanpa menunggu, jadwal di jam yang sama setiap hari
    selalu bertemu lamaran kemarin dan hanya melamar penuh selang sehari.
    """
    free = cap - submitted_today(conn)
    if free > 0:
        return free
    at = core.quota_frees_at(conn, cap)
    secs = math.ceil((at - datetime.now(timezone.utc)).total_seconds()) + 2 if at else None
    if secs is None or secs > minutes * 60:
        return 0
    if secs > 0:
        print(f"progres {attempts}/{cap}, menunggu kuota sampai {at.astimezone():%H:%M}")
        # diawali "jeda" supaya dashboard tahu aman dihentikan di sini
        print(f"jeda {secs}s menunggu kuota 24 jam…")
        time.sleep(secs)
        print(f"progres {attempts}/{cap}")
    return max(0, cap - submitted_today(conn))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None,
                    help="maksimal per run; default = sisa kuota harian dari config")
    ap.add_argument("--min-score", type=float, default=None,
                    help="default: min_apply_score di config.yaml")
    ap.add_argument("--min-gap", type=int, default=45)
    ap.add_argument("--max-gap", type=int, default=120)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--wait-quota", type=int, default=0, metavar="MENIT",
                    help="kalau kuota habis, tunggu sampai terbuka selama paling lama MENIT per lamaran")
    ap.add_argument("--retry-failed", action="store_true",
                    help="coba ulang lowongan yang sebelumnya gagal teknis")
    ap.add_argument("--retry-review", action="store_true",
                    help="coba ulang needs_review walau screening.yaml/profile.yaml belum diubah")
    ap.add_argument("--cdp", default="http://127.0.0.1:9222")
    args = ap.parse_args()
    if args.limit is not None and args.limit < 0:
        ap.error("--limit harus >= 0")
    if not 0 <= args.min_gap <= args.max_gap:
        ap.error("--min-gap harus >= 0 dan tidak lebih besar dari --max-gap")

    cfg = core.load_config()
    min_score = core.min_score(cfg) if args.min_score is None else args.min_score
    screen = core.load_screen()
    profile = core.load_profile()
    # --dry-run hanya mengisi formulir tanpa submit, jadi boleh melihat antrean
    # walau konfigurasi belum lengkap; submit sungguhan tetap wajib preflight.
    if not args.dry_run and not core.preflight_ok(profile, screen, cfg):
        return 2
    daily_cap = core.daily_cap(cfg)

    conn = core.connect()
    done_today = submitted_today(conn)
    budget = max(0, daily_cap - done_today)
    want = budget if args.limit is None else min(args.limit, budget)
    print(f"kuota harian {daily_cap} | terpakai {done_today} | akan diproses {want}")

    rows = conn.execute(
        "SELECT * FROM jobs WHERE portal='jobstreet' AND status='scored' AND cv_id IS NOT NULL"
        " AND score >= ? ORDER BY score DESC",
        (min_score,),
    ).fetchall()
    queue = [r for r in rows
             if not already_applied(conn, r["job_id"], args.retry_failed, args.retry_review)]
    print(f"kandidat match: {len(rows)} | belum diproses: {len(queue)}")
    # tanpa batas dari --limit; percobaan tetap dibatasi sebanyak kuota sehari
    waiting = args.wait_quota > 0 and args.limit is None and not args.dry_run
    if not queue or (want <= 0 and not waiting):
        print("tidak ada yang perlu dilamar")
        return 0

    core.ensure_out_dirs()
    results = []
    stopped = ""
    attempts = 0
    with sync_playwright() as pw:
        browser = core.connect_chrome(pw, args.cdp)
        for row in queue:
            if attempts >= want:
                more = (wait_for_quota(conn, daily_cap, args.wait_quota, attempts)
                        if waiting and attempts < daily_cap else 0)
                if more <= 0:
                    break
                want = min(daily_cap, attempts + more)
            job_id = row["job_id"]
            title = row["title"] or ""
            company = row["company"] or ""

            bad = score.dealbreaker_hit(title, profile)
            if not bad:
                blk = core.company_blocked(company, profile)
                if blk:
                    bad = f"perusahaan diblokir: {blk}"
            if not bad and cfg.get("dedup_cross_portal", True) is not False:
                dup = core.find_cross_portal_duplicate(conn, "jobstreet", job_id, company, title)
                if dup:
                    bad = f"duplikat lintas portal ({dup['portal']}:{dup['job_id']})"
            if not bad:
                cd = core.company_in_cooldown(conn, company, cfg, "jobstreet", job_id)
                if cd:
                    bad = cd
            if bad:
                print(f"\n- {title[:48]} — skip ({bad})")
                if not args.dry_run:
                    core.record_application(conn, "jobstreet", job_id, row["cv_id"], "", "skipped",
                                            f"{bad}" if ":" in bad or "cooldown" in bad or "duplikat" in bad
                                            else f"dealbreaker: {bad}")
                    conn.commit()
                results.append({"job": job_id, "title": title, "result": "skipped"})
                continue

            letter_file = core.COVERLETTER_DIR / f"jobstreet-{job_id}.md"
            if not letter_file.exists():
                letter_file = coverletter.generate(conn, profile, row)
                conn.commit()
            letter = core.letter_body(letter_file.read_text(encoding="utf-8")) if letter_file else ""
            if not letter:
                # tidak dicatat di DB: dicoba lagi di run berikutnya
                print(f"\n- {title[:48]} — dilewati dulu (surat tidak bisa dibuat)")
                results.append({"job": job_id, "title": title, "result": "no_letter"})
                continue

            if attempts:
                gap = random.randint(args.min_gap, args.max_gap)
                print(f"   jeda {gap}s…")
                time.sleep(gap)
            attempts += 1
            print(f"\n[{attempts}/{want}] {title[:48]} — {company[:26]} "
                  f"(skor {row['score']:.0f}, {row['cv_id']})")
            browser, page = _open_page(pw, browser, args.cdp)
            if page is None:
                stopped = "Chrome tidak terjangkau — buka Chrome bot dulu"
                results.append({"job": job_id, "title": title, "result": "conn_lost"})
                break
            info: dict = {}
            try:
                info = jsa.run_flow(page, job_id, row, letter, screen, submit=not args.dry_run)
            except Exception as exc:  # noqa: BLE001
                info = {"result": "error", "error": str(exc)[:120]}
            finally:
                if info.get("result") in jsa.SESSION_RESULTS:   # login/captcha: tab dibiarkan
                    core.show_tab(page)
                else:
                    try:
                        page.close()
                    except Exception:  # noqa: BLE001
                        pass

            result = info.get("result", "unknown")
            print("   →", result, info.get("resume", ""), "|",
                  "jawaban:", info.get("answered", 0),
                  "| belum:", len(info.get("unresolved") or []))
            for u in (info.get("unresolved") or [])[:3]:
                print("      ?", u[:100])
            if info.get("error"):
                print("      !", info["error"])
            if info.get("after"):
                print("      setelah klik Submit:", info["after"])
            results.append({"job": job_id, "title": title, "result": result})

            if result in jsa.SESSION_RESULTS:
                stopped = ("sesi JobStreet habis — login ulang di tab yang terbuka"
                           if result == "login_required"
                           else "kena verifikasi Cloudflare — selesaikan di tab yang terbuka")
                break
            if not args.dry_run:
                core.record_application(conn, "jobstreet", job_id, row["cv_id"], str(letter_file),
                                        result, info.get("shot", ""))
                if result == "submitted":
                    conn.execute(
                        "UPDATE jobs SET status='applied' WHERE portal='jobstreet' AND job_id=?",
                        (job_id,),
                    )
                conn.commit()

    summary = {
        "submitted": sum(1 for r in results if r["result"] == "submitted"),
        "needs_review": sum(1 for r in results if r["result"] == "needs_review"),
        "stopped": stopped,
        "other": sum(1 for r in results if r["result"] not in ("submitted", "needs_review")),
        "results": results,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "batch-report.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False),
                                           encoding="utf-8")
    print("\n=== RINGKASAN ===")
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, indent=1))
    if stopped:
        print(f"\nBATCH BERHENTI: {stopped}, lalu jalankan lagi.")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
