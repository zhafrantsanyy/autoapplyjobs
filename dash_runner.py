#!/usr/bin/env python3
"""Menjalankan skrip AutoApply dari dashboard: satu proses pada satu waktu + log langsung."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from collections import deque
from dataclasses import dataclass, replace

import ai
import core

MIN_SCORE = core.MIN_SCORE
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


# Urutan & argumen sama dengan jalan.bat (dijaga oleh tests/test_dashboard.py)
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
         ("batch_apply.py", "--min-score", str(MIN_SCORE), "--min-gap", "90", "--max-gap", "240"),
         chrome=True, preflight=True, stop="gap", portal="jobstreet"),
    Step("linkedin_probe", "Cek lowongan LinkedIn Easy Apply",
         ("apply_linkedin.py", "--probe", "15", "--min-score", str(MIN_SCORE)), chrome=True, portal="linkedin"),
    Step("linkedin_queue", "Siapkan Easy Apply sampai Review",
         ("apply_linkedin.py", "--queue", "3", "--min-score", str(MIN_SCORE)), chrome=True, preflight=True,
         portal="linkedin"),
    Step("linkedin_list", "Daftar yang menunggu persetujuan", ("apply_linkedin.py", "--list")),
    Step("notify", "Notifikasi ringkasan", ("notify.py",)),
)
CV_SCAN = Step("cv_scan", "Baca file CV", ("cv_index.py", "--scan"))
DRY_RUN = Step("dry_run", "Uji coba isi 1 formulir tanpa mengirim",
               ("batch_apply.py", "--min-score", str(MIN_SCORE), "--limit", "1", "--dry-run"), chrome=True)
# langkah yang membaca antrean lowongan sekali di awal lalu mengolahnya
APPLYING = ("batch_apply", "linkedin_queue", "approve")


# skrip yang boleh dijalankan lewat `AutoApply.exe --run` (dipakai autoapply_app.py)
SCRIPTS = frozenset(s.args[0] for s in (*PIPELINE, CV_SCAN, DRY_RUN))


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


def plan(action: str, cfg: dict, job_id: str = "") -> tuple[str, list[Step]]:
    """Terjemahkan aksi tombol → (judul, langkah). KeyError bila aksi tidak dikenal.

    job_id hanya untuk approve (satu ID) dan approve_many (beberapa ID dipisah koma).
    """
    if action == "full":
        return "Cari dan lamar", _with_portals(PIPELINE, cfg)
    if action == "search":
        cut = next(i for i, s in enumerate(PIPELINE) if s.id == "batch_apply")
        return "Cari saja, tanpa melamar", _with_portals(PIPELINE[:cut], cfg)
    if action == "approve":
        return f"Kirim lamaran LinkedIn {job_id}", [
            Step("approve", "Kirim lamaran LinkedIn", ("apply_linkedin.py", f"--approve={job_id}"),
                 chrome=True, preflight=True, stop="never")]
    if action == "approve_many":
        n = job_id.count(",") + 1
        return f"Kirim {n} lamaran LinkedIn", [
            Step("approve", f"Kirim {n} lamaran LinkedIn", ("apply_linkedin.py", f"--approve-many={job_id}"),
                 chrome=True, preflight=True, stop="gap")]
    single = {s.id: s for s in _with_portals((*PIPELINE, CV_SCAN, DRY_RUN), cfg)}
    step = single[action]
    return step.label, [step]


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
    def start(self, title: str, steps: list[Step]) -> bool:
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
            self._thread = threading.Thread(target=self._run, args=(steps,), daemon=True)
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

    def _kill_if_safe(self) -> None:
        proc, step = self._proc, self._step
        if proc is None or step is None or proc.poll() is not None:
            return
        if step.stop == "any" or (step.stop == "gap" and self._last_line.startswith("jeda ")):
            proc.terminate()

    def _run(self, steps: list[Step]) -> None:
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
