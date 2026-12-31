#!/usr/bin/env python3
"""Bangun aplikasi ke dist/: AutoApply/ di Windows, AutoApply.app di Mac.

    python -m pip install -r requirements.txt pyinstaller
    python packaging/build.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import dash_runner  # noqa: E402

os.chdir(ROOT)
args = ["autoapply_app.py", "--name", "AutoApply", "--noconfirm", "--clean", "--onedir",
        "--icon", "packaging/autoapply.ico",
        "--collect-all", "playwright",
        "--add-data", f"templates{os.pathsep}templates",
        "--add-data", f"dashboard_ui{os.pathsep}dashboard_ui"]
# Mac: .app tanpa jendela; Windows: jendela hitam yang menandakan bot masih hidup
args += ["--windowed", "--osx-bundle-identifier", "id.autoapply.app"] if sys.platform == "darwin" else ["--console"]
for script in sorted(dash_runner.SCRIPTS):          # diimpor lewat nama, tidak terlihat PyInstaller
    args += ["--hidden-import", Path(script).stem]
for module in ("googleapiclient", "google_auth_oauthlib", "google.auth", "tkinter", "pytest"):
    args += ["--exclude-module", module]            # Google Sheets hanya untuk pemakaian lewat CLI
PyInstaller.__main__.run(args)
