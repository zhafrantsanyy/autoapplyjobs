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
import urllib.error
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


def launchers() -> list[str]:
    """Proses dari klik ikon yang belum selesai (server & langkah bot tidak dihitung)."""
    out = subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True, text=True, check=True).stdout
    exe = sys.argv[1] + "/Contents/MacOS/"
    return [c for c in out.splitlines() if c.startswith(exe) and "--serve" not in c and "--run" not in c]


def launch():
    """Buka aplikasi seperti pengguna; di Mac lewat `open`, sama dengan klik ikonnya."""
    if MAC:
        subprocess.run(["open", sys.argv[1]], check=True)
        return None
    return subprocess.Popen([sys.argv[1], "--no-browser"])


def pdf(text: str) -> bytes:
    """PDF satu halaman yang sah, untuk memastikan pembaca PDF ikut terbungkus."""
    lines = "".join(f"({text}) Tj 0 -14 Td " for _ in range(8))
    stream = f"BT /F1 10 Tf 40 800 Td {lines}ET"
    objs = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
            "<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R"
            "/Resources<</Font<</F1 5 0 R>>>>>>",
            f"<</Length {len(stream)}>>stream\n{stream}\nendstream",
            "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, offsets = "%PDF-1.4\n", []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj{obj}endobj\n"
    table = "".join(f"{o:010d} 00000 n \n" for o in offsets)
    return (f"{out}xref\n0 6\n0000000000 65535 f \n{table}"
            f"trailer<</Size 6/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF").encode("latin-1")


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
    call("/api/cv?name=cv-sari.pdf", pdf("Perawat ruang rawat inap. Pemasangan infus untuk 20 pasien per shift."))
    finish("baca CV")
    assert call("/api/overview")["cv_indexed"] == 1

    # key palsu: membuktikan library AI ikut terbungkus (ditolak server, bukan gagal impor)
    try:
        call("/api/settings/ai", {"ai_model": "anthropic/claude-haiku-5-5",
                                     "key_utama": "sk-ant-uji-" + "x" * 30, "ai_daily_limit": "10"})
        raise SystemExit("GAGAL: API key palsu diterima")
    except urllib.error.HTTPError as exc:
        msg = json.loads(exc.read())["error"]
        print("AI:", msg)
        assert "ditolak" in msg or "terhubung" in msg, msg

    print(call("/api/chrome", {})["message"])
    wait(lambda: call("/api/overview")["chrome"], "Chrome bot tidak terbuka")
    # antrean kosong: hanya membuktikan aplikasi bisa mengendalikan Chrome lewat Playwright
    call("/api/run", {"action": "linkedin_probe"})
    assert "memeriksa 0 lowongan" in finish("sambung ke Chrome")
    if MAC:
        # Chrome di Mac tetap hidup setelah jendelanya ditutup; dashboard harus bisa memulihkannya
        cdp = "http://127.0.0.1:9222"
        for t in json.loads(web.open(cdp + "/json/list", timeout=5).read()):
            if t["type"] == "page":
                web.open(f"{cdp}/json/close/{t['id']}", timeout=5).close()
        wait(lambda: not call("/api/overview")["chrome"], "jendela tertutup masih dianggap terhubung")
        web.open(cdp + "/json/version", timeout=5).close()       # prosesnya masih hidup
        time.sleep(5)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            try:
                pw.chromium.connect_over_cdp(cdp, timeout=20000)
                print("tanpa jendela: tersambung")
            except Exception as exc:  # noqa: BLE001
                print("tanpa jendela:", str(exc).splitlines()[0])
        print(call("/api/chrome", {})["message"])
        wait(lambda: call("/api/overview")["chrome"], "jendela Chrome bot tidak terbuka lagi")
        call("/api/run", {"action": "linkedin_probe"})
        assert "memeriksa 0 lowongan" in finish("sambung lagi ke Chrome")
        launch()                                 # klik ikon lagi saat masih berjalan
        time.sleep(4)
        # Mac mengabaikan klik berikutnya selama proses klik ini belum selesai (lambat di Intel)
        wait(lambda: not launchers(), "klik ikon kedua tidak selesai")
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
