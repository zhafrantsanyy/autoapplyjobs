#!/usr/bin/env python3
"""Kabar setelah melamar & Mini-CRM: tahap lamaran, catatan, kontak rekruter,
jadwal wawancara (.ics), dan follow up.

Waktu tiap tahap disimpan terpisah, jadi lamaran yang ditolak setelah wawancara tetap
terhitung pernah wawancara.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import core

# urutan tahap: memilih satu tahap menghapus tahap sesudahnya (untuk membetulkan salah klik)
STAGES = {
    "replied": "Dibalas",
    "test": "Psikotes / Tes",
    "hr_interview": "Wawancara HR",
    "user_interview": "Wawancara User",
    "interview": "Wawancara",
    "offer": "Offering",
    "accepted": "Diterima",
    "rejected": "Ditolak",
    "ghosted": "Ghosted",
}
INTERVIEW_STAGES = ("hr_interview", "user_interview", "interview")
MAX_FOLLOWUPS = 2
NO_REPLY_SQL = " AND ".join(f"o.{s}_at IS NULL" for s in STAGES)
STAGE_COLS_SQL = ", ".join(f"o.{s}_at" for s in STAGES)
CRM_COLS_SQL = "o.notes, o.recruiter, o.interview_at_sched, o.salary_offered"


def _row_has(row, key: str):
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return None


def current(row) -> str:
    """Tahap terakhir dari baris yang memuat kolom outcomes, atau '' bila belum ada kabar."""
    return next((s for s in reversed(STAGES) if _row_has(row, f"{s}_at")), "")


def _ensure(conn, portal: str, job_id: str) -> None:
    conn.execute("INSERT OR IGNORE INTO outcomes (portal, job_id) VALUES (?,?)", (portal, job_id))


def set_stage(conn, portal: str, job_id: str, stage: str) -> None:
    """Catat tahap; stage '' = belum ada kabar."""
    order = list(STAGES)
    keep = order.index(stage) if stage else -1
    _ensure(conn, portal, job_id)
    for s in order[keep + 1:]:
        conn.execute(f"UPDATE outcomes SET {s}_at=NULL WHERE portal=? AND job_id=?", (portal, job_id))
    if stage:
        conn.execute(f"UPDATE outcomes SET {stage}_at=COALESCE({stage}_at, ?) WHERE portal=? AND job_id=?",
                     (core.now_iso(), portal, job_id))


def advance_stage(conn, portal: str, job_id: str, stage: str) -> bool:
    """Seperti set_stage, tapi tidak pernah mundur (kabar otomatis, mis. dari email).

    Balasan biasa yang datang setelah wawancara tidak boleh menghapus catatan wawancaranya.
    Return False bila tahap sekarang sudah sama atau lebih jauh.
    """
    row = conn.execute(f"SELECT {STAGE_COLS_SQL} FROM outcomes o WHERE o.portal=? AND o.job_id=?",
                       (portal, job_id)).fetchone()
    now = current(row) if row is not None else ""
    order = list(STAGES)
    if now == "ghosted":                # ada kabar lagi: bukan ghosted
        conn.execute("UPDATE outcomes SET ghosted_at=NULL WHERE portal=? AND job_id=?", (portal, job_id))
        row = conn.execute(f"SELECT {STAGE_COLS_SQL} FROM outcomes o WHERE o.portal=? AND o.job_id=?",
                           (portal, job_id)).fetchone()
        now = current(row)
    same = now in INTERVIEW_STAGES and stage in INTERVIEW_STAGES
    if now and (same or order.index(stage) <= order.index(now)):
        return False
    set_stage(conn, portal, job_id, stage)
    return True


def set_crm(conn, portal: str, job_id: str, *, notes: str | None = None, recruiter: str | None = None,
            interview_at_sched: str | None = None, salary_offered: str | None = None) -> None:
    """Simpan catatan CRM, kontak rekruter, jadwal wawancara, dan tawaran gaji."""
    _ensure(conn, portal, job_id)
    updates: list[str] = []
    args: list = []
    for col, val, limit in (
        ("notes", notes, 4000),
        ("recruiter", recruiter, 300),
        ("interview_at_sched", interview_at_sched, 64),
        ("salary_offered", salary_offered, 120),
    ):
        if val is not None:
            updates.append(f"{col}=?")
            args.append(str(val).strip()[:limit])
    if updates:
        args.extend((portal, job_id))
        conn.execute(f"UPDATE outcomes SET {', '.join(updates)} WHERE portal=? AND job_id=?", args)


def get_crm(conn, portal: str, job_id: str) -> dict:
    row = conn.execute(
        f"SELECT {STAGE_COLS_SQL}, {CRM_COLS_SQL}, o.followups, o.followed_at"
        " FROM outcomes o WHERE o.portal=? AND o.job_id=?",
        (portal, job_id),
    ).fetchone()
    if row is None:
        return {"stage": "", "notes": "", "recruiter": "", "interview_at_sched": "", "salary_offered": ""}
    return {
        "stage": current(row),
        "notes": row["notes"] or "",
        "recruiter": row["recruiter"] or "",
        "interview_at_sched": row["interview_at_sched"] or "",
        "salary_offered": row["salary_offered"] or "",
    }


def _ics_escape(text: str) -> str:
    text = re.sub(r"\r\n?", "\n", str(text or ""))
    return (text.replace("\\", "\\\\").replace(";", r"\;")
            .replace(",", r"\,").replace("\n", r"\n"))


def _ics_fold(line: str) -> str:
    """RFC 5545: baris paling panjang 75 byte, sambungannya diawali spasi."""
    out, size = [], 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 75:
            out.append("\r\n ")
            size = 1
        out.append(ch)
        size += n
    return "".join(out)


def build_ics(job: dict, crm: dict, duration_minutes: int = 60) -> str:
    """Buat file kalender .ics (RFC 5545) dari jadwal wawancara CRM."""
    raw_dt = str(crm.get("interview_at_sched") or "").strip()
    if not raw_dt:
        raise ValueError("Jadwal wawancara belum diisi")
    # terima format ISO / datetime-local (YYYY-MM-DDTHH:MM atau YYYY-MM-DD HH:MM)
    norm_dt = raw_dt.replace(" ", "T")
    try:
        dt = datetime.fromisoformat(norm_dt.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Format jadwal tidak valid (gunakan YYYY-MM-DDTHH:MM)") from exc
    wib = timezone(timedelta(hours=7))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=wib)
    dt_utc = dt.astimezone(timezone.utc)
    end_utc = dt_utc + timedelta(minutes=max(15, int(duration_minutes)))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    title = job.get("title") or "Wawancara Kerja"
    company = job.get("company") or ""
    summary = f"Wawancara: {title}" + (f" — {company}" if company else "")
    desc_parts = [f"Portal: {job.get('portal') or '-'}"]
    if crm.get("recruiter"):
        desc_parts.append(f"Rekruter: {crm['recruiter']}")
    if crm.get("notes"):
        desc_parts.append(f"Catatan: {crm['notes']}")
    if job.get("url"):
        desc_parts.append(f"Link: {job['url']}")
    uid = re.sub(r"[^\w.-]+", "-", f"{job.get('portal', 'job')}-{job.get('job_id', '0')}") + "@autoapply.local"
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//AutoApply//Interview Calendar//ID",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{stamp}",
        f"DTSTART:{dt_utc.strftime('%Y%m%dT%H%M%SZ')}",
        f"DTEND:{end_utc.strftime('%Y%m%dT%H%M%SZ')}",
        f"SUMMARY:{_ics_escape(summary)}",
        f"DESCRIPTION:{_ics_escape(chr(10).join(desc_parts))}",
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ]
    return "\r\n".join(_ics_fold(line) for line in lines)


def add_followup(conn, portal: str, job_id: str) -> None:
    _ensure(conn, portal, job_id)
    conn.execute("UPDATE outcomes SET followups=followups+1, followed_at=? WHERE portal=? AND job_id=?",
                 (core.now_iso(), portal, job_id))


def undo_followup(conn, portal: str, job_id: str) -> None:
    conn.execute("UPDATE outcomes SET followups=MAX(0, followups-1),"
                 " followed_at=CASE WHEN followups > 1 THEN followed_at END"
                 " WHERE portal=? AND job_id=?", (portal, job_id))


def stats(conn) -> dict:
    """Jumlah lamaran terkirim dan balasannya, per CV dan per portal."""
    rows = conn.execute(
        f"SELECT a.portal, a.cv_path, MAX(a.id), {STAGE_COLS_SQL}"
        " FROM applications a LEFT JOIN outcomes o ON o.portal=a.portal AND o.job_id=a.job_id"
        " WHERE a.result='submitted' GROUP BY a.portal, a.job_id").fetchall()

    def group(key: str) -> list[dict]:
        out: dict[str, dict] = {}
        for r in rows:
            g = out.setdefault(r[key] or "", {"name": r[key] or "", "sent": 0, "answered": 0,
                                              "interview": 0, "rejected": 0})
            g["sent"] += 1
            g["answered"] += any(bool(_row_has(r, f"{s}_at")) for s in STAGES if s != "ghosted")
            g["interview"] += any(bool(_row_has(r, f"{s}_at")) for s in INTERVIEW_STAGES)
            g["rejected"] += bool(_row_has(r, "rejected_at"))
        return sorted(out.values(), key=lambda g: (-g["answered"] / g["sent"], -g["sent"], g["name"]))

    return {"cv": group("cv_path"), "portal": group("portal")}
