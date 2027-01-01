#!/usr/bin/env python3
"""Cetak URL consent Google, tukar kode → refresh token, simpan ke token json.

Pakai:
  python3 google_auth.py --url
  python3 google_auth.py --code "<URL redirect lengkap atau kode saja>"
"""
import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

import core

TOKEN = Path(os.environ.get("GOOGLE_OAUTH_TOKEN", Path.home() / ".config" / "autoapply" / "google-oauth-token.json"))
STATE = Path(os.environ.get("GOOGLE_AUTH_STATE", TOKEN.with_name("google-auth-state.json")))
REDIRECT = "http://127.0.0.1:8765/"
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"


def make_flow(verifier: str | None = None, include_gmail: bool = False) -> Flow:
    d = json.loads(TOKEN.read_text(encoding="utf-8"))
    cfg = {
        "web": {
            "client_id": d["client_id"],
            "client_secret": d["client_secret"],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }
    scopes = [*SCOPES, GMAIL_SCOPE] if include_gmail else SCOPES
    f = Flow.from_client_config(cfg, scopes=scopes, redirect_uri=REDIRECT)
    if verifier:
        f.code_verifier = verifier
    return f


def pick(obj, *keys):
    """Ambil field dari OAuth2Token (dict-like) maupun objek Credentials."""
    for k in keys:
        if isinstance(obj, dict) and obj.get(k):
            return obj[k]
        v = getattr(obj, k, None)
        if v:
            return v
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", action="store_true")
    ap.add_argument("--code")
    ap.add_argument("--gmail", action="store_true", help="sertakan izin baca Gmail (read-only) untuk email_sync.py")
    a = ap.parse_args()

    if not TOKEN.exists():
        print(f"Token file tidak ada: {TOKEN}\nBuat OAuth client (Desktop) dan simpan "
              "client_id + client_secret di file itu dulu.", file=sys.stderr)
        return 1
    core.harden_file(TOKEN)

    if a.url:
        f = make_flow(include_gmail=a.gmail)
        url, state = f.authorization_url(access_type="offline", prompt="consent")
        core.write_private(STATE, json.dumps({"verifier": f.code_verifier, "state": state, "gmail": bool(a.gmail)}))
        print(url)
        return 0

    if not a.code:
        ap.error("butuh --url atau --code")
    raw_code = a.code.strip()
    state_in = None
    if "code=" in raw_code:
        q = parse_qs(urlparse(raw_code).query)
        raw_code = q.get("code", [raw_code])[0]
        state_in = (q.get("state") or [None])[0]
    if not STATE.exists():
        print("State OAuth tidak ditemukan — jalankan --url dulu.", file=sys.stderr)
        return 1
    core.harden_file(STATE)
    st = json.loads(STATE.read_text(encoding="utf-8"))
    if not state_in:
        print("GAGAL: sertakan URL redirect lengkap (mengandung parameter state).", file=sys.stderr)
        return 1
    if not st.get("state") or state_in != st["state"]:
        print("GAGAL: parameter state tidak cocok (kemungkinan CSRF).", file=sys.stderr)
        return 1

    try:
        raw = make_flow(st["verifier"], include_gmail=bool(st.get("gmail"))).fetch_token(code=raw_code)
    except Exception as exc:  # noqa: BLE001
        print("GAGAL tukar kode:", str(exc)[:200], file=sys.stderr)
        return 1

    old = json.loads(TOKEN.read_text(encoding="utf-8"))
    access = pick(raw, "token", "access_token")
    refresh = pick(raw, "refresh_token", "refreshToken")
    scopes = pick(raw, "scopes", "scope", "_new_scope") or SCOPES
    if isinstance(scopes, str):
        scopes = scopes.split()
    print("refresh token dari Google:", "ada" if refresh else "TIDAK ADA")
    if not refresh:
        print("GAGAL: Google tidak mengirim refresh_token", file=sys.stderr)
        return 1

    creds = Credentials(
        token=access, refresh_token=refresh, token_uri=old.get("token_uri", "https://oauth2.googleapis.com/token"),
        client_id=old["client_id"], client_secret=old["client_secret"], scopes=list(scopes),
    )
    try:
        creds.refresh(Request())  # verifikasi refresh token benar-benar hidup
        print("verifikasi refresh: OK")
    except Exception as exc:  # noqa: BLE001
        print("GAGAL: verifikasi refresh token gagal, token lama tidak ditimpa:", exc, file=sys.stderr)
        return 1

    data = json.loads(creds.to_json())
    data["account"] = old.get("account", "")
    core.write_private(TOKEN, json.dumps(data, indent=2))
    try:
        STATE.unlink()
    except OSError:
        pass
    print("token baru disimpan:", TOKEN)
    return 0


if __name__ == "__main__":
    sys.exit(main())
