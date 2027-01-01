#!/usr/bin/env python3
"""Bikin / perbarui Google Sheet tracker lamaran dari data/jobs.db."""
from __future__ import annotations

import json
import os
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

import core
import tracker

HERE = core.HERE
DB = core.DB
TOKEN = Path(os.environ.get("GOOGLE_OAUTH_TOKEN", Path.home() / ".config" / "autoapply" / "google-oauth-token.json"))
STATE = core.OUT / "tracker-sheet-id.txt"
TITLE = "Job Application Tracker"
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


def creds():
    core.harden_file(TOKEN)
    info = json.loads(TOKEN.read_text(encoding="utf-8"))
    c = Credentials.from_authorized_user_info(info, scopes=info.get("scopes") or SCOPES)
    if not c.valid:
        c.refresh(Request())
        core.write_private(TOKEN, c.to_json())
    return c


def _ensure_tabs(sheets, sid: str) -> tuple[dict[str, int], dict[str, int]]:
    meta = sheets.spreadsheets().get(spreadsheetId=sid).execute()
    titles = {s["properties"]["title"] for s in meta["sheets"]}
    add = [{"addSheet": {"properties": {"title": t}}}
           for t in ("Applications", "Ringkasan") if t not in titles]
    if add:
        sheets.spreadsheets().batchUpdate(spreadsheetId=sid, body={"requests": add}).execute()
        meta = sheets.spreadsheets().get(spreadsheetId=sid).execute()
    gids = {s["properties"]["title"]: s["properties"]["sheetId"] for s in meta["sheets"]}
    rows = {s["properties"]["title"]: s["properties"].get("gridProperties", {}).get("rowCount", 1000)
            for s in meta["sheets"]}
    return gids, rows


def main() -> None:
    c = creds()
    sheets = build("sheets", "v4", credentials=c)

    sid = STATE.read_text().strip() if STATE.exists() and STATE.read_text().strip() else None
    if sid:
        try:
            sheets.spreadsheets().get(spreadsheetId=sid).execute()
        except HttpError as exc:
            status = getattr(exc.resp, "status", None)
            if str(status) == "404":
                sid = None
            else:
                raise

    if not sid:
        body = {
            "properties": {"title": TITLE, "locale": "en_US", "timeZone": "Asia/Jakarta"},
            "sheets": [{"properties": {"title": "Applications", "index": 0}},
                       {"properties": {"title": "Ringkasan", "index": 1}}],
        }
        sp = sheets.spreadsheets().create(body=body, fields="spreadsheetId,spreadsheetUrl").execute()
        sid = sp["spreadsheetId"]
        core.write_private(STATE, sid)
        print("dibuat:", sp["spreadsheetUrl"])

    gids, row_counts = _ensure_tabs(sheets, sid)
    conn = core.connect()
    rows = tracker.fetch_rows(conn)

    values = [tracker.HEADERS]
    for i, row in enumerate(rows, 1):
        portal, _job_id, at, cv, result, title, company, loc, url, score = row[:10]
        link = tracker.hyperlink_formula(url or "")
        values.append([
            i, tracker.wkt(at), tracker.safe_text(portal), tracker.safe_text(company),
            tracker.safe_text(title), tracker.safe_text(loc), tracker.safe_text(score), tracker.safe_text(cv),
            tracker.safe_text(tracker.TAMPIL.get(result, result)),
            tracker.safe_text(tracker.tahap(row)), link, "",
        ])

    need_rows = len(values) + 50
    resize = []
    for name in ("Applications", "Ringkasan"):
        if need_rows > row_counts.get(name, 1000):
            resize.append({"updateSheetProperties": {
                "properties": {"sheetId": gids[name], "gridProperties": {"rowCount": need_rows}},
                "fields": "gridProperties.rowCount",
            }})
    if resize:
        sheets.spreadsheets().batchUpdate(spreadsheetId=sid, body={"requests": resize}).execute()

    sheets.spreadsheets().values().clear(spreadsheetId=sid, range="Applications").execute()
    sheets.spreadsheets().values().update(
        spreadsheetId=sid, range="Applications!A1", valueInputOption="USER_ENTERED",
        body={"values": values}).execute()

    # ringkasan
    hitung = tracker.summary_counts(rows)
    per: dict[tuple[str, str], int] = {}
    for r in rows:
        k = (r[0], tracker.TAMPIL.get(r[4], r[4]))
        per[k] = per.get(k, 0) + 1
    cvn: dict[str, int] = {}
    for r in rows:
        if r[4] == "submitted":
            cvn[r[3] or "?"] = cvn.get(r[3] or "?", 0) + 1
    rv = [["Status", "Jumlah"]]
    for k, v in sorted(hitung.items(), key=lambda x: -x[1]):
        rv.append([tracker.safe_text(k), v])
    rv.append(["TOTAL", len(rows)])
    rv.append([])
    rv.append(["Per Portal & Status", ""])
    for (p, s), v in sorted(per.items()):
        rv.append([tracker.safe_text(f"{p} — {s}"), v])
    rv.append([])
    rv.append(["Per CV (status Terkirim)", ""])
    for k, v in sorted(cvn.items(), key=lambda x: -x[1]):
        rv.append([tracker.safe_text(k), v])

    sheets.spreadsheets().values().clear(spreadsheetId=sid, range="Ringkasan").execute()
    sheets.spreadsheets().values().update(
        spreadsheetId=sid, range="Ringkasan!A1", valueInputOption="RAW",
        body={"values": rv}).execute()

    # format
    gid_app, gid_ring = gids["Applications"], gids["Ringkasan"]
    last_row = max(len(values), 1)
    reqs = [
        {"updateSheetProperties": {"properties": {"sheetId": gid_app, "gridProperties": {"frozenRowCount": 1}},
                                   "fields": "gridProperties.frozenRowCount"}},
        {"repeatCell": {"range": {"sheetId": gid_app, "startRowIndex": 0, "endRowIndex": 1},
                        "cell": {"userEnteredFormat": {
                            "backgroundColor": {"red": 0.12, "green": 0.23, "blue": 0.18},
                            "textFormat": {"bold": True, "foregroundColor": {"red": 1, "green": 1, "blue": 1}},
                            "verticalAlignment": "MIDDLE"}},
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)"}},
        {"repeatCell": {"range": {"sheetId": gid_app, "startRowIndex": 1, "endRowIndex": last_row},
                        "cell": {"userEnteredFormat": {"wrapStrategy": "WRAP", "verticalAlignment": "TOP"}},
                        "fields": "userEnteredFormat(wrapStrategy,verticalAlignment)"}},
        {"repeatCell": {"range": {"sheetId": gid_ring, "startRowIndex": 0, "endRowIndex": 1},
                        "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                        "fields": "userEnteredFormat.textFormat.bold"}},
        {"repeatCell": {"range": {"sheetId": gid_app, "startRowIndex": 0, "endRowIndex": last_row,
                                  "startColumnIndex": 6, "endColumnIndex": 7},
                        "cell": {"userEnteredFormat": {"horizontalAlignment": "CENTER"}},
                        "fields": "userEnteredFormat.horizontalAlignment"}},
        # kolom B (Tanggal) — bukan H (CV)
        {"repeatCell": {"range": {"sheetId": gid_app, "startRowIndex": 1, "endRowIndex": last_row,
                                  "startColumnIndex": 1, "endColumnIndex": 2},
                        "cell": {"userEnteredFormat": {"numberFormat": {
                            "type": "DATE_TIME", "pattern": "yyyy-mm-dd hh:mm"}}},
                        "fields": "userEnteredFormat.numberFormat"}},
    ]
    widths = [6, 17, 11, 34, 44, 22, 7, 28, 32, 14, 60, 30]
    for i, w in enumerate(widths):
        reqs.append({"updateDimensionProperties": {
            "range": {"sheetId": gid_app, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1},
            "properties": {"pixelSize": w * 7}, "fields": "pixelSize"}})
    reqs.append({"updateDimensionProperties": {
        "range": {"sheetId": gid_ring, "dimension": "COLUMNS", "startIndex": 0, "endIndex": 1},
        "properties": {"pixelSize": 280}, "fields": "pixelSize"}})
    sheets.spreadsheets().batchUpdate(spreadsheetId=sid, body={"requests": reqs}).execute()

    # verifikasi read-back (aman untuk DB kosong)
    back = sheets.spreadsheets().values().get(
        spreadsheetId=sid, range="Applications!A1:L5").execute().get("values", [])
    tot = sheets.spreadsheets().values().get(
        spreadsheetId=sid, range="Applications!A2:A2000").execute().get("values", [])
    print("baris terisi:", len(tot), "| header:", back[0] if back else [])
    if len(back) > 1:
        print("contoh:", back[1][:5])
    print("URL:", f"https://docs.google.com/spreadsheets/d/{sid}/edit")


if __name__ == "__main__":
    main()
