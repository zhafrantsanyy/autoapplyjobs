#!/usr/bin/env python3
"""Menjalankan skrip AutoApply dari dashboard: satu proses pada satu waktu + log langsung."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, replace

import ai
import core
import notify

LOG_LINES = 5000
# "progres 12/40, sisa sekitar 35 menit" (dicetak skrip yang lama, mis. enrich.py)
PROGRESS = re.compile(r"progres (\d+/\d+)(?:, (.+))?")


@dataclass(frozen=True)
class Step:
    id: str
    label: str
    args: tuple[str, ...]
    chrome: bool = False      # butuh Chrome bot (port 9222)
    preflight: bool = False   # butuh konfigurasi lengkap
    # kapan proses boleh dihentikan: "any" kapan saja; "gap" hanya saat jeda antar
    # lamaran (menghentikan di tengah submit = lamaran terkirim tapi tidak tercatat);
    # "never" tunggu sampai selesai
    stop: str = "any"
    # portal yang dikerjakan langkah ini. Kalau gagal (login habis, Cloudflare), hanya
    # langkah lain di portal yang sama yang dilewati. Kosong = seluruh proses berhenti
    portal: str = ""


# Urutan & argumen sama dengan jalan.bat (dijaga oleh tests/test_dashboard.py).
# Skor minimal & jumlah antrean LinkedIn dibaca skripnya sendiri dari config.yaml
PIPELINE = (
    Step("jobstreet_search", "Cari lowongan JobStreet", ("jobstreet_cdp.py", "--pages", "2"), chrome=True,
         portal="jobstreet"),
    Step("discover", "Cari lowongan LinkedIn", ("discover.py", "-p", "linkedin"), portal="linkedin"),
    Step("enrich", "Ambil deskripsi LinkedIn", ("enrich.py",), portal="linkedin"),
    Step("score", "Nilai awal & pilih CV", ("score.py", "--rescore", "--top", "10")),
    Step("jobstreet_detail", "Ambil deskripsi JobStreet", ("jobstreet_detail.py", "--limit", "60"), chrome=True,
         portal="jobstreet"),
    Step("rescore", "Nilai ulang dengan deskripsi lengkap", ("score.py", "--rescore", "--top", "10")),
    # hanya dijalankan kalau diaktifkan; gagal = lanjut dengan skor biasa
    Step("ai_review", "Nilai kecocokan dengan AI", ("ai_review.py",), portal="ai"),
    Step("coverletter", "Buat surat lamaran", ("coverletter.py", "--top", "80")),
    Step("batch_apply", "Lamar otomatis di JobStreet",
         ("batch_apply.py", "--min-gap", "90", "--max-gap", "240"),
         chrome=True, preflight=True, stop="gap", portal="jobstreet"),
    Step("linkedin_probe", "Cek lowongan LinkedIn Easy Apply",
         ("apply_linkedin.py", "--probe", "15"), chrome=True, portal="linkedin"),
    Step("linkedin_queue", "Siapkan Easy Apply sampai Review",
         ("apply_linkedin.py", "--queue"), chrome=True, preflight=True,
         portal="linkedin"),
    Step("linkedin_list", "Daftar yang menunggu persetujuan", ("apply_linkedin.py", "--list")),
    Step("notify", "Notifikasi ringkasan", ("notify.py",)),
)
CV_SCAN = Step("cv_scan", "Baca file CV", ("cv_index.py", "--scan"))
DRY_RUN = Step("dry_run", "Uji coba isi 1 formulir tanpa mengirim",
               ("batch_apply.py", "--limit", "1", "--dry-run"), chrome=True)
EMAIL_SYNC = Step("email_sync", "Pindai email (read-only)", ("email_sync.py", "--scan"), portal="email")
# langkah yang membaca antrean lowongan sekali di awal lalu mengolahnya
APPLYING = ("batch_apply", "linkedin_queue", "approve", "portal_prepare", "portal_queue")
# proses terjadwal: menit paling lama menunggu kuota kemarin terbuka (lihat batch_apply.py)
WAIT_QUOTA = ("--wait-quota", "90")


# skrip yang boleh dijalankan lewat `AutoApply.exe --run` (dipakai autoapply_app.py)
SCRIPTS = frozenset(
    [s.args[0] for s in (*PIPELINE, CV_SCAN, DRY_RUN)]
    + ["apply_portal.py", "ats_autofill.py", "email_sync.py", "housekeeping.py", "interview_prep.py", "tailor.py"]
)


def command(script: str) -> list[str]:
    """Awal perintah untuk satu skrip. Aplikasi terpasang tidak punya python.exe,
    jadi skrip dijalankan oleh aplikasinya sendiri."""
    return [sys.executable, "--run", script] if core.FROZEN else [sys.executable, script]


def _with_portals(steps: tuple[Step, ...], cfg: dict) -> list[Step]:
    """Langkah pencarian mengikuti portal yang aktif di config.yaml."""
    portals = [p for p in cfg.get("portals") or ["linkedin"] if p != "jobstreet"]
    out = []
    for s in steps:
        if s.id == "ai_review" and not ai.options(cfg)["review"]:
            continue
        if s.id != "discover":
            out.append(s)
        elif portals:
            args = ("discover.py", *(a for p in portals for a in ("-p", str(p))))
            label = s.label if portals == ["linkedin"] else "Cari lowongan " + ", ".join(p.title() for p in portals)
            out.append(replace(s, label=label, args=args))
    return out


def _housekeeping(archive_days: int, prune_days: int) -> Step:
    return Step("housekeeping", "Bersihkan lowongan basi & screenshot lama",
                ("housekeeping.py", "--archive-stale-days", str(archive_days),
                 "--prune-screenshots-days", str(prune_days)), portal="housekeeping")


def _extras(cfg: dict) -> list[Step]:
    """Langkah penutup yang diaktifkan di Pengaturan. Gagal di sini tidak menggagalkan lamaran."""
    out = []
    if (cfg or {}).get("email_sync_enabled") is True:
        out.append(EMAIL_SYNC)
    archive, prune = (core.int_setting(cfg, f"housekeeping_{k}_days") for k in ("archive", "prune"))
    if archive or prune:
        out.append(_housekeeping(archive, prune))
    return out


def plan(action: str, cfg: dict, job_id: str = "", unattended: bool = False) -> tuple[str, list[Step]]:
    """Terjemahkan aksi tombol → (judul, langkah). KeyError bila aksi tidak dikenal.

    job_id hanya untuk approve (satu ID), approve_many (beberapa ID dipisah koma),
    ats_autofill (portal:job_id), portal_prepare (portal:job_id), atau portal_queue (nama portal).
    unattended = dijalankan jadwal, tanpa pengguna di depan komputer.
    """
    if action == "full":
        steps = _with_portals(PIPELINE, cfg)
        if unattended:
            steps = [replace(s, args=s.args + WAIT_QUOTA) if s.id == "batch_apply" else s for s in steps]
        return "Cari dan lamar", steps + _extras(cfg)
    if action == "search":
        cut = next(i for i, s in enumerate(PIPELINE) if s.id == "batch_apply")
        return "Cari saja, tanpa melamar", _with_portals(PIPELINE[:cut], cfg) + _extras(cfg)
    if action == "approve":
        return f"Kirim lamaran LinkedIn {job_id}", [
            Step("approve", "Kirim lamaran LinkedIn", ("apply_linkedin.py", f"--approve={job_id}"),
                 chrome=True, preflight=True, stop="never")]
    if action == "approve_many":
        n = job_id.count(",") + 1
        return f"Kirim {n} lamaran LinkedIn", [
            Step("approve", f"Kirim {n} lamaran LinkedIn", ("apply_linkedin.py", f"--approve-many={job_id}"),
                 chrome=True, preflight=True, stop="gap")]
    if action == "ats_autofill":
        return f"Auto-fill formulir ATS ({job_id})", [
            Step("ats_autofill", "Isi formulir ATS di Chrome", ("ats_autofill.py", "--job", job_id),
                 chrome=True, stop="any")]
    # stop="never": portal bisa langsung mengirim begitu tombol Lamar diklik, jadi hasilnya harus sempat dicatat
    if action == "portal_prepare":
        return f"Siapkan lamaran {job_id}", [
            Step("portal_prepare", f"Siapkan lamaran {job_id}", ("apply_portal.py", "--prepare", job_id),
                 chrome=True, preflight=True, stop="never")]
    if action == "portal_queue":
        if job_id not in ("glints", "dealls", "kalibrr"):
            raise KeyError(action)
        return f"Siapkan antrean {job_id.title()}", [
            Step("portal_queue", f"Siapkan antrean {job_id.title()}", ("apply_portal.py", "--queue", job_id),
                 chrome=True, preflight=True, stop="never")]
    if action == "email_sync":
        return "Pindai kabar lamaran dari email", [EMAIL_SYNC]
    if action == "housekeeping":
        # diklik sendiri: kalau belum diatur, pakai angka yang disarankan di Pengaturan
        return "Bersihkan lowongan basi & screenshot lama", [
            _housekeeping(core.int_setting(cfg, "housekeeping_archive_days") or 30,
                          core.int_setting(cfg, "housekeeping_prune_days") or 14)]
    single = {s.id: s for s in _with_portals((*PIPELINE, CV_SCAN, DRY_RUN), cfg)}
    step = single[action]
    return step.label, [step]


@contextmanager
def keep_awake():
    """Cegah komputer sleep sendiri selama bot bekerja. Menutup layar laptop tetap membuatnya sleep."""
    helper = None
    try:
        if os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)     # CONTINUOUS | SYSTEM_REQUIRED
        elif sys.platform == "darwin":
            helper = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
    except (OSError, AttributeError):
        pass
    try:
        yield
    finally:
        if os.name == "nt":
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        if helper is not None:
            helper.terminate()
            helper.wait()


class Runner:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._log: deque[tuple[int, str]] = deque(maxlen=LOG_LINES)
        self._seq = 0
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._stop = False
        self._last_line = ""
        self._step: Step | None = None
        self._state: dict = {"running": False, "title": "", "steps": [], "result": None,
                             "started": None, "finished": None, "stopping": False}

    # ---------------------------------------------------------------- status
    def state(self) -> dict:
        with self._lock:
            return {**self._state, "steps": [dict(s) for s in self._state["steps"]]}

    def log(self, since: int = 0) -> dict:
        with self._lock:
            return {"last": self._seq, "lines": [t for n, t in self._log if n > since]}

    @property
    def busy(self) -> bool:
        with self._lock:
            return bool(self._state["running"])

    def current_step(self) -> str:
        with self._lock:
            return self._step.id if self._step else ""

    # ---------------------------------------------------------------- kontrol
    def start(self, title: str, steps: list[Step], done=None) -> bool:
        """done(hasil) dipanggil setelah semua langkah selesai."""
        with self._lock:
            if self._state["running"]:
                return False
            self._stop = False
            self._log.clear()
            self._state = {
                "running": True, "title": title, "result": None, "stopping": False,
                "started": core.now_iso(), "finished": None,
                "steps": [{"id": s.id, "label": s.label, "status": "pending"} for s in steps],
            }
            self._thread = threading.Thread(target=self._work, args=(steps, done), daemon=True)
            self._thread.start()
            return True

    def stop(self) -> bool:
        with self._lock:
            if not self._state["running"]:
                return False
            self._stop = True
            self._state["stopping"] = True
            self._kill_if_safe()
            return True

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    # ---------------------------------------------------------------- internal
    def _maybe_alert(self, line: str) -> None:
        s = line.strip()
        if not s:
            return
        low = s.lower()
        event = ""
        if "cloudflare" in low or "captcha" in low:
            event = "captcha"
        elif "sesi jobstreet habis" in low or "sesi linkedin tidak login" in low or "login_required" in low:
            event = "login_required"
        elif s.startswith("? "):
            event = "question"
        if event:
            threading.Thread(target=notify.send_alert, args=(event, s[:220]), daemon=True).start()

    def _emit(self, line: str) -> None:
        with self._lock:
            self._seq += 1
            self._log.append((self._seq, line))
            if line.strip():
                self._last_line = line.strip()
            if m := PROGRESS.fullmatch(line.strip()):
                for s in self._state["steps"]:
                    if s["status"] == "running":
                        s.update(progress=m[1], eta=m[2] or "")
            if self._stop:
                self._kill_if_safe()
        self._maybe_alert(line)

    def _kill_if_safe(self) -> None:
        proc, step = self._proc, self._step
        if proc is None or step is None or proc.poll() is not None:
            return
        if step.stop == "any" or (step.stop == "gap" and self._last_line.startswith("jeda ")):
            proc.terminate()

    def _work(self, steps: list[Step], done) -> None:
        with keep_awake():
            result = self._run(steps)
        if done is not None:
            done(result)

    def _run(self, steps: list[Step]) -> str:
        result = "ok"
        failed_portals: set[str] = set()
        try:
            for i, step in enumerate(steps):
                with self._lock:
                    if self._stop:
                        result = "stopped"
                        break
                    if step.portal in failed_portals:
                        self._state["steps"][i]["status"] = "skipped"
                        self._emit(f"=== {step.label}: dilewati karena langkah sebelumnya di "
                                   f"{step.portal.title()} gagal ===")
                        continue
                    self._state["steps"][i]["status"] = "running"
                code = self._run_step(step)
                with self._lock:
                    if code == 0:
                        self._state["steps"][i]["status"] = "ok"
                    elif step.portal and not self._stop:
                        self._state["steps"][i]["status"] = "failed"
                        failed_portals.add(step.portal)
                    else:
                        result = "stopped" if self._stop else "failed"
                        self._state["steps"][i]["status"] = result
                        break
            if result == "ok" and failed_portals:
                done = any(s["status"] == "ok" for s in self._state["steps"])
                result = "partial" if done else "failed"
        except Exception as exc:  # noqa: BLE001
            self._emit(f"Gagal menjalankan: {exc}")
            result = "failed"
        finally:
            with self._lock:
                self._proc = self._step = None
                for s in self._state["steps"]:
                    if s["status"] == "running":
                        s["status"] = "failed"
                    elif s["status"] == "pending":
                        s["status"] = "skipped"
                self._state.update(running=False, stopping=False, result=result, finished=core.now_iso())
        return result

    def _run_step(self, step: Step) -> int:
        self._emit(f"=== {step.label} ===")
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        # grup proses sendiri: Ctrl+C di jendela dashboard tidak memutus lamaran di tengah jalan
        group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
                 else {"start_new_session": True})
        proc = subprocess.Popen(
            [*command(step.args[0]), *step.args[1:]], cwd=str(core.HERE), env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", **group)
        with self._lock:
            self._proc, self._step, self._last_line = proc, step, ""
            if self._stop:
                self._kill_if_safe()
        assert proc.stdout is not None
        with proc.stdout:
            for line in proc.stdout:
                self._emit(line.rstrip("\r\n"))
        return proc.wait()
