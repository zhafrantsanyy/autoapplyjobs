#!/usr/bin/env python3
"""Cek konfigurasi sebelum menjalankan bot: profile.yaml, screening.yaml, config.yaml.

Pakai:
    .venv/bin/python preflight.py
    .venv/bin/python preflight.py --check-db
"""
from __future__ import annotations

import argparse
import os
import sys

import core


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-db", action="store_true", help="juga buka/migrasi database")
    args = ap.parse_args()

    try:
        profile = core.load_profile()
        screen = core.load_screen()
        cfg = core.load_config()
        details = core.validate_setup_details(profile, screen, cfg)
    except Exception as exc:  # noqa: BLE001
        print(f"GAGAL membaca konfigurasi YAML: {exc}", file=sys.stderr)
        return 1

    db_problems: list[str] = []
    if args.check_db:
        try:
            conn = core.connect()
            cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
            for col in core._JOB_COLUMNS:
                if col not in cols:
                    db_problems.append(f"database: kolom jobs.{col} belum ada")
            jobs = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            cvs = conn.execute("SELECT COUNT(*) FROM cvs").fetchone()[0]
            if not db_problems:
                print(f"DB OK: {jobs} lowongan, {cvs} CV terindeks")
        except Exception as exc:  # noqa: BLE001
            db_problems.append(f"database error: {exc}")

    if os.environ.get("AUTOAPPLY_ALLOW_PLACEHOLDERS") == "1":
        details = [(k, m) for k, m in details if k != "placeholder"]

    if details or db_problems:
        print("MASALAH KONFIGURASI:")
        for _kind, msg in details:
            print("  -", msg)
        for msg in db_problems:
            print("  -", msg)
        return 1
    print("preflight OK — konfigurasi siap dipakai melamar")
    return 0


if __name__ == "__main__":
    sys.exit(main())
