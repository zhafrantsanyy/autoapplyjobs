#!/usr/bin/env python3
"""Ekspor semua lamaran dari data/jobs.db ke tracker .xlsx."""
from __future__ import annotations

import os

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

import core
import tracker

HERE = core.HERE
DB = core.DB
OUT = core.OUT / "job-application-tracker.xlsx"


def main() -> None:
    conn = core.connect()
    rows = tracker.fetch_rows(conn)

    wb = Workbook()
    ws = wb.active
    ws.title = "Applications"

    ws.append(tracker.HEADERS)

    for i, row in enumerate(rows, 1):
        portal, _job_id, at, cv, result, title, company, loc, url, score = row[:10]
        ws.append([
            i, tracker.wkt(at), tracker.safe_text(portal), tracker.safe_text(company),
            tracker.safe_text(title), tracker.safe_text(loc), tracker.safe_text(score), tracker.safe_text(cv),
            tracker.safe_text(tracker.TAMPIL.get(result, result)),
            tracker.safe_text(tracker.tahap(row)),
            tracker.safe_url(url), "",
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
    hitung = tracker.summary_counts(rows)
    for k, v in sorted(hitung.items(), key=lambda x: -x[1]):
        rs.append([k, v])
    rs.append(["TOTAL", len(rows)])

    rs.append([])
    rs.append(["Per Portal & Status", ""])
    per: dict[tuple[str, str], int] = {}
    for r in rows:
        k = (r[0], tracker.TAMPIL.get(r[4], r[4]))
        per[k] = per.get(k, 0) + 1
    for (p, s), v in sorted(per.items()):
        rs.append([tracker.safe_text(f"{p} — {s}"), v])

    rs.append([])
    rs.append(["Per CV (status Terkirim)", ""])
    per_cv: dict[str, int] = {}
    for r in rows:
        if r[4] == "submitted":
            per_cv[r[3] or "?"] = per_cv.get(r[3] or "?", 0) + 1
    for k, v in sorted(per_cv.items(), key=lambda x: -x[1]):
        rs.append([tracker.safe_text(k), v])

    for c in rs[1]:
        c.font = Font(bold=True)
    rs.column_dimensions["A"].width = 46
    rs.column_dimensions["B"].width = 10

    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_name(OUT.name + ".tmp")
    wb.save(tmp)
    os.replace(tmp, OUT)
    core.harden_file(OUT)
    print(f"{OUT} | baris: {len(rows)}")
    print(sorted(hitung.items(), key=lambda x: -x[1]))


if __name__ == "__main__":
    main()
