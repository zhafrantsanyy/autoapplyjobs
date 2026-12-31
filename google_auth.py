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

TOKEN = Path(os.environ.get("GOOGLE_OAUTH_TOKEN", Path.home() / ".config" / "autoapply" / "google-oauth-token.json"))
STATE = Path(os.environ.get("GOOGLE_AUTH_STATE", TOKEN.with_name("google-auth-state.json")))
REDIRECT = "http://127.0.0.1:8765/"
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
]


def make_flow(verifier: str | None = None) -> Flow:
    d = json.loads(TOKEN.read_text())
    cfg = {
        "web": {
            "client_id": d["client_id"],
            "client_secret": d["client_secret"],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }
    f = Flow.from_client_config(cfg, scopes=SCOPES, redirect_uri=REDIRECT)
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
    a = ap.parse_args()

    if a.url:
        f = make_flow()
        url, state = f.authorization_url(access_type="offline", prompt="consent")
        STATE.write_text(json.dumps({"verifier": f.code_verifier, "state": state}))
        print(url)
        return 0

    if not a.code:
        ap.error("butuh --url atau --code")
    code = a.code.strip()
    if "code=" in code:
        code = parse_qs(urlparse(code).query).get("code", [code])[0]

    st = json.loads(STATE.read_text())
    raw = make_flow(st["verifier"]).fetch_token(code=code)

    old = json.loads(TOKEN.read_text())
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
        print("PERINGATAN: verifikasi refresh gagal:", exc, file=sys.stderr)

    data = json.loads(creds.to_json())
    data["account"] = old.get("account", "")
    TOKEN.write_text(json.dumps(data, indent=2))
    print("token baru disimpan:", TOKEN)
    return 0


if __name__ == "__main__":
    sys.exit(main())
