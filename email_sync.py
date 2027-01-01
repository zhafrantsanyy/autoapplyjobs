#!/usr/bin/env python3
"""Sinkronisasi kabar lamaran dari email (opsional, READ-ONLY).

Memindai email masuk (via IMAP atau Gmail API read-only) untuk mencocokkan balasan
dari perusahaan yang pernah dilamar, lalu menyimpannya sebagai USULAN di tabel
`email_suggestions` agar pengguna memeriksa & menyetujui dari dashboard.

Yang dideteksi:
- `confirmed` : konfirmasi lamaran diterima (memverifikasi `submit_unconfirmed` → `submitted`)
- `offer`     : penawaran kerja / offering letter
- `interview` : undangan wawancara / tes / psikotes / technical test
- `rejected`  : penolakan lamaran (otomatis menghentikan pengingat follow-up setelah disetujui)
- `replied`   : balasan umum dari perusahaan terkait lamaran

Keamanan:
- Akses strictly READ-ONLY (IMAP SELECT readonly=True / Gmail scope gmail.readonly).
- Password IMAP disimpan terpisah di `secrets/email-imap.json` (izin 0600), tidak di `config.yaml`.

Pakai:
    .venv/bin/python email_sync.py --scan
    .venv/bin/python email_sync.py --list
"""
from __future__ import annotations

import argparse
import base64
import email
import imaplib
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from pathlib import Path

import core
import outcomes

_OFFER_RE = re.compile(
    r"\b(job\s+offer|offering\s+letter|offer\s+letter|pleased\s+to\s+offer|penawaran\s+kerja|"
    r"surat\s+penawaran|congratulations.*offer)\b",
    re.I,
)
_INTERVIEW_RE = re.compile(
    r"\b(interview|wawancara|undang(?:an)?\s+(?:wawancara|interview|tes|psikotes)|"
    r"technical\s+test|coding\s+test|online\s+test|assessment\s+test|psikotes|"
    r"schedule\s+(?:a\s+)?(?:call|interview)|meet\.google\.com|zoom\.us/j|teams\.microsoft\.com)\b",
    re.I,
)
_REJECT_RE = re.compile(
    r"\b(unfortunately|regret\s+to\s+inform|not\s+(?:moving|proceeding)\s+forward|"
    r"other\s+candidates|position\s+has\s+been\s+filled|decided\s+not\s+to\s+proceed|"
    r"tidak\s+dapat\s+melanjutkan|belum\s+dapat\s+melanjutkan|belum\s+berhasil|"
    r"belum\s+sesuai\s+dengan\s+kebutuhan|maaf.*lamaran)\b",
    re.I,
)
_CONFIRM_RE = re.compile(
    r"\b(application\s+(?:has\s+been\s+)?received|thank\s+you\s+for\s+applying|"
    r"we\s+received\s+your\s+application|lamaran\s+(?:anda|kamu)\s+(?:telah\s+)?(?:kami\s+)?(?:terima|terkirim)|"
    r"terima\s+kasih\s+telah\s+melamar|successfully\s+applied)\b",
    re.I,
)
_JOB_HINT_RE = re.compile(
    r"\b(application|lamaran|recruitment|rekrutmen|career|karier|karir|hiring|candidate|kandidat|"
    r"vacancy|lowongan|position|posisi|talent|hrd|hr\b)\b",
    re.I,
)


def secret_path() -> Path:
    return core.HERE / "secrets" / "email-imap.json"


def save_imap_password(password: str) -> None:
    core.write_private(secret_path(), json.dumps({"password": str(password or "").strip()}))


def load_imap_password() -> str:
    try:
        return str(json.loads(secret_path().read_text(encoding="utf-8")).get("password") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def clear_imap_password() -> None:
    secret_path().unlink(missing_ok=True)


def classify_email(subject: str, body: str) -> str:
    """Klasifikasikan email lamaran → 'offer' | 'interview' | 'rejected' | 'confirmed' | 'replied' | ''."""
    text = f"{subject or ''}\n{body or ''}"
    if _OFFER_RE.search(text):
        return "offer"
    if _REJECT_RE.search(text):
        return "rejected"
    if _INTERVIEW_RE.search(text):
        return "interview"
    if _CONFIRM_RE.search(text):
        return "confirmed"
    if _JOB_HINT_RE.search(text):
        return "replied"
    return ""


def _decode_mime(value: str | None) -> str:
    if not value:
        return ""
    parts = []
    for chunk, enc in decode_header(value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(enc or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return core.clean(" ".join(parts))


def _extract_body(msg) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "")
            if ctype == "text/plain" and "attachment" not in disp.lower():
                payload = part.get_payload(decode=True)
                if payload:
                    return core.clean(payload.decode(part.get_content_charset() or "utf-8", errors="replace"))[:2000]
        return ""
    payload = msg.get_payload(decode=True)
    if not payload:
        return ""
    return core.clean(payload.decode(msg.get_content_charset() or "utf-8", errors="replace"))[:2000]


def match_application(conn: sqlite3.Connection, sender: str, subject: str, body: str) -> dict | None:
    """Cocokkan email masuk dengan lamaran (submitted / submit_unconfirmed) berdasarkan perusahaan & posisi."""
    hay = f"{sender or ''} {subject or ''} {(body or '')[:800]}"
    hay_norm = f" {core.norm(hay)} "
    rows = conn.execute(
        "SELECT a.portal, a.job_id, a.result, a.applied_at, j.company, j.title"
        " FROM applications a"
        " JOIN (SELECT MAX(id) AS id FROM applications WHERE result IN ('submitted','submit_unconfirmed')"
        "       GROUP BY portal, job_id) last ON last.id = a.id"
        " JOIN jobs j ON j.portal=a.portal AND j.job_id=a.job_id"
        " ORDER BY a.applied_at DESC LIMIT 300"
    ).fetchall()
    best: tuple[int, dict] | None = None
    for r in rows:
        comp = core.normalize_company(r["company"] or "")
        if not comp or len(comp) < 3:
            continue
        score_hit = 0
        if f" {comp} " in hay_norm:
            score_hit += 10
        else:
            # cek domain sender (mis. @majujaya.co.id untuk "Maju Jaya")
            compact = comp.replace(" ", "")
            if len(compact) >= 4 and compact in (sender or "").lower():
                score_hit += 8
        if not score_hit:
            continue
        title_norm = core.norm(r["title"] or "")
        if title_norm and f" {title_norm} " in hay_norm:
            score_hit += 6
        else:
            words = [w for w in title_norm.split() if len(w) >= 4]
            score_hit += sum(1 for w in words[:4] if f" {w} " in hay_norm)
        if best is None or score_hit > best[0]:
            best = (score_hit, dict(r))
    return best[1] if best else None


def ingest_messages(conn: sqlite3.Connection, messages: list[dict]) -> dict:
    """Cocokkan daftar email mentah ke tabel `email_suggestions`. Return ringkasan jumlah."""
    added = 0
    matched = 0
    for m in messages:
        eid = str(m.get("id") or "").strip()
        sender = core.clean(m.get("sender") or "")[:200]
        subject = core.clean(m.get("subject") or "")[:300]
        body = core.clean(m.get("body") or "")[:1200]
        received = str(m.get("received_at") or core.now_iso())[:32]
        if not eid:
            continue
        stage = classify_email(subject, body)
        if not stage:
            continue
        app = match_application(conn, sender, subject, body)
        if app is None:
            continue
        # 'confirmed' hanya relevan bila lamaran masih submit_unconfirmed
        if stage == "confirmed" and app["result"] != "submit_unconfirmed":
            continue
        matched += 1
        cur = conn.execute(
            "INSERT OR IGNORE INTO email_suggestions"
            " (portal, job_id, email_id, sender, subject, received_at, suggested_stage, snippet, status, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,'pending',?)",
            (app["portal"], app["job_id"], eid, sender, subject, received, stage, body[:300], core.now_iso()),
        )
        if cur.rowcount:
            added += 1
    conn.commit()
    return {"checked": len(messages), "matched": matched, "added": added}


def fetch_imap_messages(host: str, port: int, user: str, password: str, days: int = 14, limit: int = 80) -> list[dict]:
    """Ambil email terbaru via IMAP secara READ-ONLY."""
    if not host or not user or not password:
        raise ValueError("Host IMAP, email, dan password aplikasi wajib diisi")
    since = (datetime.now(timezone.utc) - timedelta(days=max(1, days))).strftime("%d-%b-%Y")
    out: list[dict] = []
    with imaplib.IMAP4_SSL(host, int(port or 993)) as box:
        box.login(user, password)
        box.select("INBOX", readonly=True)
        typ, data = box.search(None, "SINCE", since)
        if typ != "OK" or not data or not data[0]:
            return out
        ids = data[0].split()[-limit:]
        for uid in reversed(ids):
            t2, msg_data = box.fetch(uid, "(RFC822)")
            if t2 != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            mid = _decode_mime(msg.get("Message-ID")) or f"imap:{uid.decode(errors='ignore')}"
            out.append({
                "id": mid,
                "sender": _decode_mime(msg.get("From")),
                "subject": _decode_mime(msg.get("Subject")),
                "received_at": _decode_mime(msg.get("Date")),
                "body": _extract_body(msg),
            })
    return out


def fetch_gmail_messages(days: int = 14, limit: int = 80) -> list[dict]:
    """Ambil email terbaru via Gmail API (read-only) menggunakan token dari google_auth.py --gmail."""
    import google_auth
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    if not google_auth.TOKEN.exists():
        raise ValueError("Token Google belum ada. Jalankan google_auth.py --url --gmail dulu.")
    creds = Credentials.from_authorized_user_file(str(google_auth.TOKEN), [google_auth.GMAIL_SCOPE])
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
    res = svc.users().messages().list(userId="me", q=f"newer_than:{max(1, days)}d", maxResults=limit).execute()
    out: list[dict] = []
    for item in res.get("messages") or []:
        detail = svc.users().messages().get(userId="me", id=item["id"], format="full").execute()
        hdrs = {h["name"].lower(): h["value"] for h in (detail.get("payload") or {}).get("headers") or []}
        body = detail.get("snippet") or ""
        parts = (detail.get("payload") or {}).get("parts") or []
        for p in parts:
            if p.get("mimeType") == "text/plain" and (p.get("body") or {}).get("data"):
                raw = base64.urlsafe_b64decode(p["body"]["data"] + "==")
                body = raw.decode("utf-8", errors="replace")[:2000]
                break
        out.append({
            "id": f"gmail:{item['id']}",
            "sender": hdrs.get("from", ""),
            "subject": hdrs.get("subject", ""),
            "received_at": hdrs.get("date", ""),
            "body": body,
        })
    return out


def scan_inbox(conn: sqlite3.Connection, cfg: dict | None = None, days: int = 14) -> dict:
    """Jalankan pemindaian inbox sesuai mode di config.yaml (imap / gmail)."""
    cfg = cfg if cfg is not None else core.load_config()
    mode = str(cfg.get("email_sync_mode") or "imap").lower()
    if mode == "gmail":
        msgs = fetch_gmail_messages(days=days)
    else:
        msgs = fetch_imap_messages(
            str(cfg.get("email_imap_host") or ""),
            int(cfg.get("email_imap_port") or 993),
            str(cfg.get("email_imap_user") or ""),
            load_imap_password(),
            days=days,
        )
    return ingest_messages(conn, msgs)


def list_suggestions(conn: sqlite3.Connection, status: str = "pending") -> list[dict]:
    rows = conn.execute(
        "SELECT s.*, j.title, j.company FROM email_suggestions s"
        " LEFT JOIN jobs j ON j.portal=s.portal AND j.job_id=s.job_id"
        " WHERE s.status=? ORDER BY s.id DESC LIMIT 100",
        (status,),
    ).fetchall()
    labels = {**outcomes.STAGES, "confirmed": "Konfirmasi terkirim"}
    return [{
        "id": r["id"], "portal": r["portal"], "job_id": r["job_id"],
        "title": r["title"] or "(tanpa judul)", "company": r["company"] or "",
        "sender": r["sender"] or "", "subject": r["subject"] or "",
        "received_at": r["received_at"] or "", "snippet": r["snippet"] or "",
        "suggested_stage": r["suggested_stage"],
        "stage_label": labels.get(r["suggested_stage"], r["suggested_stage"]),
    } for r in rows]


def apply_suggestion(conn: sqlite3.Connection, suggestion_id: int, accept: bool = True) -> str:
    """Terapkan atau abaikan satu usulan dari email."""
    row = conn.execute("SELECT * FROM email_suggestions WHERE id=?", (suggestion_id,)).fetchone()
    if row is None:
        raise ValueError("Usulan email tidak ditemukan")
    if not accept:
        conn.execute("UPDATE email_suggestions SET status='dismissed' WHERE id=?", (suggestion_id,))
        conn.commit()
        return "Usulan email diabaikan"
    portal, job_id, stage = row["portal"], row["job_id"], row["suggested_stage"]
    if stage == "confirmed":
        app = conn.execute(
            "SELECT cv_path, cover_letter FROM applications WHERE portal=? AND job_id=?"
            " ORDER BY id DESC LIMIT 1", (portal, job_id),
        ).fetchone()
        core.clear_results(conn, portal, job_id, ("submit_unconfirmed",))
        core.record_application(conn, portal, job_id, app["cv_path"] if app else "",
                                app["cover_letter"] if app else "", "submitted", "email_confirmed")
        conn.execute("UPDATE jobs SET status='applied' WHERE portal=? AND job_id=?", (portal, job_id))
        msg = "Lamaran dikonfirmasi terkirim dari email"
    elif stage in outcomes.STAGES:
        outcomes.set_stage(conn, portal, job_id, stage)
        msg = f"Tahap diperbarui ke {outcomes.STAGES[stage]}"
    else:
        raise ValueError(f"Tahap tidak dikenal: {stage}")
    conn.execute("UPDATE email_suggestions SET status='accepted' WHERE id=?", (suggestion_id,))
    conn.commit()
    return msg


def main() -> int:
    ap = argparse.ArgumentParser(description="Sinkronisasi kabar lamaran dari email (read-only)")
    ap.add_argument("--scan", action="store_true", help="pindai inbox dan buat usulan")
    ap.add_argument("--list", action="store_true", help="tampilkan usulan yang menunggu konfirmasi")
    ap.add_argument("--days", type=int, default=14)
    args = ap.parse_args()

    conn = core.connect()
    try:
        if args.scan:
            res = scan_inbox(conn, days=args.days)
            print(f"Email diperiksa: {res['checked']} | cocok lamaran: {res['matched']} | usulan baru: {res['added']}")
        if args.list or not args.scan:
            rows = list_suggestions(conn)
            if not rows:
                print("Tidak ada usulan email yang menunggu.")
            for r in rows:
                print(f"  #{r['id']} [{r['stage_label']}] {r['title']} ({r['company']}) — {r['subject']}")
    except ValueError as exc:
        print(f"Gagal: {exc}")
        return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
