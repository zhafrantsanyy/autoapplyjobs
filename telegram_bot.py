#!/usr/bin/env python3
"""Bot Telegram 2-arah (opsional) untuk memantau status, approve/skip antrean LinkedIn,
dan menjawab pertanyaan screening langsung dari HP.

Keamanan:
- Hanya memproses pesan & tombol dari pemilik: chat pribadi dengan `chat_id` yang terdaftar di
  `secrets/notify.json` atau `TELEGRAM_CHAT_ID`. Kalau Chat ID-nya sebuah grup, grup itu hanya
  menerima notifikasi; perintah dari anggotanya diabaikan karena bisa mengirim lamaran.
- Approve LinkedIn tetap menghormati kuota harian 24 jam & status `queued`.
- Menjawab pertanyaan tetap melewati validasi `blocked_topics` di `dash_settings.add_rule`.
"""
from __future__ import annotations

import threading

import requests

import core
import dash_data as data
import dash_runner
import dash_settings as settings
import notify
import tracker


_UNCHANGED = "Pertanyaan ini sudah dijawab atau berubah. Kirim /questions untuk daftar terbaru."
RETRY_WAIT = 5              # detik setelah getUpdates gagal
CONFIG_WAIT = 10            # detik antara pengecekan saat bot dimatikan
# nomor di /jawab merujuk ke daftar terakhir yang DIKIRIM; urutan pertanyaan berubah setiap bot berjalan
_LISTED: list[str] = []


def _waiting() -> list[dict]:
    return [q for q in data.open_questions() if not q["blocked"]]


def _outcome(job_id: str) -> str:
    """Hasil sebenarnya dari database; proses yang selesai belum tentu berarti terkirim."""
    conn = core.connect()
    try:
        result = core.processed_result(conn, "linkedin", job_id)
        row = conn.execute("SELECT title, company FROM jobs WHERE portal='linkedin' AND job_id=?", (job_id,)).fetchone()
    finally:
        conn.close()
    name = f"{row['title']}, {row['company']}" if row else job_id
    if result == "queued":
        return f"{name}: BELUM terkirim. Lihat log di dashboard (Chrome bot tertutup atau perlu login?)."
    return f"{name}: {tracker.TAMPIL.get(result, result or 'tidak diketahui')}"


def _from_owner(chat: dict | None, sender: dict | None, allowed_chat_id: str) -> bool:
    allowed = str(allowed_chat_id)
    return bool(allowed) and str((chat or {}).get("id") or "") == allowed == str((sender or {}).get("id") or "")


def handle_update(update: dict, allowed_chat_id: str, runner=None, send_fn=None, answer_cb=None) -> str:
    """Proses satu objek update Telegram. Return ringkasan teks balasan (mudah dites)."""
    send = send_fn or (lambda text, markup=None: notify.send_telegram(text, reply_markup=markup))
    ack = answer_cb or (lambda _cb_id, _text="": None)

    if "callback_query" in update and isinstance(update["callback_query"], dict):
        cb = update["callback_query"]
        msg = cb.get("message") or {}
        if not _from_owner(msg.get("chat"), cb.get("from"), allowed_chat_id):
            return ""
        cb_id = str(cb.get("id") or "")
        payload = str(cb.get("data") or "")
        action, _, target = payload.partition(":")
        if action == "approve" and target:
            conn = core.connect()
            try:
                if not data.is_queued(conn, target):
                    reply = f"Lowongan {target} sudah tidak di antrean queued."
                elif core.remaining_quota(conn, core.load_config()) <= 0:
                    reply = "Kuota harian 24 jam sudah habis."
                elif runner is None:
                    reply = "Runner dashboard tidak aktif."
                elif data.problems():
                    reply = "Pengaturan belum lengkap, jadi bot belum bisa melamar. Lengkapi di dashboard."
                else:
                    title, steps = dash_runner.plan("approve", core.load_config(), target)
                    ok = runner.start(title, steps, done=lambda _res: send(_outcome(target)))
                    reply = f"Mengirim lamaran LinkedIn {target}..." if ok else "Bot sedang menjalankan proses lain."
            finally:
                conn.close()
            ack(cb_id, reply[:180])
            send(reply)
            return reply
        if action == "archive" and target:
            if runner is not None and runner.current_step() in dash_runner.APPLYING:
                reply = "Bot sedang mengolah antrean lamaran. Coba lagi setelah selesai."
                ack(cb_id, reply)
                send(reply)
                return reply
            conn = core.connect()
            try:
                reply = data.job_action(conn, "linkedin", target, "archive")
            except data.ActionError as exc:
                reply = str(exc)
            finally:
                conn.close()
            ack(cb_id, reply[:180])
            send(f"LinkedIn {target}: {reply}")
            return reply
        ack(cb_id, "Aksi tidak dikenal")
        return ""

    msg = update.get("message")
    if not isinstance(msg, dict):
        return ""
    if not _from_owner(msg.get("chat"), msg.get("from"), allowed_chat_id):
        return ""
    text = str(msg.get("text") or "").strip()
    if not text:
        return ""

    if text.startswith(("/status", "/start", "/help")):
        conn = core.connect()
        try:
            ov = data.overview(conn)
        finally:
            conn.close()
        q = ov["quota"]
        reply = (
            "AutoApply — Status\n"
            f"Kuota 24 jam: {q['used']}/{q['cap']} (sisa {q['remaining']})\n"
            f"Siap dilamar JobStreet: {ov['ready']}\n"
            f"Perlu tindakan: {ov['actions']} | Pertanyaan macet: {ov['questions']}\n"
            "Perintah: /status, /queue, /questions, /jawab <no> <jawaban>"
        )
        send(reply)
        return reply

    if text.startswith("/queue"):
        conn = core.connect()
        try:
            queued = [a for a in data.actions(conn) if a["portal"] == "linkedin" and a["result"] == "queued"]
        finally:
            conn.close()
        if not queued:
            reply = "Antrean LinkedIn kosong."
            send(reply)
            return reply
        sent_lines = []
        for item in queued[:5]:
            line = f"LinkedIn: {item['title']} — {item['company']} (skor {round(item['score'] or 0)})"
            markup = {
                "inline_keyboard": [[
                    {"text": "Kirim lamaran", "callback_data": f"approve:{item['job_id']}"},
                    {"text": "Lewati", "callback_data": f"archive:{item['job_id']}"},
                ]]
            }
            send(line, markup)
            sent_lines.append(line)
        return "\n".join(sent_lines)

    if text.startswith("/questions"):
        qs = _waiting()
        _LISTED[:] = [q["q"] for q in qs[:10]]
        if not qs:
            reply = "Tidak ada pertanyaan screening yang menunggu."
            send(reply)
            return reply
        lines = ["Pertanyaan menunggu jawaban (balas: /jawab <nomor> <jawaban>):"]
        for idx, q in enumerate(qs[:10], 1):
            opts = f" [opsi: {' / '.join(q['options'][:4])}]" if q.get("options") else ""
            lines.append(f"{idx}. {q['q']}{opts}")
        reply = "\n".join(lines)
        send(reply)
        return reply

    if text.startswith("/jawab"):
        parts = text.split(maxsplit=2)
        if len(parts) < 3 or not parts[1].isdigit():
            reply = "Format: /jawab <nomor> <jawaban>"
            send(reply)
            return reply
        idx = int(parts[1]) - 1
        answer = parts[2].strip()
        if not 0 <= idx < len(_LISTED):
            reply = "Nomor pertanyaan tidak ditemukan. Kirim /questions dulu untuk melihat daftarnya."
            send(reply)
            return reply
        question = _LISTED[idx]
        if question not in {q["q"] for q in _waiting()}:
            send(_UNCHANGED)
            return _UNCHANGED
        try:
            settings.add_rule(question, answer)
            reply = f"Aturan disimpan untuk: {question[:80]} → {answer}"
        except settings.SettingsError as exc:
            reply = f"Gagal menyimpan aturan: {exc}"
        send(reply)
        return reply

    return ""


class TelegramBot:
    """Thread polling ringan untuk Telegram 2-arah di dalam server dashboard."""

    def __init__(self, runner) -> None:
        self._runner = runner
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._offset = 0
        self._running = False

    @property
    def active(self) -> bool:
        return self._running

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._running = False

    def _answer_cb(self, token: str, cb_id: str, text: str = "") -> None:
        if not cb_id:
            return
        try:
            requests.post(
                f"https://api.telegram.org/bot{token}/answerCallbackQuery",
                json={"callback_query_id": cb_id, "text": text[:180]},
                timeout=8,
            )
        except requests.RequestException:
            pass

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                cfg = core.load_config()
            except Exception:  # noqa: BLE001
                cfg = {}
            tok, cid = notify.telegram_credentials()
            if cfg.get("telegram_bot_enabled") is not True or not tok or not cid:
                self._running = False
                self._stop.wait(CONFIG_WAIT)
                continue
            self._running = True
            try:
                r = requests.get(
                    f"https://api.telegram.org/bot{tok}/getUpdates",
                    params={"timeout": 20, "offset": self._offset, "allowed_updates": '["message","callback_query"]'},
                    timeout=25,
                )
                if r.status_code != 200:        # token salah, atau bot yang sama dibuka di tempat lain
                    self._running = False
                    self._stop.wait(RETRY_WAIT)
                    continue
                payload = r.json()
                for upd in payload.get("result") or []:
                    self._offset = max(self._offset, int(upd.get("update_id", 0)) + 1)
                    handle_update(
                        upd, cid, runner=self._runner,
                        send_fn=lambda t, m=None: notify.send_telegram(t, tok, cid, reply_markup=m),
                        answer_cb=lambda cbid, t="": self._answer_cb(tok, cbid, t),
                    )
            except Exception:  # noqa: BLE001
                self._stop.wait(RETRY_WAIT)
        self._running = False
