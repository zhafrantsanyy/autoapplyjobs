#!/usr/bin/env python3
"""Housekeeping opsional: arsipkan lowongan basi & hapus screenshot lama.

Tidak menghapus lamaran/lowongan — hanya menandai status 'archived' dan
membersihkan file screenshot berumur lama di out/.

Pakai:
    .venv/bin/python housekeeping.py --archive-stale-days 30 --prune-screenshots-days 14
    .venv/bin/python housekeeping.py --dry-run
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import core


def archive_stale(conn, days: int = 30, now: datetime | None = None) -> int:
    """Tandai lowongan status new/scored yang belum terlihat >= days & belum pernah dilamar."""
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=days)).isoformat(timespec="seconds")
    cur = conn.execute(
        "UPDATE jobs SET status='archived'"
        " WHERE status IN ('new','scored') AND last_seen IS NOT NULL AND last_seen < ?"
        " AND NOT EXISTS (SELECT 1 FROM applications a"
        "   WHERE a.portal=jobs.portal AND a.job_id=jobs.job_id AND a.result != 'draft')",
        (cutoff,),
    )
    conn.commit()
    return int(cur.rowcount or 0)


def prune_screenshots(out_dir, days: int = 14, now: datetime | None = None,
                      dry_run: bool = False) -> list[str]:
    """Hapus *.png di out_dir yang lebih tua dari `days` hari; return nama file."""
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=days)).timestamp()
    removed: list[str] = []
    d = Path(out_dir)
    if not d.exists():
        return removed
    for p in sorted(d.glob("*.png")):
        try:
            if p.is_file() and p.stat().st_mtime < cutoff:
                if not dry_run:
                    p.unlink()
                removed.append(p.name)
        except OSError:
            continue
    return removed


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive-stale-days", type=int, default=0,
                    help="arsipkan lowongan belum terlihat >= N hari (0 = mati)")
    ap.add_argument("--prune-screenshots-days", type=int, default=0,
                    help="hapus screenshot out/*.png lebih tua dari N hari (0 = mati)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not args.archive_stale_days and not args.prune_screenshots_days:
        ap.print_help()
        return 0

    conn = core.connect()
    if args.archive_stale_days > 0:
        if args.dry_run:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=args.archive_stale_days)).isoformat(
                timespec="seconds")
            n = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE status IN ('new','scored')"
                " AND last_seen IS NOT NULL AND last_seen < ?"
                " AND NOT EXISTS (SELECT 1 FROM applications a"
                "   WHERE a.portal=jobs.portal AND a.job_id=jobs.job_id AND a.result != 'draft')",
                (cutoff,),
            ).fetchone()[0]
            print(f"[dry-run] akan diarsipkan: {n} lowongan")
        else:
            n = archive_stale(conn, args.archive_stale_days)
            print(f"diarsipkan: {n} lowongan (belum terlihat >= {args.archive_stale_days} hari)")
    conn.close()

    if args.prune_screenshots_days > 0:
        removed = prune_screenshots(core.OUT, args.prune_screenshots_days, dry_run=args.dry_run)
        label = "[dry-run] akan dihapus" if args.dry_run else "dihapus"
        print(f"{label}: {len(removed)} screenshot")
        for name in removed[:10]:
            print("  -", name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
