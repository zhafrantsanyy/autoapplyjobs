#!/usr/bin/env python3
"""Uji aplikasi yang sudah terpasang dari luar, seperti pengguna baru (tanpa melamar apa pun).

    python packaging/smoke_test.py "C:\\...\\AutoApply.exe"
    python packaging/smoke_test.py /Applications/AutoApply.app
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

URL = "http://127.0.0.1:8765"
web = urllib.request.build_opener(urllib.request.ProxyHandler({}))
token = ""


def call(path: str, body=None) -> dict:
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    req = urllib.request.Request(URL + path, data, {"X-Dash-Token": token} if data is not None else {})
    with web.open(req, timeout=30) as r:
        return json.loads(r.read())


def wait(cond, what: str, timeout: int = 60):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if (out := cond()):
                return out
        except OSError:
            pass
        time.sleep(0.5)
    raise SystemExit(f"GAGAL: {what}")


def finish(name: str) -> str:
    run = wait(lambda: (r := call("/api/run"))["state"]["running"] is False and r, f"{name} tidak selesai", 90)
    log = "\n".join(run["log"]["lines"])
    print(f"--- {name}: {run['state']['result']}\n{log}")
    if run["state"]["result"] != "ok":
        raise SystemExit(f"GAGAL: {name}")
    return log


MAC = sys.argv[1].endswith(".app")


def launch():
    """Buka aplikasi seperti pengguna; di Mac lewat `open`, sama dengan klik ikonnya."""
    if MAC:
        subprocess.run(["open", sys.argv[1]], check=True)
        return None
    return subprocess.Popen([sys.argv[1], "--no-browser"])


def is_down() -> bool:
    try:
        web.open(URL + "/api/ping", timeout=2).close()
        return False
    except OSError:
        return True


app = launch()
try:
    page = wait(lambda: web.open(URL + "/", timeout=5).read().decode(), "dashboard tidak terbuka")
    token = re.search(r'dash-token" content="([^"]+)', page)[1]
    assert web.open(URL + "/app.js", timeout=5).status == 200
    assert call("/api/overview")["problems"], "pengguna baru seharusnya diminta mengisi profil"

    call("/api/settings/profile", {"nama": "Sari", "email": "sari@mail.id", "telepon": "+62 811",
                                   "target_roles": ["perawat"], "skills": ["infus"],
                                   "tahun_pengalaman": "2", "level": "mid"})
    cv = ("Perawat ruang rawat inap. Pemasangan infus untuk 20 pasien per shift.\n" * 6).encode()
    call("/api/cv?name=cv-sari.txt", cv)
    finish("baca CV")
    assert call("/api/overview")["cv_indexed"] == 1

    print(call("/api/chrome", {})["message"])
    wait(lambda: call("/api/overview")["chrome"], "Chrome bot tidak terbuka")
    # antrean kosong: hanya membuktikan aplikasi bisa mengendalikan Chrome lewat Playwright
    call("/api/run", {"action": "linkedin_probe"})
    assert "memeriksa 0 lowongan" in finish("sambung ke Chrome")
    if MAC:
        launch()                                 # klik ikon lagi saat masih berjalan
        time.sleep(4)
        assert call("/api/overview")["background"], "tombol Tutup harus tampil di Mac"
        assert call("/api/overview")["cv_indexed"] == 1
    call("/api/quit", {})
    wait(is_down, "AutoApply tidak bisa ditutup dari dashboard")
    if MAC:
        launch()                                 # klik ikon setelah ditutup
        wait(lambda: not is_down(), "AutoApply tidak bisa dibuka lagi")
        page = web.open(URL + "/", timeout=5).read().decode()
        token = re.search(r'dash-token" content="([^"]+)', page)[1]
        assert call("/api/overview")["cv_indexed"] == 1, "data hilang setelah dibuka lagi"
        call("/api/quit", {})
    print("OK")
finally:
    if app:
        app.kill()
    home = Path.home() / ("Library/Application Support/AutoApply" if MAC else "AppData/Local/AutoApply")
    print("data pengguna:", [p.name for p in home.glob("*")])
    log = home / "out/dashboard.log"
    print(log.read_text(encoding="utf-8") if log.exists() else "")
