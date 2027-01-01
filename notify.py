#!/usr/bin/env python3
"""Notifikasi multi-channel (Telegram, Discord Webhook, Email SMTP) & alert real-time.

Kredensial bisa diisi dari dashboard (disimpan di `secrets/notify.json`, izin 0600)
atau lewat environment variable:
    TELEGRAM_BOT_TOKEN=123456:ABC...
    TELEGRAM_CHAT_ID=123456789
    DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...

Tanpa kredensial, script ini hanya mencetak ringkasan (tidak error) sehingga aman
dipanggil di akhir pipeline. Notifikasi TIDAK PERNAH menggagalkan lamaran.

Pakai:
    .venv/bin/python notify.py
    .venv/bin/python notify.py --dry-run
"""
from __future__ import annotations

import argparse
import json
import os
import smtplib
import threading
import time
from email.message import EmailMessage
from pathlib import Path

import requests

import core
import report

MAX_LEN = 3500
DISCORD_MAX_LEN = 1900
_ALERT_LOCK = threading.Lock()
_LAST_ALERT: dict[str, float] = {}
ALERT_COOLDOWN = 120.0      # detik agar alert yang sama tidak spam


def secrets_path() -> Path:
    return core.HERE / "secrets" / "notify.json"


def load_secrets() -> dict:
    try:
        data = json.loads(secrets_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_secrets(updates: dict) -> None:
    cur = load_secrets()
    for k, v in (updates or {}).items():
        if v is None:
            continue
        cur[k] = str(v).strip()
    core.write_private(secrets_path(), json.dumps(cur, indent=2, ensure_ascii=False))


def clear_secrets() -> None:
    secrets_path().unlink(missing_ok=True)


def telegram_credentials() -> tuple[str, str]:
    sec = load_secrets()
    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or sec.get("telegram_bot_token") or "").strip()
    chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or sec.get("telegram_chat_id") or "").strip()
    return token, chat_id


def discord_webhook() -> str:
    sec = load_secrets()
    return (os.environ.get("DISCORD_WEBHOOK_URL") or sec.get("discord_webhook_url") or "").strip()


def build_message(rep: dict, questions: list[tuple[str, str, int]] | None = None) -> str:
    """Susun pesan ringkas (plain text, aman untuk Telegram/Discord/Email)."""
    q = rep.get("quota") or {}
    lines = ["AutoApply — ringkasan"]
    lines.append(f"Kuota 24 jam: {q.get('used_24h', 0)}/{q.get('cap', 0)} (sisa {q.get('remaining', 0)})")
    lines.append(f"Antrean LinkedIn: {rep.get('linkedin_waiting', 0)} (queued/needs_review)")
    lines.append(f"CV terindeks: {rep.get('cvs', 0)}")
    by_ps = rep.get("jobs_by_portal_status") or {}
    if by_ps:
        lines.append("Lowongan: " + ", ".join(f"{k}={v}" for k, v in sorted(by_ps.items())))
    by_res = rep.get("applications_by_result") or {}
    if by_res:
        lines.append("Lamaran: " + ", ".join(f"{k}={v}" for k, v in sorted(by_res.items())))
    top = rep.get("top_jobs") or []
    if top:
        lines.append("Top lowongan siap dilamar:")
        for j in top[:5]:
            lines.append(f"- [{float(j.get('score') or 0):.0f}] {(j.get('title') or '')[:60]}"
                         f" — {(j.get('company') or '')[:30]} ({j.get('portal')})")
    if questions:
        lines.append("Perlu aturan/cek (pertanyaan macet):")
        for status, text_q, n in questions[:5]:
            lines.append(f"- {n}x [{status}] {text_q[:90]}")
    msg = "\n".join(str(x) for x in lines)
    if len(msg) > MAX_LEN:
        msg = msg[: MAX_LEN - 3] + "..."
    return msg


def send_telegram(text: str, token: str | None = None, chat_id: str | None = None,
                  timeout: int = 10, reply_markup: dict | None = None) -> bool:
    """Kirim pesan Telegram; return False bila token/chat_id kosong atau gagal (tidak pernah raise)."""
    env_tok, env_chat = telegram_credentials()
    token = (token or env_tok).strip()
    chat_id = (chat_id or env_chat).strip()
    if not token or not chat_id:
        return False
    payload: dict = {"chat_id": chat_id, "text": text[:MAX_LEN]}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json=payload,
            timeout=timeout,
        )
        if r.status_code != 200:
            return False
        try:
            data = r.json()
        except ValueError:
            return True
        return bool(data.get("ok", True))
    except Exception:  # noqa: BLE001
        return False


def send_discord(text: str, webhook_url: str | None = None, timeout: int = 10) -> bool:
    """Kirim pesan ke Discord Webhook; return False bila kosong atau gagal."""
    url = (webhook_url or discord_webhook()).strip()
    if not url or not url.lower().startswith(("https://discord.com/api/webhooks/", "https://discordapp.com/api/webhooks/")):
        return False
    try:
        r = requests.post(url, json={"content": text[:DISCORD_MAX_LEN]}, timeout=timeout)
        return 200 <= r.status_code < 300
    except Exception:  # noqa: BLE001
        return False


def send_email_alert(subject: str, text: str, creds: dict | None = None, timeout: int = 15) -> bool:
    """Kirim ringkasan/alert lewat SMTP TLS (opsional)."""
    sec = creds if creds is not None else load_secrets()
    host = str(sec.get("smtp_host") or "").strip()
    user = str(sec.get("smtp_user") or "").strip()
    pw = str(sec.get("smtp_password") or "").strip()
    to_addr = str(sec.get("smtp_to") or user).strip()
    try:
        port = int(sec.get("smtp_port") or 587)
    except (TypeError, ValueError):
        port = 587
    if not host or not user or not pw or not to_addr:
        return False
    msg = EmailMessage()
    msg["Subject"] = subject[:160]
    msg["From"] = user
    msg["To"] = to_addr
    msg.set_content(text[:MAX_LEN])
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=timeout) as srv:
                srv.login(user, pw)
                srv.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as srv:
                srv.starttls()
                srv.login(user, pw)
                srv.send_message(msg)
        return True
    except Exception:  # noqa: BLE001
        return False


def send_all(text: str, subject: str = "AutoApply — ringkasan", cfg: dict | None = None) -> dict[str, bool | None]:
    """Kirim ke semua kanal yang aktif / memiliki kredensial."""
    cfg = cfg if cfg is not None else core.load_config()
    results: dict[str, bool | None] = {"telegram": None, "discord": None, "email": None}
    tok, cid = telegram_credentials()
    if tok and cid and (cfg.get("notify_telegram_enabled") is True or bool(os.environ.get("TELEGRAM_BOT_TOKEN"))):
        results["telegram"] = send_telegram(text, tok, cid)
    hook = discord_webhook()
    if hook and (cfg.get("notify_discord_enabled") is True or bool(os.environ.get("DISCORD_WEBHOOK_URL"))):
        results["discord"] = send_discord(text, hook)
    if cfg.get("notify_email_enabled") is True:
        results["email"] = send_email_alert(subject, text)
    return results


def send_alert(event_type: str, detail: str, cfg: dict | None = None) -> dict[str, bool | None]:
    """Kirim alert real-time (captcha, login habis, pertanyaan baru, gagal) dengan cooldown."""
    cfg = cfg if cfg is not None else core.load_config()
    if cfg.get("notify_alerts", True) is False:
        return {"telegram": None, "discord": None, "email": None}
    # satu formulir bisa punya banyak pertanyaan: cukup satu kabar, rinciannya ada di dashboard
    key = event_type if event_type == "question" else f"{event_type}:{detail[:60]}"
    now_m = time.monotonic()
    with _ALERT_LOCK:
        # monotonic() dihitung sejak komputer menyala, jadi 0 bukan berarti "sudah lama"
        last = _LAST_ALERT.get(key)
        if last is not None and now_m - last < ALERT_COOLDOWN:
            return {"telegram": None, "discord": None, "email": None}
        _LAST_ALERT[key] = now_m
    titles = {
        "captcha": "AutoApply Alert: Captcha / Cloudflare",
        "login_required": "AutoApply Alert: Sesi Login Habis",
        "question": "AutoApply Alert: Pertanyaan Screening Baru",
        "failed": "AutoApply Alert: Proses Gagal",
    }
    subj = titles.get(event_type, f"AutoApply Alert: {event_type}")
    body = f"{subj}\n{detail}"
    return send_all(body, subject=subj, cfg=cfg)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="cetak pesan tanpa mengirim")
    ap.add_argument("--questions", type=int, default=5)
    args = ap.parse_args()

    try:
        conn = core.connect()
        try:
            rep = report.db_report(conn)
        finally:
            conn.close()
        stats = report.question_stats(core.OUT / "questions.jsonl", args.questions) if args.questions else []
        msg = build_message(rep, stats)
    except Exception as exc:  # noqa: BLE001
        print(f"notify dilewati (gagal menyusun ringkasan: {str(exc)[:80]})")
        return 0

    tok, cid = telegram_credentials()
    hook = discord_webhook()
    cfg = core.load_config()
    any_channel = bool((tok and cid) or hook or cfg.get("notify_email_enabled"))
    if args.dry_run or not any_channel:
        print(msg)
        if not args.dry_run:
            print("\n(Notifikasi dilewati: atur Telegram/Discord/Email di Pengaturan > Notifikasi atau env var)")
        return 0

    res = send_all(msg, cfg=cfg)
    sent = [k for k, v in res.items() if v is True]
    failed = [k for k, v in res.items() if v is False]
    if sent:
        print("notifikasi terkirim:", ", ".join(sent))
    if failed:
        print("notifikasi gagal (dilewati):", ", ".join(failed))
    if not sent and not failed:
        print(msg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
