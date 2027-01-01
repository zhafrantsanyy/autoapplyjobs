#!/usr/bin/env python3
"""Helper bersama untuk laporan lamaran (Excel & Google Sheets)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import outcomes
from core import connect

WIB = timezone(timedelta(hours=7))

TAMPIL = {
    "submitted": "Terkirim",
    "queued": "Menunggu persetujuan",
    "needs_review": "Perlu review manual",
    "external_site": "Perlu apply manual (situs employer)",
    "failed": "Gagal (formulir tidak bisa diisi)",
    "submit_button_not_found": "Gagal (tombol submit tidak ketemu)",
    "submit_unconfirmed": "Cek manual (Submit sudah diklik, mungkin terkirim)",
    "login_required": "Gagal (login diperlukan)",
    "no_continue": "Gagal (tombol Continue tidak ketemu)",
    "error": "Error teknis",
    "skipped": "Dilewati (filter)",
}

TAHAP = {
    "submitted": "Terkirim",
    "queued": "Siap approve",
    "needs_review": "Perlu review",
    "external_site": "Manual",
    "failed": "Gagal",
    "submit_button_not_found": "Gagal",
    "submit_unconfirmed": "Cek manual",
    "login_required": "Login",
    "no_continue": "Gagal",
    "error": "Error",
    "skipped": "Skip",
}

HEADERS = ["No", "Tanggal (WIB)", "Portal", "Perusahaan", "Posisi", "Lokasi",
           "Skor", "CV", "Status", "Tahap", "Link", "Catatan"]

TRACKED_RESULTS = (
    "submitted", "queued", "needs_review", "external_site", "failed",
    "submit_button_not_found", "submit_unconfirmed", "login_required",
    "no_continue", "error", "skipped",
)


def wkt(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return str(iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(WIB).strftime("%Y-%m-%d %H:%M")


def safe_text(value) -> str:
    """Cegah teks dari lowongan dieksekusi sebagai formula spreadsheet."""
    s = "" if value is None else str(value)
    s = s.replace("\x00", "").replace("\r", " ").replace("\n", " ")
    stripped = s.lstrip(" \t")
    if stripped and stripped[0] in ("=", "+", "-", "@"):
        return "'" + s
    return s


def safe_url(url: str | None) -> str:
    u = (url or "").strip()
    return u if u.lower().startswith(("http://", "https://")) else ""


def hyperlink_formula(url: str) -> str:
    u = safe_url(url).replace('"', "%22")
    return f'=HYPERLINK("{u}","Buka")' if u else ""


def fetch_rows(conn=None):
    """Ambil semua lamaran yang relevan untuk laporan."""
    if conn is None:
        conn = connect()
    marks = ",".join("?" for _ in TRACKED_RESULTS)
    return conn.execute(
        "SELECT a.portal, a.job_id, a.applied_at, a.cv_path, a.result, j.title, j.company,"
        "       j.location, j.url, j.score, o.replied_at, o.interview_at, o.rejected_at, o.followups"
        " FROM applications a LEFT JOIN jobs j ON j.portal=a.portal AND j.job_id=a.job_id"
        " LEFT JOIN outcomes o ON o.portal=a.portal AND o.job_id=a.job_id"
        f" WHERE a.result IN ({marks})"
        " ORDER BY a.applied_at DESC, j.score DESC",
        TRACKED_RESULTS,
    ).fetchall()


def tahap(row) -> str:
    """Isi kolom Tahap: kabar dari perusahaan kalau lamarannya sudah terkirim."""
    if row["result"] == "submitted":
        if stage := outcomes.current(row):
            return outcomes.STAGES[stage]
        if row["followups"]:
            return "Sudah di-follow up"
    return TAHAP.get(row["result"], "-")


def summary_counts(rows) -> dict[str, int]:
    hitung: dict[str, int] = {}
    for r in rows:
        k = TAMPIL.get(r[4], r[4])
        hitung[k] = hitung.get(k, 0) + 1
    return hitung
