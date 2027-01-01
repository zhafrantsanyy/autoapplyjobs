#!/usr/bin/env python3
"""Dashboard lokal AutoApply: setup, menjalankan bot, dan memantau lamaran dari browser.

    .venv\\Scripts\\python.exe dashboard.py            # buka http://127.0.0.1:8765
    .venv\\Scripts\\python.exe dashboard.py --port 9000 --no-browser

Hanya mendengarkan di 127.0.0.1: isinya data pribadi dan bisa mengirim lamaran,
jadi sengaja tidak ada opsi untuk membukanya ke jaringan.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import ai
import core
import dash_data as data
import dash_settings as settings
import email_sync
import export_tracker
import notify
from dash_runner import APPLYING, Runner, plan
from dash_schedule import Scheduler
from telegram_bot import TelegramBot

UI = core.APP_DIR / "dashboard_ui"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
CDP_URL = "http://127.0.0.1:9222/json/list"
APP_ID = "autoapply-dashboard"
LOGIN_PAGES = ("https://id.jobstreet.com", "https://www.linkedin.com/login")
DEFAULT_PORT = 8765
PORTS = range(DEFAULT_PORT, DEFAULT_PORT + 10)
# diisi "1" kalau berjalan tanpa jendela (aplikasi Mac): dashboard menampilkan tombol Tutup
BACKGROUND_ENV = "AUTOAPPLY_BACKGROUND"
MAX_JSON = 1_000_000
CHROME_WAIT = 60        # detik
MAX_CV = 20_000_000
MAX_BACKUP = 50_000_000
# koneksi ke localhost tidak boleh lewat proxy sistem
_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def chrome_ready() -> bool:
    """Chrome bot hidup dan punya jendela.

    Di Mac, Chrome tetap hidup setelah semua jendelanya ditutup. Port-nya masih menjawab,
    tapi pengguna butuh jendelanya untuk login dan menyelesaikan verifikasi.
    """
    try:
        with _LOCAL.open(CDP_URL, timeout=1) as r:
            return any(t.get("type") == "page" for t in json.loads(r.read()))
    except (OSError, ValueError, AttributeError, TypeError):
        return False


def chrome_path() -> str | None:
    """Lokasi Google Chrome di laptop ini."""
    if sys.platform == "darwin":
        app = Path("Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        return next((str(root / app) for root in (Path("/"), Path.home()) if (root / app).is_file()), None)
    if os.name != "nt":
        return shutil.which("google-chrome") or shutil.which("chromium")
    for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        exe = Path(os.environ.get(var) or "") / "Google" / "Chrome" / "Application" / "chrome.exe"
        if os.environ.get(var) and exe.is_file():
            return str(exe)
    return None


def open_chrome() -> str:
    """Buka Chrome khusus bot (profil & port sama dengan start-chrome.bat) + halaman login."""
    if chrome_ready():
        return "Chrome bot sudah terbuka"
    exe = chrome_path()
    if exe is None:
        raise ApiError(409, "Google Chrome tidak ditemukan. Pasang Chrome dulu, lalu coba lagi.")
    # kalau Chrome-nya masih hidup tanpa jendela, perintah ini membuka jendela baru di sana.
    # lepas dari jendela dashboard: menutup dashboard tidak ikut menutup Chrome
    detach = ({"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
              if os.name == "nt" else {"start_new_session": True})
    subprocess.Popen([exe, "--remote-debugging-port=9222", "--no-first-run", "--no-default-browser-check",
                      f"--user-data-dir={Path.home() / 'chrome-jobapply'}", *LOGIN_PAGES],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **detach)
    return ("Chrome bot dibuka. Login JobStreet dan LinkedIn di jendela itu, "
            "lalu minimize saja (jangan ditutup)")


def prepare_unattended(steps) -> str:
    """Siapkan proses terjadwal. Return alasan kalau tidak bisa dijalankan, atau ''."""
    if any(s.preflight for s in steps) and data.problems():
        return "Pengaturan belum lengkap"
    if not any(s.chrome for s in steps) or chrome_ready():
        return ""
    try:
        open_chrome()
    except (ApiError, OSError) as exc:
        return str(exc)
    for _ in range(CHROME_WAIT):
        time.sleep(1)
        if chrome_ready():
            return ""
    return "Chrome bot tidak bisa dibuka"


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # di Windows, SO_REUSEADDR membolehkan dua server di port yang sama
    allow_reuse_address = os.name != "nt"

    def __init__(self, port: int) -> None:
        super().__init__(("127.0.0.1", port), Handler)
        self.token = secrets.token_urlsafe(24)
        self.runner = Runner()
        self.scheduler = Scheduler(self.runner, prepare_unattended)
        self.tg_bot = TelegramBot(self.runner)
        self.hosts = {f"127.0.0.1:{self.server_port}", f"localhost:{self.server_port}"}


class Handler(BaseHTTPRequestHandler):
    server: Server
    server_version = "AutoApply"
    sys_version = ""

    def log_message(self, *_args) -> None:  # senyap: log penting ada di dashboard
        pass

    # ---------------------------------------------------------------- respons
    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; base-uri 'none'; "
                         "form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status: int = 200) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _handle(self, fn) -> None:
        try:
            # tolak DNS rebinding: situs lain yang domainnya diarahkan ke 127.0.0.1
            if self.headers.get("Host", "").lower() not in self.server.hosts:
                raise ApiError(403, "Host tidak diizinkan")
            fn()
        except ApiError as exc:
            self.close_connection = True
            self._json({"error": str(exc)}, exc.status)
        except (settings.SettingsError, data.ActionError) as exc:
            self._json({"error": str(exc)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001
            print(f"error {self.path}: {exc!r}", file=sys.stderr)
            self._json({"error": f"Kesalahan internal: {str(exc)[:200]}"}, 500)

    def do_GET(self) -> None:
        self._handle(self._get)

    def do_POST(self) -> None:
        self._handle(self._post)

    # ---------------------------------------------------------------- GET
    def _get(self) -> None:
        url = urlsplit(self.path)
        q = {k: v[-1] for k, v in parse_qs(url.query).items()}
        path = url.path
        if path in STATIC:
            name, ctype = STATIC[path]
            body = (UI / name).read_bytes()
            if path == "/":
                body = body.replace(b"__TOKEN__", self.server.token.encode())
            return self._send(200, body, ctype)
        if path == "/api/ping":
            return self._json({"app": APP_ID})
        if path == "/api/run":
            return self._json({"state": self.server.runner.state(),
                               "log": self.server.runner.log(_int(q.get("since")))})
        if path == "/api/settings":
            return self._json(self._settings())
        if path == "/api/questions":
            return self._json({"rows": data.open_questions(), "ai": ai.ready(core.load_config())})
        conn = core.connect()
        try:
            if path == "/api/overview":
                return self._json({**data.overview(conn), "chrome": chrome_ready(),
                                   "background": os.environ.get(BACKGROUND_ENV) == "1",
                                   "schedule": self.server.scheduler.status(data.load_or_empty(core.load_config))})
            if path == "/api/jobs":
                return self._json(data.jobs(conn, q.get("status", ""), q.get("portal", ""),
                                            q.get("q", ""), _int(q.get("page"))))
            if path == "/api/job":
                job = data.job_detail(conn, q.get("portal", ""), q.get("id", ""))
                if job is None:
                    raise ApiError(404, "Lowongan tidak ditemukan")
                return self._json(job)
            if path == "/api/applications":
                kind = q.get("kind", "")
                rows = (data.actions(conn) if kind == "actions" else
                        data.followups(conn) if kind == "followup" else data.applications(conn, kind))
                return self._json({"rows": rows})
            if path == "/api/outcomes":
                return self._json(data.outcomes.stats(conn))
            if path == "/api/kanban":
                return self._json(data.kanban_data(conn))
            if path == "/api/email/suggestions":
                return self._json({"rows": data.email_suggestions(conn)})
            if path == "/api/ics":
                fname, ics = data.interview_ics(conn, q.get("portal", ""), q.get("id", ""))
                body = ics.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/calendar; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/api/cv/gaps":
                return self._json({"rows": data.tailor.cv_gaps(conn, core.load_profile(),
                                                               core.min_score(core.load_config()))})
            if path == "/api/shot":
                row = conn.execute("SELECT evidence FROM applications WHERE id=?",
                                   (_int(q.get("id")),)).fetchone()
                shot = data.evidence_path(row["evidence"]) if row else None
                if shot is None:
                    raise ApiError(404, "Screenshot tidak ada")
                return self._send(200, shot.read_bytes(), "image/png")
        finally:
            conn.close()
        raise ApiError(404, "Tidak ditemukan")

    def _settings(self) -> dict:
        out: dict = {"errors": []}
        for key, fn in (("profile", settings.read_profile), ("screening", settings.read_screening),
                        ("config", settings.read_config)):
            try:
                out[key] = fn()
            except settings.SettingsError as exc:
                out[key] = None
                out["errors"].append(str(exc))
        conn = core.connect()
        try:
            out["cvs"] = data.cv_files(conn)
            out["ai"] = settings.read_ai(conn) if out["config"] else None
            out["tools"] = settings.read_tools() if out["config"] else None
            out["schedule"] = self.server.scheduler.status(core.load_config()) if out["config"] else None
        finally:
            conn.close()
        out["problems"] = data.problems()
        return out

    # ---------------------------------------------------------------- POST
    def _body(self, limit: int) -> bytes:
        size = _int(self.headers.get("Content-Length"), -1)
        if size < 0:
            raise ApiError(411, "Panjang isi tidak diketahui")
        if size > limit:
            raise ApiError(413, f"File terlalu besar (maksimal {limit // 1_000_000} MB)")
        return self.rfile.read(size)

    def _post(self) -> None:
        # header khusus + token acak: halaman web lain tidak bisa memicu aksi di sini
        if not secrets.compare_digest(self.headers.get("X-Dash-Token", "").encode(),
                                      self.server.token.encode()):
            raise ApiError(403, "Sesi dashboard sudah berganti. Muat ulang halaman ini.")
        url = urlsplit(self.path)
        if url.path == "/api/cv":
            q = {k: v[-1] for k, v in parse_qs(url.query).items()}
            name = data.save_cv(q.get("name", ""), self._body(MAX_CV), q.get("overwrite") == "1")
            started = self.server.runner.start(*plan("cv_scan", {}))
            return self._json({"message": f"{name} tersimpan" + (" dan sedang dibaca" if started else
                               ". Klik Baca ulang CV setelah proses yang berjalan selesai")})
        if url.path == "/api/restore":
            res = settings.restore_backup_zip(self._body(MAX_BACKUP))
            return self._json({"message": f"Backup dipulihkan ({res['count']} file)", **res})
        try:
            body = json.loads(self._body(MAX_JSON) or b"{}")
        except ValueError as exc:
            raise ApiError(400, "Data tidak valid") from exc
        if not isinstance(body, dict):
            raise ApiError(400, "Data tidak valid")
        handler = {
            "/api/settings/profile": lambda: self._save_profile(body),
            "/api/settings/screening": lambda: self._save(settings.save_screening, body),
            "/api/settings/config": lambda: self._save(settings.save_config, body),
            "/api/settings/schedule": lambda: self._save(self._schedule, body),
            "/api/settings/ai": lambda: self._save(settings.save_ai, body),
            "/api/settings/tools": lambda: self._save(settings.save_tools, body),
            "/api/ai/forget": self._forget_key,
            "/api/ai/suggest": lambda: self._suggest(body),
            "/api/screening/test": lambda: self._json(settings.test_screening_rule(str(body.get("question") or ""))),
            "/api/rule": lambda: self._rule(body),
            "/api/job": lambda: self._job(body),
            "/api/crm": lambda: self._crm(body),
            "/api/cv/tailor": lambda: self._tailor(body),
            "/api/prep": lambda: self._prep(body),
            "/api/email/scan": self._email_scan,
            "/api/email/suggestion": lambda: self._email_suggestion(body),
            "/api/notify/test": self._notify_test,
            "/api/housekeeping/run": lambda: self._housekeeping(body),
            "/api/backup": self._backup,
            "/api/run": lambda: self._run(body),
            "/api/stop": self._stop,
            "/api/chrome": lambda: self._json({"message": open_chrome()}),
            "/api/export": self._export,
            "/api/quit": self._quit,
        }.get(url.path)
        if handler is None:
            raise ApiError(404, "Tidak ditemukan")
        handler()

    def _save(self, fn, body: dict) -> None:
        self._json({"message": "Tersimpan" if fn(body) else "Tidak ada perubahan",
                    "problems": data.problems()})

    def _schedule(self, body: dict) -> bool:
        changed = settings.save_schedule(body)
        self.server.scheduler.arm()
        return changed

    def _save_profile(self, body: dict) -> None:
        changed = settings.save_profile(body)
        # skill & posisi di profil menentukan apa yang dikenali di CV, jadi CV dibaca ulang
        conn = core.connect()
        try:
            has_cv = bool(data.cv_files(conn))
        finally:
            conn.close()
        if changed and has_cv:
            self.server.runner.start(*plan("cv_scan", {}))
        self._json({"message": "Tersimpan" if changed else "Tidak ada perubahan", "problems": data.problems()})

    def _forget_key(self) -> None:
        settings.forget_ai_keys()
        self._json({"message": "API key dihapus dari laptop ini"})

    def _suggest(self, body: dict) -> None:
        conn = core.connect()
        try:
            self._json(data.suggest_answer(conn, str(body.get("question") or "")))
        except ai.AiError as exc:
            raise ApiError(502, str(exc)) from exc
        finally:
            conn.close()

    def _rule(self, body: dict) -> None:
        if "index" in body:
            settings.update_rule(body.get("index"), str(body.get("match") or ""), body.get("value"))
            return self._json({"message": "Jawaban diperbarui"})
        settings.add_rule(body.get("question"), body.get("value"), body.get("pattern"))
        self._json({"message": "Aturan ditambahkan"})

    def _job(self, body: dict) -> None:
        # kabar dari perusahaan tidak menyentuh antrean, jadi boleh dicatat kapan saja
        note = str(body.get("action") or "") in (*data.OUTCOME_ACTIONS, *data.FOLLOWUP_ACTIONS)
        if not note and self.server.runner.current_step() in APPLYING:
            raise ApiError(409, "Bot sedang mengolah antrean lamaran. Tunggu selesai atau hentikan dulu.")
        conn = core.connect()
        try:
            msg = data.job_action(conn, str(body.get("portal") or ""), str(body.get("job_id") or ""),
                                  str(body.get("action") or ""))
        finally:
            conn.close()
        self._json({"message": msg})

    def _crm(self, body: dict) -> None:
        conn = core.connect()
        try:
            crm = data.save_crm(conn, str(body.get("portal") or ""), str(body.get("job_id") or ""), body)
        finally:
            conn.close()
        self._json({"message": "Catatan CRM tersimpan", "crm": crm})

    def _tailor(self, body: dict) -> None:
        conn = core.connect()
        try:
            res = data.make_tailored_cv(conn, str(body.get("portal") or ""), str(body.get("job_id") or ""))
        finally:
            conn.close()
        self._json({"message": "CV tailored berhasil disusun", **res})

    def _prep(self, body: dict) -> None:
        conn = core.connect()
        try:
            res = data.make_interview_prep(conn, str(body.get("portal") or ""), str(body.get("job_id") or ""),
                                           use_ai=body.get("use_ai") is True)
        finally:
            conn.close()
        self._json({"message": "Lembar persiapan wawancara dibuat", **res})

    def _email_scan(self) -> None:
        conn = core.connect()
        try:
            res = email_sync.scan_inbox(conn)
            rows = data.email_suggestions(conn)
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ApiError(502, f"Gagal memindai email: {str(exc)[:180]}") from exc
        finally:
            conn.close()
        self._json({"message": f"Diperiksa {res['checked']} email, {res['added']} usulan baru", **res, "rows": rows})

    def _email_suggestion(self, body: dict) -> None:
        conn = core.connect()
        try:
            msg = data.handle_email_suggestion(conn, _int(body.get("id")), body.get("accept") is True)
        finally:
            conn.close()
        self._json({"message": msg})

    def _notify_test(self) -> None:
        res = notify.send_all("Tes notifikasi dari Dashboard AutoApply — koneksi berhasil!",
                              subject="AutoApply — Tes Notifikasi")
        ok = [k for k, v in res.items() if v is True]
        fail = [k for k, v in res.items() if v is False]
        if ok:
            msg = "Terkirim ke: " + ", ".join(ok) + (f" (gagal: {', '.join(fail)})" if fail else "")
        elif fail:
            raise ApiError(502, "Gagal mengirim ke: " + ", ".join(fail) + ". Periksa token/webhook/SMTP.")
        else:
            raise ApiError(400, "Belum ada kanal notifikasi yang diaktifkan dan diisi kredensialnya.")
        self._json({"message": msg, "results": res})

    def _housekeeping(self, body: dict) -> None:
        cfg = core.load_config()
        arch = _int(body.get("archive_days"), int(cfg.get("housekeeping_archive_days") or 30))
        prune = _int(body.get("prune_days"), int(cfg.get("housekeeping_prune_days") or 14))
        conn = core.connect()
        try:
            res = data.run_housekeeping(conn, max(0, arch), max(0, prune))
        finally:
            conn.close()
        self._json({"message": f"Selesai: {res['archived']} lowongan diarsipkan, {res['pruned']} screenshot dihapus",
                    **res})

    def _backup(self) -> None:
        raw = settings.create_backup_zip()
        self._send(200, raw, "application/zip")

    def _run(self, body: dict) -> None:
        action, job_id = str(body.get("action") or ""), str(body.get("job_id") or "")
        if action in ("approve", "approve_many"):
            # hanya kirim daftar yang dilihat & dikonfirmasi pengguna
            ids = body.get("job_ids") if action == "approve_many" else [job_id]
            if not isinstance(ids, list) or not ids:
                raise ApiError(400, "Pilih minimal satu lamaran")
            ids = list(dict.fromkeys(str(i) for i in ids))
            conn = core.connect()
            try:
                if not all("," not in i and data.is_queued(conn, i) for i in ids):
                    raise ApiError(409, "Antrean sudah berubah: ada lamaran yang tidak lagi menunggu "
                                        "persetujuan. Muat ulang halaman ini.")
            finally:
                conn.close()
            job_id = ",".join(ids)
        try:
            cfg = core.load_config()
        except Exception as exc:  # noqa: BLE001
            raise ApiError(409, "config.yaml tidak bisa dibaca. Perbaiki dulu.") from exc
        try:
            title, steps = plan(action, cfg, job_id)
        except KeyError as exc:
            raise ApiError(400, "Aksi tidak dikenal") from exc
        if any(s.preflight for s in steps) and data.problems():
            raise ApiError(409, "Pengaturan belum lengkap, jadi bot belum bisa melamar.")
        if any(s.chrome for s in steps) and not chrome_ready():
            raise ApiError(409, "Chrome bot belum terbuka. Klik Buka Chrome bot lalu login.")
        if not self.server.runner.start(title, steps):
            raise ApiError(409, "Masih ada proses yang berjalan")
        self._json({"message": f"{title}: dimulai"})

    def _stop(self) -> None:
        if not self.server.runner.stop():
            raise ApiError(409, "Tidak ada proses yang berjalan")
        self._json({"message": "Menghentikan proses di titik yang aman"})

    def _quit(self) -> None:
        self._json({"message": "AutoApply ditutup"})
        # serve_forever berhenti, lalu main() menunggu lamaran yang sedang diisi tercatat dulu
        threading.Thread(target=self.server.shutdown, daemon=True).start()

    def _export(self) -> None:
        try:
            export_tracker.main()
        except PermissionError as exc:
            raise ApiError(409, "File Excel sedang dibuka. Tutup dulu lalu coba lagi.") from exc
        self._send(200, export_tracker.OUT.read_bytes(),
                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _already_running(url: str) -> bool:
    try:
        with _LOCAL.open(url + "/api/ping", timeout=2) as r:
            return json.loads(r.read()).get("app") == APP_ID
    except (OSError, ValueError, AttributeError):
        return False


def running_url() -> str | None:
    """Alamat dashboard yang sedang berjalan di laptop ini, kalau ada."""
    return next((u for u in (f"http://127.0.0.1:{p}" for p in PORTS) if _already_running(u)), None)


def main() -> int:
    ap = argparse.ArgumentParser(description="Dashboard lokal AutoApply")
    ap.add_argument("--port", type=int, help=f"default {DEFAULT_PORT}, atau port berikutnya yang kosong")
    ap.add_argument("--no-browser", action="store_true", help="jangan buka browser otomatis")
    args = ap.parse_args()

    server, error = None, None
    for port in [args.port] if args.port else PORTS:
        url = f"http://127.0.0.1:{port}"
        try:
            server = Server(port)
            break
        except OSError as exc:
            if _already_running(url):
                print(f"Dashboard sudah berjalan di {url}")
                if not args.no_browser:
                    webbrowser.open(url)
                return 0
            error = exc
    if server is None:
        print(f"Port {port} tidak bisa dipakai ({error}). Coba port lain dengan --port", file=sys.stderr)
        return 1

    core.ensure_out_dirs()
    server.scheduler.start()
    server.tg_bot.start()
    print(f"Dashboard AutoApply: {url}")
    print("Biarkan jendela ini terbuka. Tekan Ctrl+C untuk menutup dashboard.")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    server.tg_bot.close()
    server.scheduler.close()
    if server.runner.stop():
        print("Menunggu proses berhenti di titik yang aman. Jangan tutup jendela ini...")
        while server.runner.busy:
            try:
                server.runner.join(1)
            except KeyboardInterrupt:
                print("Masih menunggu: menutup sekarang bisa membuat lamaran terkirim tapi tidak tercatat.")
    server.runner.join(5)       # hasil proses terjadwal sempat dicatat
    server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
