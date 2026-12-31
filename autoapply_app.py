#!/usr/bin/env python3
"""Pintu masuk aplikasi Windows & Mac (dibungkus PyInstaller, lihat packaging/).

    AutoApply                          # buka dashboard
    AutoApply --serve                  # server saja (dipakai aplikasi Mac di latar belakang)
    AutoApply --run score.py --top 5   # dipakai dashboard untuk menjalankan satu langkah
"""
from __future__ import annotations

import importlib
import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import core
import dash_runner
import dashboard

START_TIMEOUT = 40      # detik; pembukaan pertama di Mac bisa lambat karena diperiksa sistem


def run_script(script: str, args: list[str]) -> int:
    if script not in dash_runner.SCRIPTS:
        print(f"Skrip tidak dikenal: {script}", file=sys.stderr)
        return 2
    # PyInstaller mengabaikan PYTHONIOENCODING/PYTHONUNBUFFERED, jadi diatur di sini:
    # dashboard membaca log sebagai UTF-8, baris demi baris
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    sys.argv = [script, *args]
    return importlib.import_module(Path(script).stem).main() or 0


def launch_in_background() -> int:
    """Jalankan server terpisah, buka browser, lalu selesai.

    Aplikasi Mac tidak punya jendela. Kalau prosesnya terus hidup, klik ikon berikutnya
    hanya "mengaktifkan" aplikasi yang sudah jalan tanpa membuka apa pun; dengan selesai
    di sini, setiap klik membuka dashboard lagi. Server ditutup lewat tombol di dashboard.
    """
    url = dashboard.running_url()
    if url is None:
        core.ensure_out_dirs()
        with (core.OUT / "dashboard.log").open("w", encoding="utf-8") as log:
            server = subprocess.Popen(
                [sys.executable, "--serve"], cwd=str(core.HERE), start_new_session=True,
                stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                env={**os.environ, dashboard.BACKGROUND_ENV: "1", "PYINSTALLER_RESET_ENVIRONMENT": "1"})
        end = time.time() + START_TIMEOUT
        while url is None and time.time() < end and server.poll() is None:
            time.sleep(0.3)
            url = dashboard.running_url()
    if url is None:
        subprocess.run(["osascript", "-e", 'display alert "AutoApply tidak bisa dibuka" message '
                        '"Coba buka lagi. Kalau tetap gagal, kirim file dashboard.log di folder '
                        'Library/Application Support/AutoApply/out."'], check=False)
        return 1
    webbrowser.open(url)
    return 0


def main() -> int:
    if len(sys.argv) > 2 and sys.argv[1] == "--run":
        return run_script(sys.argv[2], sys.argv[3:])
    if sys.argv[1:] == ["--serve"]:
        sys.argv[1:] = ["--no-browser"]
        return dashboard.main()
    if core.FROZEN and sys.platform == "darwin":
        return launch_in_background()
    code = dashboard.main()
    if code and sys.stdin and sys.stdin.isatty():
        input("Tekan Enter untuk menutup jendela ini.")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
