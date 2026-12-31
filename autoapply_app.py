#!/usr/bin/env python3
"""Pintu masuk aplikasi Windows (dibungkus PyInstaller, lihat packaging/).

    AutoApply.exe                          # buka dashboard
    AutoApply.exe --run score.py --top 5   # dipakai dashboard untuk menjalankan satu langkah
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import dash_runner
import dashboard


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


def main() -> int:
    if len(sys.argv) > 2 and sys.argv[1] == "--run":
        return run_script(sys.argv[2], sys.argv[3:])
    code = dashboard.main()
    if code and sys.stdin and sys.stdin.isatty():
        input("Tekan Enter untuk menutup jendela ini.")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
