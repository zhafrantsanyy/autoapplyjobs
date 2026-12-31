#!/usr/bin/env python3
"""Ekspor semua lamaran dari data/jobs.db ke tracker .xlsx."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

DB = Path(__file__).resolve().parent / "data" / "jobs.db"
OUT = Path(__file__).resolve().parent / "out" / "job-application-tracker.xlsx"

WIB = timezone(timedelta(hours=7))

TAMPIL = {
    "submitted": "Terkirim",
    "external_site": "Perlu apply manual (situs employer)",
    "failed": "Gagal (formulir tidak bisa diisi)",
    "submit_button_not_found": "Gagal (tombol submit tidak ketemu)",
}


def wkt(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(WIB).strftime("%Y-%m-%d %H:%M")


def main() -> None:
    conn = sqlite3.connect(DB, timeout=30)
    rows = conn.execute(
        "SELECT a.portal, a.job_id, a.applied_at, a.cv_path, a.result, j.title, j.company,"
        "       j.location, j.url, j.score, j.salary"
        " FROM applications a LEFT JOIN jobs j"
        "   ON j.portal = a.portal AND j.job_id = a.job_id"
        " WHERE a.result IN ('submitted','external_site','failed','submit_button_not_found')"
        " ORDER BY a.applied_at DESC, j.score DESC"
    ).fetchall()

    wb = Workbook()
    ws = wb.active
    ws.title = "Applications"

    headers = [
        "No", "Tanggal (WIB)", "Portal", "Perusahaan", "Posisi", "Lokasi",
        "Skor", "CV", "Status", "Tahap", "Link", "Catatan",
    ]
    ws.append(headers)

    for i, (portal, job_id, at, cv, result, title, company, loc, url, score, salary) in enumerate(rows, 1):
        ws.append([
            i, wkt(at), portal, company or "", title or "", loc or "",
            score, cv or "", TAMPIL.get(result, result), "Terkirim", url or "", "",
        ])

    # styling
    head_fill = PatternFill("solid", fgColor="1F3B2E")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head_fill
        c.alignment = Alignment(vertical="center", horizontal="center")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    widths = {"A": 6, "B": 17, "C": 11, "D": 34, "E": 44, "F": 22, "G": 7,
              "H": 28, "I": 32, "J": 14, "K": 58, "L": 30}
    for col, w in widths.items():
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=c.column in (4, 5, 9, 12))

    # hyperlink di kolom Link
    for r in range(2, ws.max_row + 1):
        cell = ws.cell(row=r, column=11)
        if cell.value:
            cell.hyperlink = cell.value
            cell.font = Font(color="0563C1", underline="single")

    # tab ringkasan
    rs = wb.create_sheet("Ringkasan")
    rs.append(["Status", "Jumlah"])
    hitung: dict[str, int] = {}
    for r in rows:
        k = TAMPIL.get(r[4], r[4])
        hitung[k] = hitung.get(k, 0) + 1
    for k, v in sorted(hitung.items(), key=lambda x: -x[1]):
        rs.append([k, v])
    rs.append(["TOTAL", len(rows)])

    rs.append([])
    rs.append(["Per Portal & Status", ""])
    per: dict[tuple[str, str], int] = {}
    for r in rows:
        k = (r[0], TAMPIL.get(r[4], r[4]))
        per[k] = per.get(k, 0) + 1
    for (p, s), v in sorted(per.items()):
        rs.append([f"{p} — {s}", v])

    rs.append([])
    rs.append(["Per CV (status Terkirim)", ""])
    per_cv: dict[str, int] = {}
    for r in rows:
        if r[4] == "submitted":
            per_cv[r[3] or "?"] = per_cv.get(r[3] or "?", 0) + 1
    for k, v in sorted(per_cv.items(), key=lambda x: -x[1]):
        rs.append([k, v])

    for c in rs[1]:
        c.font = Font(bold=True)
    rs.column_dimensions["A"].width = 46
    rs.column_dimensions["B"].width = 10

    OUT.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT)
    print(f"{OUT} | baris: {len(rows)}")
    print(sorted(hitung.items(), key=lambda x: -x[1]))


if __name__ == "__main__":
    main()
