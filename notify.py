#!/usr/bin/env python3
"""Notifikasi opsional ke Telegram (ringkasan harian) atau cetak ke layar.

Butuh environment variable:
    TELEGRAM_BOT_TOKEN=123456:ABC...     (buat bot via @BotFather)
    TELEGRAM_CHAT_ID=123456789           (chat id Anda)

Tanpa token, script ini hanya mencetak ringkasan (tidak error) sehingga aman
dipanggil di akhir pipeline. Notifikasi TIDAK PERNAH menggagalkan lamaran.

Pakai:
    .venv/bin/python notify.py
    .venv/bin/python notify.py --dry-run
"""
from __future__ import annotations

import argparse
import os

import requests

import core
import report

MAX_LEN = 3500


def build_message(rep: dict, questions: list[tuple[str, str, int]] | None = None) -> str:
    """Susun pesan ringkas (plain text, aman untuk Telegram)."""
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
                  timeout: int = 10) -> bool:
    """Kirim pesan; return False bila env tidak ada / gagal (tidak pernah raise)."""
    token = (token or os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
    chat_id = (chat_id or os.environ.get("TELEGRAM_CHAT_ID", "")).strip()
    if not token or not chat_id:
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text[:MAX_LEN]},
            timeout=timeout,
        )
        if r.status_code != 200:
            return False
        try:
            payload = r.json()
        except ValueError:
            return True
        return bool(payload.get("ok", True))
    except Exception:  # noqa: BLE001
        return False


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

    have_env = bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
                    and os.environ.get("TELEGRAM_CHAT_ID", "").strip())
    if args.dry_run or not have_env:
        print(msg)
        if not args.dry_run:
            print("\n(Telegram dilewati: TELEGRAM_BOT_TOKEN & TELEGRAM_CHAT_ID harus di-set)")
        return 0

    ok = send_telegram(msg)
    print("notifikasi Telegram terkirim" if ok else "notifikasi Telegram gagal (dilewati)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
