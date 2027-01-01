#!/usr/bin/env python3
"""Jadwal otomatis dashboard: menjalankan bot di jam & hari pilihan pengguna.

Berjalan di dalam proses dashboard, jadi hanya aktif selama AutoApply terbuka dan
komputer menyala. Kalau jamnya terlewat (sleep, AutoApply tertutup, atau ada proses
lain), dijalankan begitu bisa di hari yang sama; paling banyak sekali sehari.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime, time, timedelta

import core
from dash_runner import Runner, plan

DAYS = ("senin", "selasa", "rabu", "kamis", "jumat", "sabtu", "minggu")
ACTIONS = ("full", "search")
DEFAULT_TIME = "09:00"
FIRST_CHECK, CHECK_EVERY = 60, 20       # detik; jeda awal memberi waktu membatalkan jadwal yang terlewat
RESULTS = {"ok": "Selesai", "partial": "Selesai, tapi ada langkah yang gagal. Lihat log di Ringkasan",
           "failed": "Gagal. Lihat log di Ringkasan", "stopped": "Dihentikan"}


def parse_time(value) -> str:
    """'9:00' → '09:00', atau '' kalau bukan jam yang sah."""
    if isinstance(value, int) and not isinstance(value, bool):    # YAML membaca 9:30 sebagai 570
        value = f"{value // 60}:{value % 60:02d}"
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(value or "").strip())
    return f"{int(m[1]):02d}:{m[2]}" if m and int(m[1]) < 24 and int(m[2]) < 60 else ""


def options(cfg: dict) -> dict:
    raw = cfg.get("schedule_days")
    days = [str(d).lower() for d in raw] if isinstance(raw, list) else list(DAYS)
    action = cfg.get("schedule_action")
    return {"enabled": cfg.get("schedule_enabled") is True,
            "time": parse_time(cfg.get("schedule_time")) or DEFAULT_TIME,
            "days": [d for d in DAYS if d in days],
            "action": action if action in ACTIONS else "full"}


def _slot(opt: dict, day) -> datetime:
    return datetime.combine(day, time.fromisoformat(opt["time"]))


def is_due(opt: dict, handled: str | None, now: datetime) -> bool:
    return (opt["enabled"] and DAYS[now.weekday()] in opt["days"]
            and now >= _slot(opt, now.date()) and handled != now.date().isoformat())


def next_label(opt: dict, handled: str | None, now: datetime) -> str:
    """Kapan jadwal berikutnya, untuk ditampilkan. '' = tidak ada."""
    if not opt["enabled"]:
        return ""
    if is_due(opt, handled, now):
        return "sebentar lagi"
    for i in range(8):
        day = now.date() + timedelta(days=i)
        if DAYS[day.weekday()] in opt["days"] and _slot(opt, day) > now and handled != day.isoformat():
            name = {0: "hari ini", 1: "besok"}.get(i, DAYS[day.weekday()].title())
            return f"{name} pukul {opt['time']}"
    return ""


class Scheduler:
    def __init__(self, runner: Runner, prepare) -> None:
        """prepare(steps) menyiapkan Chrome dll. dan mengembalikan alasan gagal, atau ''."""
        self._runner, self._prepare = runner, prepare
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._active = False            # dari mulai menyiapkan sampai prosesnya selesai

    # ---------------------------------------------------------------- catatan di data/
    @staticmethod
    def _path():
        return core.DB.parent / "schedule.json"

    def _load(self) -> dict:
        try:
            st = json.loads(self._path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return st if isinstance(st, dict) else {}

    def _save(self, **changes) -> None:
        with self._lock:
            core.write_private(self._path(), json.dumps({**self._load(), **changes}))

    def arm(self, now: datetime | None = None) -> None:
        """Dipanggil setelah jadwal diubah: jam yang sudah lewat hari ini tidak langsung dijalankan."""
        now = now or datetime.now()
        passed = now >= _slot(options(core.load_config()), now.date())
        self._save(day=now.date().isoformat() if passed else None)

    def status(self, cfg: dict, now: datetime | None = None) -> dict:
        opt, st = options(cfg), self._load()
        note = st.get("note") or ""
        if st.get("at") and not note:
            note = "Sedang berjalan" if self._active else "Terputus sebelum selesai"
        return {**opt, "next": next_label(opt, st.get("day"), now or datetime.now()),
                "last": {"at": st["at"], "note": note, "ok": st.get("ok") is not False} if st.get("at") else None}

    # ---------------------------------------------------------------- jalan
    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True).start()

    def close(self) -> None:
        """Setelah ini tidak ada proses baru yang dimulai."""
        self._stop.set()
        with self._lock:
            pass                        # tunggu kalau tick sedang memulai proses

    def _loop(self) -> None:
        delay = FIRST_CHECK
        while not self._stop.wait(delay):
            delay = CHECK_EVERY
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001  # mis. config.yaml rusak: dicoba lagi nanti
                print(f"Jadwal otomatis: {str(exc)[:200]}")

    def tick(self, now: datetime | None = None) -> bool:
        """Jalankan bot kalau sudah waktunya. Return True bila proses dimulai."""
        now = now or datetime.now()
        cfg = core.load_config()
        opt, st = options(cfg), self._load()
        if not opt["enabled"]:
            return False
        if "day" not in st:             # diaktifkan lewat config.yaml, bukan dashboard
            self.arm(now)
            return False
        if not is_due(opt, st["day"], now) or self._runner.busy:
            return False
        # dicatat sebelum mulai: kegagalan apa pun tidak boleh membuatnya berulang hari ini
        self._active = True
        self._save(day=now.date().isoformat(), at=now.strftime("%Y-%m-%d %H:%M"), note="", ok=True)
        try:
            title, steps = plan(opt["action"], cfg, unattended=True)
            error = self._prepare(steps)
            if error:
                return self._finish(f"Tidak dijalankan. {error}", False)
            with self._lock:
                if self._stop.is_set():
                    return self._finish("Dibatalkan karena AutoApply ditutup", False)
                if self._runner.start(f"Jadwal: {title}", steps, done=self._done):
                    return True
            return self._finish("Tidak dijalankan. Ada proses lain yang sedang berjalan", False)
        except Exception as exc:
            self._finish(f"Gagal dimulai: {str(exc)[:200]}", False)
            raise

    def _finish(self, note: str, ok: bool) -> bool:
        self._active = False
        self._save(note=note, ok=ok)
        return False

    def _done(self, result: str) -> None:
        self._finish(RESULTS.get(result, result), result == "ok")
