#!/usr/bin/env python3
"""Sinkronisasi kabar lamaran dari email (opsional, READ-ONLY).

Memindai email masuk (via IMAP atau Gmail API read-only) untuk mencocokkan balasan
dari perusahaan yang pernah dilamar, lalu menyimpannya sebagai USULAN di tabel
`email_suggestions` agar pengguna memeriksa & menyetujui dari dashboard.

Yang dideteksi:
- `confirmed` : konfirmasi lamaran diterima (memverifikasi `submit_unconfirmed` → `submitted`)
- `offer`     : penawaran kerja / offering letter
- `test`      : undangan tes / psikotes / technical test
- `interview` : undangan wawancara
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
from email.errors import HeaderParseError
from email.header import decode_header
from email.utils import parsedate_to_datetime
from pathlib import Path

import core
import outcomes

_OFFER_RE = re.compile(
    r"\b(offering\s+letter|offer\s+letter|(?:pleased|happy|delighted)\s+to\s+offer|"
    r"surat\s+penawaran|congratulations.{0,80}offer)\b",
    re.I,
)
# undangan yang pasti. Kata "interview"/"test" saja belum cukup: konfirmasi lamaran biasanya
# berbunyi "kalau cocok, kami hubungi untuk interview"
_INVITE_RE = re.compile(
    r"\b(undang(?:an)?\s+(?:untuk\s+)?(?:mengikuti\s+)?(?:wawancara|interview|tes|psikotes)|"
    r"mengundang\b.{0,60}\b(?:wawancara|interview|tes|psikotes)|"
    r"invit(?:e|ed|ation)\b.{0,60}\b(?:interview|test|assessment)|"
    r"(?:jadwal|schedule)\w*\s+(?:\w+\s+){0,2}(?:wawancara|interview|call|tes|test)|"
    r"(?:interview|wawancara)\s+(?:invitation|schedule|confirmation)|"
    r"meet\.google\.com|zoom\.us/j|teams\.microsoft\.com)\b",
    re.I,
)
_TEST_RE = re.compile(
    r"\b(technical\s+test|coding\s+test|online\s+test|assessment\s+test|online\s+assessment|psikotes|psychotest|"
    r"tes\s+(?:online|tertulis|teknis|kemampuan))\b",
    re.I,
)
_INTERVIEW_RE = re.compile(r"\b(interview|wawancara)\b", re.I)
_WEAK_OFFER_RE = re.compile(r"\b(job\s+offer|penawaran\s+kerja)\b", re.I)
_REJECT_RE = re.compile(
    r"\b(unfortunately|regret\s+to\s+inform|not\s+(?:moving|proceeding)\s+forward|"
    r"other\s+candidates|position\s+has\s+been\s+filled|decided\s+not\s+to\s+proceed|"
    r"tidak\s+dapat\s+melanjutkan|belum\s+dapat\s+melanjutkan|belum\s+berhasil|"
    r"belum\s+sesuai\s+dengan\s+kebutuhan|(?:tidak|belum)\s+(?:lolos|terpilih))\b",
    re.I,
)
_CONFIRM_RE = re.compile(
    r"\b(application\s+(?:has\s+been\s+)?received|thank\s+you\s+for\s+applying|"
    r"we\s+received\s+your\s+application|lamaran\s+(?:anda|kamu)\s+(?:telah\s+)?(?:kami\s+)?(?:terima|terkirim)|"
    r"terima\s+kasih\s+telah\s+melamar|successfully\s+applied)\b",
    re.I,
)
# rekomendasi lowongan & buletin portal: menyebut nama perusahaan, tapi bukan balasan
_ALERT_RE = re.compile(
    r"(job[\s-]*alerts?|jobalerts|new jobs? (?:for|match)|jobs? you (?:may|might)|recommended jobs?|"
    r"lowongan (?:baru|rekomendasi|untuk (?:kamu|anda))|rekomendasi lowongan|is hiring|sedang merekrut|newsletter)",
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
    """Klasifikasikan email lamaran → 'offer' | 'rejected' | 'test' | 'interview' | 'confirmed' | 'replied' | ''."""
    text = f"{subject or ''}\n{body or ''}"
    if _OFFER_RE.search(text):
        return "offer"
    if _REJECT_RE.search(text):
        return "rejected"
    invited = _INVITE_RE.search(text)
    if not invited and _CONFIRM_RE.search(text):
        return "confirmed"
    if _ALERT_RE.search(subject or "") and not invited:
        return ""
    if _WEAK_OFFER_RE.search(text):
        return "offer"
    if _TEST_RE.search(text) and not _INTERVIEW_RE.search(subject or ""):
        return "test"
    if invited or _INTERVIEW_RE.search(text):
        return "interview"
    if _JOB_HINT_RE.search(text):
        return "replied"
    return ""


def _decode_bytes(raw: bytes, charset: str | None) -> str:
    """Pengirim bisa menulis charset apa saja ('unknown-8bit'); satu email aneh tidak boleh menggagalkan semua."""
    try:
        return raw.decode(charset or "utf-8", errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _decode_mime(value) -> str:
    if not value:
        return ""
    try:
        chunks = decode_header(str(value))
    except (HeaderParseError, ValueError):
        return core.clean(value)
    return core.clean("".join(_decode_bytes(c, enc) if isinstance(c, bytes) else str(c) for c, enc in chunks))


def _html_to_text(raw: str) -> str:
    raw = re.sub(r"<(style|script|head)\b.*?</\1\s*>", " ", raw, flags=re.I | re.S)
    return core.clean(re.sub(r"<[^>]+>", " ", raw))


def _extract_body(msg) -> str:
    """Isi teks email; kalau hanya ada versi HTML (umum di email rekrutmen), tag-nya dibuang."""
    found = {"text/plain": "", "text/html": ""}
    for part in msg.walk():
        ctype = part.get_content_type()
        if found.get(ctype) != "" or "attachment" in str(part.get("Content-Disposition") or "").lower():
            continue
        text = _decode_bytes(part.get_payload(decode=True) or b"", part.get_content_charset())
        found[ctype] = _html_to_text(text) if ctype == "text/html" else core.clean(text)
    return (found["text/plain"] or found["text/html"])[:2000]


def _gmail_body(payload: dict) -> str:
    """Isi teks dari struktur Gmail API; bagian teksnya bisa bersarang di dalam multipart."""
    found = {"text/plain": "", "text/html": ""}
    stack = [payload or {}]
    while stack:
        part = stack.pop(0)
        raw = (part.get("body") or {}).get("data")
        ctype = part.get("mimeType")
        if raw and found.get(ctype) == "" and not part.get("filename"):
            text = _decode_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)), "utf-8")
            found[ctype] = _html_to_text(text) if ctype == "text/html" else core.clean(text)
        stack = list(part.get("parts") or []) + stack
    return (found["text/plain"] or found["text/html"])[:2000]


def _parse_time(value) -> datetime | None:
    """Waktu dari header Date (RFC 2822) atau ISO; None bila tidak terbaca."""
    raw = str(value or "").strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(raw)
        except (TypeError, ValueError, IndexError):
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def match_application(conn: sqlite3.Connection, sender: str, subject: str, body: str,
                      received_at: str = "", stage: str = "") -> dict | None:
    """Cocokkan email masuk dengan lamaran (submitted / submit_unconfirmed) berdasarkan perusahaan & posisi.

    Email yang datang sebelum lamarannya dikirim pasti tentang hal lain. Konfirmasi lamaran
    diutamakan untuk lamaran yang memang masih menunggu kepastian.
    """
    received = _parse_time(received_at)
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
        applied = _parse_time(r["applied_at"])
        if received and applied and received < applied - timedelta(minutes=10):   # jam server bisa beda sedikit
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
        if stage == "confirmed" and r["result"] == "submit_unconfirmed":
            score_hit += 1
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
        app = match_application(conn, sender, subject, body, received, stage)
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
    try:
        import google_auth
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError as exc:          # tidak ikut di aplikasi terpasang (packaging/build.py)
        raise ValueError("Mode Gmail API hanya tersedia kalau dijalankan dari kode sumber. "
                         "Pakai mode IMAP dengan App Password.") from exc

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
        body = _gmail_body(detail.get("payload") or {}) or body
        out.append({
            "id": f"gmail:{item['id']}",
            "sender": hdrs.get("from", ""),
            "subject": hdrs.get("subject", ""),
            "received_at": hdrs.get("date", ""),
            "body": body,
        })
    return out


def scan_inbox(conn: sqlite3.Connection, cfg: dict | None = None, days: int = 14) -> dict:
    """Jalankan pemindaian inbox sesuai mode di config.yaml (imap / gmail).

    ValueError = gagal, dengan pesan yang bisa ditindaklanjuti pengguna.
    """
    cfg = cfg if cfg is not None else core.load_config()
    mode = str(cfg.get("email_sync_mode") or "imap").lower()
    try:
        if mode == "gmail":
            msgs = fetch_gmail_messages(days=days)
        else:
            msgs = fetch_imap_messages(
                str(cfg.get("email_imap_host") or ""),
                core.int_setting(cfg, "email_imap_port", 993) or 993,
                str(cfg.get("email_imap_user") or ""),
                load_imap_password(),
                days=days,
            )
    except ValueError:
        raise
    except imaplib.IMAP4.error as exc:
        raise ValueError("Server email menolak. Periksa alamat email dan App Password-nya "
                         f"(bukan password utama). {str(exc)[:120]}") from exc
    except OSError as exc:
        raise ValueError(f"Tidak bisa terhubung ke server email. Periksa host, port, dan internet. {str(exc)[:120]}"
                         ) from exc
    except Exception as exc:  # noqa: BLE001  # galat pustaka Google: token kedaluwarsa, izin Gmail belum ada
        raise ValueError("Gmail API gagal. Ulangi izinnya: google_auth.py --url --gmail. "
                         f"{str(exc)[:120]}") from exc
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
    if row["status"] != "pending":
        raise ValueError("Usulan email ini sudah diproses")
    if not accept:
        conn.execute("UPDATE email_suggestions SET status='dismissed' WHERE id=?", (suggestion_id,))
        conn.commit()
        return "Usulan email diabaikan"
    portal, job_id, stage = row["portal"], row["job_id"], row["suggested_stage"]
    # kabar apa pun dari perusahaan membuktikan lamarannya sampai, bukan hanya email konfirmasi
    if core.has_submitted(conn, portal, job_id):
        core.clear_results(conn, portal, job_id, ("submit_unconfirmed",))
    else:
        # tanggal kirim & screenshot aslinya dipertahankan: dipakai kuota 24 jam dan jadwal follow up
        conn.execute("UPDATE applications SET result='submitted' WHERE portal=? AND job_id=?"
                     " AND result='submit_unconfirmed'", (portal, job_id))
    conn.execute("UPDATE jobs SET status='applied' WHERE portal=? AND job_id=?", (portal, job_id))
    if stage == "confirmed":
        msg = "Lamaran dikonfirmasi terkirim dari email"
    elif stage in outcomes.STAGES:
        if outcomes.advance_stage(conn, portal, job_id, stage):
            msg = f"Tahap diperbarui ke {outcomes.STAGES[stage]}"
        else:
            msg = "Tahap tidak diubah: catatanmu sudah sama atau lebih jauh"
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
