#!/usr/bin/env python3
"""Bangun aplikasi ke dist/: AutoApply/ di Windows, AutoApply.app di Mac.

    python -m pip install -r requirements.txt pyinstaller
    python packaging/build.py
"""
from __future__ import annotations

import os
import re
import sys
from importlib import metadata
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import dash_runner  # noqa: E402

os.chdir(ROOT)


def write_licenses(path: Path) -> None:
    """Teks lisensi semua library yang ikut dibagikan bersama aplikasi."""
    parts = []
    for dist in sorted(metadata.distributions(), key=lambda d: d.metadata["Name"].lower()):
        texts = [f.locate().read_text(encoding="utf-8", errors="replace") for f in dist.files or []
                 if re.match(r"(licen[sc]e|copying|notice)", f.name, re.I) and f.locate().is_file()
                 and f.suffix.lower() not in (".py", ".pyc")]
        parts.append(f"{'=' * 70}\n{dist.metadata['Name']} {dist.version}\n{'=' * 70}\n" + "\n\n".join(texts))
    path.write_text("\n\n".join(parts), encoding="utf-8")


write_licenses(ROOT / "build-licenses.txt")
args = ["autoapply_app.py", "--name", "AutoApply", "--noconfirm", "--clean", "--onedir",
        "--icon", "packaging/autoapply.ico",
        "--collect-all", "playwright",
        "--add-data", f"templates{os.pathsep}templates",
        "--add-data", f"dashboard_ui{os.pathsep}dashboard_ui",
        "--add-data", f"build-licenses.txt{os.pathsep}licenses"]
# Mac: .app tanpa jendela; Windows: jendela hitam yang menandakan bot masih hidup
args += ["--windowed", "--osx-bundle-identifier", "id.autoapply.app"] if sys.platform == "darwin" else ["--console"]
for script in sorted(dash_runner.SCRIPTS):          # diimpor lewat nama, tidak terlihat PyInstaller
    args += ["--hidden-import", Path(script).stem]
for module in ("googleapiclient", "google_auth_oauthlib", "google.auth", "tkinter", "pytest"):
    args += ["--exclude-module", module]            # Google Sheets hanya untuk pemakaian lewat CLI
PyInstaller.__main__.run(args)
