#!/usr/bin/env python3
"""Kabar setelah melamar: dibalas, wawancara, ditolak, dan follow up yang sudah dikirim.

Diisi pengguna lewat dashboard. Bot tidak membaca email atau pesan siapa pun.
Waktu tiap tahap disimpan terpisah, jadi lamaran yang ditolak setelah wawancara tetap
terhitung pernah wawancara.
"""
from __future__ import annotations

import core

# urutan tahap: memilih satu tahap menghapus tahap sesudahnya (untuk membetulkan salah klik)
STAGES = {"replied": "Dibalas", "interview": "Wawancara", "rejected": "Ditolak"}
MAX_FOLLOWUPS = 2
NO_REPLY_SQL = " AND ".join(f"o.{s}_at IS NULL" for s in STAGES)


def current(row) -> str:
    """Tahap terakhir dari baris yang memuat kolom outcomes, atau '' bila belum ada kabar."""
    return next((s for s in reversed(STAGES) if row[f"{s}_at"]), "")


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
        "SELECT a.portal, a.cv_path, MAX(a.id), o.replied_at, o.interview_at, o.rejected_at"
        " FROM applications a LEFT JOIN outcomes o ON o.portal=a.portal AND o.job_id=a.job_id"
        " WHERE a.result='submitted' GROUP BY a.portal, a.job_id").fetchall()

    def group(key: str) -> list[dict]:
        out: dict[str, dict] = {}
        for r in rows:
            g = out.setdefault(r[key] or "", {"name": r[key] or "", "sent": 0, "answered": 0,
                                              "interview": 0, "rejected": 0})
            g["sent"] += 1
            g["answered"] += bool(current(r))
            g["interview"] += bool(r["interview_at"])
            g["rejected"] += bool(r["rejected_at"])
        return sorted(out.values(), key=lambda g: (-g["answered"] / g["sent"], -g["sent"], g["name"]))

    return {"cv": group("cv_path"), "portal": group("portal")}
