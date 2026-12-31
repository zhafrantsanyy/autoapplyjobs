#!/usr/bin/env python3
"""Bikin / perbarui Google Sheet tracker lamaran dari data/jobs.db."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

HERE = Path(__file__).resolve().parent
DB = HERE / "data" / "jobs.db"
TOKEN = Path(os.environ.get("GOOGLE_OAUTH_TOKEN", Path.home() / ".config" / "autoapply" / "google-oauth-token.json"))
STATE = HERE / "out" / "tracker-sheet-id.txt"
TITLE = "Job Application Tracker"
WIB = timezone(timedelta(hours=7))

TAMPIL = {
    "submitted": "Terkirim",
    "external_site": "Perlu apply manual (situs employer)",
    "failed": "Gagal (formulir tidak bisa diisi)",
    "submit_button_not_found": "Gagal (tombol submit tidak ketemu)",
}

HEADERS = ["No", "Tanggal (WIB)", "Portal", "Perusahaan", "Posisi", "Lokasi",
           "Skor", "CV", "Status", "Tahap", "Link", "Catatan"]


def creds():
    d = json.loads(TOKEN.read_text())
    c = Credentials(token=d.get("token"), refresh_token=d["refresh_token"],
                    client_id=d["client_id"], client_secret=d["client_secret"],
                    token_uri=d.get("token_uri", "https://oauth2.googleapis.com/token"),
                    scopes=d.get("scopes"))
    if not c.valid:
        c.refresh(Request())
        d["token"] = c.token
        TOKEN.write_text(json.dumps(d, indent=2))
    return c


def wkt(iso):
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(WIB).strftime("%Y-%m-%d %H:%M")


def load_rows():
    conn = sqlite3.connect(DB, timeout=30)
    return conn.execute(
        "SELECT a.portal, a.job_id, a.applied_at, a.cv_path, a.result, j.title, j.company,"
        "       j.location, j.url, j.score"
        " FROM applications a LEFT JOIN jobs j ON j.portal=a.portal AND j.job_id=a.job_id"
        " WHERE a.result IN ('submitted','external_site','failed','submit_button_not_found')"
        " ORDER BY a.applied_at DESC, j.score DESC"
    ).fetchall()


def main() -> None:
    c = creds()
    sheets = build("sheets", "v4", credentials=c)
    drive = build("drive", "v3", credentials=c)

    sid = STATE.read_text().strip() if STATE.exists() and STATE.read_text().strip() else None
    if sid:
        try:
            sheets.spreadsheets().get(spreadsheetId=sid).execute()
        except Exception:
            sid = None

    if not sid:
        body = {
            "properties": {"title": TITLE, "locale": "en_US", "timeZone": "Asia/Jakarta"},
            "sheets": [{"properties": {"title": "Applications", "index": 0}},
                       {"properties": {"title": "Ringkasan", "index": 1}}],
        }
        sp = sheets.spreadsheets().create(body=body, fields="spreadsheetId,spreadsheetUrl").execute()
        sid = sp["spreadsheetId"]
        STATE.write_text(sid)
        print("dibuat:", sp["spreadsheetUrl"])

    meta = sheets.spreadsheets().get(spreadsheetId=sid).execute()
    gids = {s["properties"]["title"]: s["properties"]["sheetId"] for s in meta["sheets"]}

    rows = load_rows()

    values = [HEADERS]
    for i, (portal, job_id, at, cv, result, title, company, loc, url, score) in enumerate(rows, 1):
        link = f'=HYPERLINK("{url}","Buka")' if url else ""
        values.append([
            i, wkt(at), portal, company or "", title or "", loc or "",
            score, cv or "", TAMPIL.get(result, result), "Terkirim", link, "",
        ])

    sheets.spreadsheets().values().clear(spreadsheetId=sid, range="Applications!A1:L2000").execute()
    sheets.spreadsheets().values().update(
        spreadsheetId=sid, range="Applications!A1", valueInputOption="USER_ENTERED",
        body={"values": values}).execute()

    # ringkasan
    hitung: dict[str, int] = {}
    for r in rows:
        k = TAMPIL.get(r[4], r[4])
        hitung[k] = hitung.get(k, 0) + 1
    per: dict[tuple[str, str], int] = {}
    for r in rows:
        k = (r[0], TAMPIL.get(r[4], r[4]))
        per[k] = per.get(k, 0) + 1
    cvn: dict[str, int] = {}
    for r in rows:
        if r[4] == "submitted":
            cvn[r[3] or "?"] = cvn.get(r[3] or "?", 0) + 1
    rv = [["Status", "Jumlah"]]
    for k, v in sorted(hitung.items(), key=lambda x: -x[1]):
        rv.append([k, v])
    rv.append(["TOTAL", len(rows)])
    rv.append([])
    rv.append(["Per Portal & Status", ""])
    for (p, s), v in sorted(per.items()):
        rv.append([f"{p} — {s}", v])
    rv.append([])
    rv.append(["Per CV (status Terkirim)", ""])
    for k, v in sorted(cvn.items(), key=lambda x: -x[1]):
        rv.append([k, v])

    sheets.spreadsheets().values().clear(spreadsheetId=sid, range="Ringkasan!A1:B200").execute()
    sheets.spreadsheets().values().update(
        spreadsheetId=sid, range="Ringkasan!A1", valueInputOption="RAW",
        body={"values": rv}).execute()

    # format
    gid_app, gid_ring = gids["Applications"], gids["Ringkasan"]
    reqs = [
        {"updateSheetProperties": {"properties": {"sheetId": gid_app, "gridProperties": {"frozenRowCount": 1}},
                                   "fields": "gridProperties.frozenRowCount"}},
        {"repeatCell": {"range": {"sheetId": gid_app, "startRowIndex": 0, "endRowIndex": 1},
                        "cell": {"userEnteredFormat": {
                            "backgroundColor": {"red": 0.12, "green": 0.23, "blue": 0.18},
                            "textFormat": {"bold": True, "foregroundColor": {"red": 1, "green": 1, "blue": 1}},
                            "verticalAlignment": "MIDDLE"}},
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)"}},
        {"repeatCell": {"range": {"sheetId": gid_app, "startRowIndex": 1, "endRowIndex": min(len(values), 2000)},
                        "cell": {"userEnteredFormat": {"wrapStrategy": "WRAP", "verticalAlignment": "TOP"}},
                        "fields": "userEnteredFormat(wrapStrategy,verticalAlignment)"}},
        {"repeatCell": {"range": {"sheetId": gid_ring, "startRowIndex": 0, "endRowIndex": 1},
                        "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                        "fields": "userEnteredFormat.textFormat.bold"}},
        {"repeatCell": {"range": {"sheetId": gid_app, "startRowIndex": 0, "endRowIndex": len(values),
                                  "startColumnIndex": 6, "endColumnIndex": 7},
                        "cell": {"userEnteredFormat": {"horizontalAlignment": "CENTER"}},
                        "fields": "userEnteredFormat.horizontalAlignment"}},
        {"repeatCell": {"range": {"sheetId": gid_app, "startRowIndex": 1, "endRowIndex": len(values),
                                  "startColumnIndex": 7, "endColumnIndex": 8},
                        "cell": {"userEnteredFormat": {"numberFormat": {"type": "DATE", "pattern": "yyyy-mm-dd hh:mm"}}},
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

    # verifikasi read-back
    back = sheets.spreadsheets().values().get(
        spreadsheetId=sid, range="Applications!A1:L5").execute()["values"]
    tot = sheets.spreadsheets().values().get(
        spreadsheetId=sid, range="Applications!A2:A2000").execute()["values"]
    print("baris terisi:", len(tot), "| header:", back[0])
    print("contoh:", back[1][:5])
    print("URL:", f"https://docs.google.com/spreadsheets/d/{sid}/edit")


if __name__ == "__main__":
    main()
