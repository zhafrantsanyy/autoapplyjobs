#!/usr/bin/env python3
"""Adapter prepare-until-review untuk portal Indonesia selain JobStreet & LinkedIn:
Glints, Dealls, dan Kalibrr (lewat Chrome bot / CDP).

Prinsip keamanan:
- Bot HANYA membuka lowongan, mengklik tombol Apply/Lamar, mengunggah CV & mengisi
  kolom standar/screening, lalu BERHENTI sebelum tombol Submit terakhir.
- Tab Chrome dibiarkan terbuka dan screenshot disimpan ke `out/` supaya pengguna
  memeriksa dan menekan Submit sendiri.
- Pertanyaan di `blocked_topics` atau tidak cocok `screening.yaml` tidak pernah ditebak.

Pakai:
    .venv/bin/python apply_portal.py --prepare glints:12345
    .venv/bin/python apply_portal.py --queue glints --limit 3
    .venv/bin/python apply_portal.py --queue dealls --limit 3
    .venv/bin/python apply_portal.py --queue kalibrr --limit 3
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

import ats_autofill
import core
import coverletter
import manual_list

CDP = "http://127.0.0.1:9222"
SUPPORTED_PORTALS = ("glints", "dealls", "kalibrr")

PORTAL_SELECTORS: dict[str, dict[str, tuple[str, ...]]] = {
    "glints": {
        "apply": (
            "button:has-text('Lamar Cepat')",
            "button:has-text('Quick Apply')",
            "button:has-text('Lamar Sekarang')",
            "button:has-text('Apply Now')",
            "button:has-text('Lamar')",
            "button:has-text('Apply')",
        ),
        "login_hints": ("/login", "/sign-in", "masuk ke glints", "log in to glints"),
    },
    "dealls": {
        "apply": (
            "button:has-text('Lamar Sekarang')",
            "button:has-text('Apply Now')",
            "button:has-text('Lamar')",
            "button:has-text('Apply')",
        ),
        "login_hints": ("/sign-in", "/login", "masuk ke dealls", "login to continue"),
    },
    "kalibrr": {
        "apply": (
            "button:has-text('Apply Now')",
            "button:has-text('Lamar Sekarang')",
            "a:has-text('Apply Now')",
            "button:has-text('Apply')",
        ),
        "login_hints": ("/login", "/sign-in", "sign in to kalibrr", "log in to kalibrr"),
    },
}


def needs_login(portal: str, url: str, body_text: str) -> bool:
    """True bila halaman meminta login sebelum melamar."""
    hints = PORTAL_SELECTORS.get(portal, {}).get("login_hints", ("/login", "/sign-in"))
    low_url = (url or "").lower()
    low_body = (body_text or "").lower()[:1500]
    return any(h in low_url or h in low_body for h in hints)


def _click_apply(page, portal: str) -> bool:
    selectors = PORTAL_SELECTORS.get(portal, {}).get("apply", ("button:has-text('Apply')",))
    for sel in selectors:
        try:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 4)):
                el = loc.nth(i)
                if el.is_visible() and el.is_enabled():
                    el.click(timeout=5000)
                    time.sleep(2.0)
                    return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _resolve_cv(cv_key: str) -> Path | None:
    if not cv_key:
        return None
    p = core.CV_DIR / cv_key
    return p if p.is_file() else None


def prepare_job(page, portal: str, row, profile: dict, screen: dict, letter: str) -> dict:
    """Buka halaman lowongan, klik Apply, isi formulir, berhenti sebelum Submit."""
    url = manual_list.job_url(row)
    if not url:
        return {"result": "failed", "error": "URL lowongan kosong"}
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    time.sleep(2.5)
    body = ""
    try:
        body = page.inner_text("body")[:2000]
    except Exception:  # noqa: BLE001
        pass
    if needs_login(portal, page.url, body):
        core.show_tab(page)
        return {"result": "login_required", "error": f"Login {portal.title()} dulu di Chrome bot"}

    clicked = _click_apply(page, portal)
    if not clicked:
        return {"result": "external_site", "error": "Tombol Apply tidak ditemukan; cek halaman manual"}

    try:
        body_after = page.inner_text("body")[:2000]
    except Exception:  # noqa: BLE001
        body_after = ""
    if needs_login(portal, page.url, body_after):
        core.show_tab(page)
        return {"result": "login_required", "error": f"Sesi {portal.title()} meminta login"}

    cv_path = _resolve_cv(row["cv_id"] or "")
    fill = ats_autofill.autofill_page(page, profile, screen, cv_path, letter)
    safe_id = re.sub(r"[^\w.-]+", "_", str(row["job_id"]))
    core.ensure_out_dirs()
    shot_path = core.OUT / f"{portal}-prep-{safe_id}.png"
    try:
        core.capture(page, shot_path)
        core.harden_file(shot_path)
    except Exception:  # noqa: BLE001
        shot_path = None
    core.show_tab(page)
    result = "needs_review" if fill.get("unresolved") else "queued"
    return {
        "result": result,
        "filled": fill.get("filled", []),
        "unresolved": fill.get("unresolved", []),
        "uploaded_cv": fill.get("uploaded_cv", False),
        "shot": str(shot_path) if shot_path and shot_path.exists() else "",
    }


def queue_candidates(conn: sqlite3.Connection, portal: str, limit: int, min_score: float) -> list:
    rows = conn.execute(
        "SELECT * FROM jobs WHERE portal=? AND status='scored' AND cv_id IS NOT NULL"
        " AND score >= ? ORDER BY score DESC",
        (portal, min_score),
    ).fetchall()
    return [r for r in rows if not core.already_processed(conn, portal, r["job_id"])][:limit]


def main() -> int:
    ap = argparse.ArgumentParser(description="Siapkan lamaran Glints/Dealls/Kalibrr sampai halaman Review")
    ap.add_argument("--prepare", help="siapkan 1 lowongan: portal:job_id")
    ap.add_argument("--queue", choices=SUPPORTED_PORTALS, help="siapkan beberapa lowongan terbaik untuk portal ini")
    ap.add_argument("--limit", type=int, default=3)
    ap.add_argument("--min-score", type=float, default=None)
    ap.add_argument("--cdp", default=CDP)
    args = ap.parse_args()

    if not args.prepare and not args.queue:
        ap.error("butuh --prepare portal:job_id atau --queue <portal>")

    cfg = core.load_config()
    profile = core.load_profile()
    screen = core.load_screen()
    if not core.preflight_ok(profile, screen, cfg):
        return 2

    conn = core.connect()
    try:
        if args.prepare:
            portal, sep, jid = args.prepare.partition(":")
            if not sep or portal not in SUPPORTED_PORTALS:
                print(f"--prepare harus berbentuk portal:job_id ({', '.join(SUPPORTED_PORTALS)})")
                return 2
            row = conn.execute("SELECT * FROM jobs WHERE portal=? AND job_id=?", (portal, jid)).fetchone()
            if row is None:
                print("Lowongan tidak ditemukan di DB")
                return 1
            rows = [row]
        else:
            portal = args.queue
            min_sc = core.min_score(cfg) if args.min_score is None else args.min_score
            rows = queue_candidates(conn, portal, max(0, args.limit), min_sc)
            if not rows:
                print(f"Tidak ada kandidat {portal} yang siap disiapkan")
                return 0

        with sync_playwright() as pw:
            browser = core.connect_chrome(pw, args.cdp)
            for row in rows:
                p_name, jid = row["portal"], row["job_id"]
                title, company = row["title"] or "", row["company"] or ""
                skip_reason = core.company_blocked(company, profile)
                if skip_reason:
                    skip_reason = f"perusahaan diblokir: {skip_reason}"
                elif cfg.get("dedup_cross_portal", True) is not False:
                    dup = core.find_cross_portal_duplicate(conn, p_name, jid, company, title)
                    if dup:
                        skip_reason = f"duplikat lintas portal ({dup['portal']}:{dup['job_id']})"
                if not skip_reason:
                    skip_reason = core.company_in_cooldown(conn, company, cfg, p_name, jid)
                if skip_reason:
                    print(f"- [{p_name}] {title[:45]}: skip ({skip_reason})")
                    core.record_application(conn, p_name, jid, row["cv_id"] or "", "", "skipped", skip_reason)
                    conn.commit()
                    continue

                safe_jid = re.sub(r"[^\w.-]+", "_", jid)
                letter_file = core.COVERLETTER_DIR / f"{p_name}-{safe_jid}.md"
                if not letter_file.exists() and row["cv_id"]:
                    letter_file = coverletter.generate(conn, profile, row) or letter_file
                    conn.commit()
                letter = core.letter_body(letter_file.read_text(encoding="utf-8")) if letter_file.exists() else ""
                page = core.open_tab(browser)
                info = prepare_job(page, p_name, row, profile, screen, letter)
                print(f"- [{p_name}] {title[:45]}: {info['result']} (terisi {len(info.get('filled') or [])} kolom)")
                if info.get("error"):
                    print("   !", info["error"])
                core.clear_results(conn, p_name, jid)
                core.record_application(conn, p_name, jid, row["cv_id"] or "",
                                        str(letter_file) if letter_file.exists() else "",
                                        info["result"], info.get("shot", ""))
                conn.commit()
                if info["result"] == "login_required":
                    return 2
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
