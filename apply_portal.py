#!/usr/bin/env python3
"""Adapter prepare-until-review untuk portal Indonesia selain JobStreet & LinkedIn:
Glints, Dealls, dan Kalibrr (lewat Chrome bot / CDP).

Prinsip keamanan:
- Bot HANYA membuka lowongan, mengklik tombol Apply/Lamar, mengunggah CV & mengisi
  kolom standar/screening, lalu BERHENTI sebelum tombol Submit terakhir.
- Tab Chrome dibiarkan terbuka dan screenshot disimpan ke `out/` supaya pengguna
  memeriksa dan menekan Submit sendiri.
- Ada portal yang langsung mengirim begitu tombol Lamar diklik (profil sudah lengkap). Itu
  dikenali dari halamannya dan dicatat apa adanya sebagai terkirim, bukan "siap dicek".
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
from pathlib import Path

from playwright.sync_api import sync_playwright

import ats_autofill
import core
import coverletter
import jobstreet_apply as jsa
import manual_list

CDP = "http://127.0.0.1:9222"
SUPPORTED_PORTALS = ("glints", "dealls", "kalibrr")

LOGIN_TEXT: dict[str, tuple[str, ...]] = {
    "glints": ("masuk ke glints", "log in to glints"),
    "dealls": ("masuk ke dealls", "login to continue"),
    "kalibrr": ("sign in to kalibrr", "log in to kalibrr"),
}
_LOGIN_PATH = re.compile(r"/(login|log-in|signin|sign-in)(?:[/?#]|$)", re.I)
# teks tombol harus persis: "Lamaran Saya" dan "Apply filter" bukan tombol melamar
_APPLY_BUTTON = re.compile(
    r"^\s*(lamar(?: (?:sekarang|cepat|pekerjaan(?: ini)?|lowongan(?: ini)?))?|"
    r"(?:quick |easy )?apply(?: (?:now|for this job|to this job))?)\s*$", re.I)
_APPLIED_BUTTON = re.compile(r"^\s*(sudah (?:di)?lamar|telah (?:di)?lamar|lamaran terkirim|applied)\s*$", re.I)


def needs_login(portal: str, url: str, body_text: str) -> bool:
    """True bila halaman meminta login sebelum melamar."""
    low_body = (body_text or "").lower()[:1500]
    return bool(_LOGIN_PATH.search((url or "").split("?")[0])) or any(h in low_body for h in LOGIN_TEXT.get(portal, ()))


def _buttons(page, pattern: re.Pattern, tags: str = "button:visible, a:visible, [role=button]:visible"):
    return page.locator(tags).filter(has_text=pattern)


def _applied_marks(page) -> int:
    """Jumlah tombol 'Sudah dilamar'. Tautan tidak dihitung: 'Applied' juga nama menu riwayat."""
    return _buttons(page, _APPLIED_BUTTON, "button:visible").count()


def _click_apply(page) -> bool:
    for el in _buttons(page, _APPLY_BUTTON).all()[:4]:
        try:
            if el.is_enabled():
                el.click(timeout=5000)
                page.wait_for_timeout(3000)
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
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(3000)
    login = {"result": "login_required", "error": f"Login {portal.title()} dulu di Chrome bot, lalu jalankan lagi"}
    before = jsa.visible_text(page)
    if jsa.is_challenge(page):
        return {"result": "challenge", "error": "Kena verifikasi Cloudflare. Selesaikan di tab yang terbuka"}
    if needs_login(portal, page.url, before):
        return login
    marks = _applied_marks(page)
    if marks and not _buttons(page, _APPLY_BUTTON).count():
        return {"result": "submitted", "error": "Portal menandai lowongan ini sudah dilamar"}

    url_before, tabs = page.url, len(page.context.pages)
    if not _click_apply(page):
        return {"result": "external_site", "error": "Tombol Apply tidak ditemukan; cek halaman manual"}
    if len(page.context.pages) > tabs:          # lamarannya dialihkan ke situs perusahaan
        page = page.context.pages[-1]
        page.wait_for_timeout(3000)

    after = jsa.visible_text(page)
    if needs_login(portal, page.url, after):
        return {**login, "page": page}
    safe_id = re.sub(r"[^\w.-]+", "_", str(row["job_id"]))
    shot_path = core.OUT / f"{portal}-prep-{safe_id}.png"

    def snapshot() -> str:
        core.ensure_out_dirs()
        try:
            core.capture(page, shot_path)
            core.harden_file(shot_path)
        except Exception:  # noqa: BLE001
            return ""
        return str(shot_path) if shot_path.exists() else ""

    sent = jsa.sent_messages(after) - jsa.sent_messages(before)
    if sent or (page.url != url_before and jsa._SENT_URL.search(page.url)) or _applied_marks(page) > marks:
        return {"result": "submitted", "page": page, "shot": snapshot(),
                "error": "Portal langsung mengirim lamaran begitu tombol Lamar diklik"}

    fill = ats_autofill.autofill_page(page, profile, screen, _resolve_cv(row["cv_id"] or ""), letter)
    unresolved = list(fill["unresolved"])
    if not fill["found"]:
        unresolved.append("Formulir tidak dikenali, periksa tab-nya")
    return {
        "result": "needs_review" if unresolved else "queued",
        "filled": fill["filled"],
        "unresolved": unresolved,
        "uploaded_cv": fill["uploaded_cv"],
        "shot": snapshot(),
        "page": page,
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
            if core.has_submitted_or_unconfirmed(conn, portal, jid):
                print("Lowongan ini sudah tercatat dilamar")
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
                skip_reason, permanent = core.company_skip_reason(conn, p_name, jid, company, title, profile, cfg)
                if skip_reason:
                    print(f"- [{p_name}] {title[:45]}: skip ({skip_reason})")
                    if permanent:
                        core.record_application(conn, p_name, jid, row["cv_id"] or "", "", "skipped", skip_reason)
                        conn.commit()
                    continue

                safe_jid = re.sub(r"[^\w.-]+", "_", jid)
                letter_file = core.COVERLETTER_DIR / f"{p_name}-{safe_jid}.md"
                if not letter_file.exists() and row["cv_id"]:
                    letter_file = coverletter.generate(conn, profile, row) or letter_file
                    conn.commit()
                letter = core.letter_body(letter_file.read_text(encoding="utf-8")) if letter_file.exists() else ""
                # portal bisa langsung mengirim begitu tombolnya diklik, jadi batas harian tetap berlaku
                if core.remaining_quota(conn, cfg) <= 0:
                    print("kuota harian habis, sisanya dilanjutkan besok")
                    return 0
                page = core.open_tab(browser)
                try:
                    info = prepare_job(page, p_name, row, profile, screen, letter)
                except Exception as exc:  # noqa: BLE001  # satu halaman yang gagal tidak menghentikan antrean
                    info = {"result": "failed", "error": (str(exc).splitlines() or [""])[0][:150]}
                result = info["result"]
                print(f"- [{p_name}] {title[:45]}: {result} (terisi {len(info.get('filled') or [])} kolom)")
                if info.get("error"):
                    print("   !", info["error"])
                for u in (info.get("unresolved") or [])[:10]:
                    print("   -", u[:100])
                # tab yang perlu dilihat pengguna dibiarkan terbuka di depan
                core.show_tab(info.get("page") or page)
                if result in jsa.SESSION_RESULTS:       # lowongannya tidak bermasalah: dicoba lagi setelah login
                    return 2
                core.clear_results(conn, p_name, jid, ("queued", "needs_review", *core.RETRYABLE_RESULTS))
                core.record_application(conn, p_name, jid, row["cv_id"] or "",
                                        str(letter_file) if letter_file.exists() else "", result, info.get("shot", ""))
                if result == "submitted":
                    conn.execute("UPDATE jobs SET status='applied' WHERE portal=? AND job_id=?", (p_name, jid))
                conn.commit()
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
