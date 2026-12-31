#!/usr/bin/env python3
"""Daftar lamaran yang sudah lewat N hari tanpa kabar + template follow-up singkat.

Hanya pengingat — tidak mengirim email/chat apa pun. Template memakai bahasa
ID atau EN; salin manual ke email/LinkedIn Anda.

Pakai:
    .venv/bin/python followup.py --days 7
    .venv/bin/python followup.py --days 7 --lang en --save
"""
from __future__ import annotations

import argparse
import re
from datetime import datetime, timezone

import core

MIN_DAYS_FLOOR = 5


def due_followups(rows, days: int = 7, now: datetime | None = None) -> list[dict]:
    """Filter baris applications (portal, job_id, applied_at, title, company, url)
    yang berstatus submitted dan umurnya >= days."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    out: list[dict] = []
    for r in rows:
        applied = r[2] if not isinstance(r, dict) else r.get("applied_at")
        try:
            dt = datetime.fromisoformat(str(applied).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
        age_days = (now - dt).days
        if age_days >= days:
            if isinstance(r, dict):
                item = dict(r)
            else:
                item = {"portal": r[0], "job_id": r[1], "applied_at": r[2],
                        "title": r[3], "company": r[4], "url": r[5]}
            item["days_since_applied"] = age_days
            out.append(item)
    out.sort(key=lambda x: -x.get("days_since_applied", 0))
    return out


def template(row: dict, lang: str = "id") -> str:
    is_en = str(lang).lower().startswith("en")
    title = row.get("title") or ("the position I applied for" if is_en else "posisi yang saya lamar")
    company = row.get("company") or ("your company" if is_en else "perusahaan Anda")
    days = row.get("days_since_applied") or 0
    if is_en:
        return (
            f"Subject: Follow-up — {title}\n\n"
            f"Dear {company} Hiring Team,\n\n"
            f"I applied for the {title} role about {days} days ago and wanted to politely check "
            "on the status of my application. I remain very interested and happy to share any "
            "additional information that would be helpful.\n\n"
            "Thank you for your time.\n\n"
            "Kind regards,\n[Your name]\n[Phone / Email]"
        )
    return (
        f"Perihal: Follow-up lamaran — {title}\n\n"
        f"Yth. Tim Rekrutmen {company},\n\n"
        f"Sekitar {days} hari yang lalu saya melamar posisi {title} dan ingin menanyakan "
        "perkembangan proses seleksinya. Saya masih sangat tertarik dan siap memberikan "
        "informasi tambahan bila diperlukan.\n\n"
        "Terima kasih atas waktu dan perhatiannya.\n\n"
        "Hormat saya,\n[Nama Anda]\n[Telepon / Email]"
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7, help="minimal umur lamaran (default 7, min 5)")
    ap.add_argument("--lang", choices=["id", "en"], default="id")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--save", action="store_true", help="simpan template ke out/followups/")
    args = ap.parse_args()

    if args.limit < 1:
        ap.error("--limit harus >= 1")
    days = max(MIN_DAYS_FLOOR, args.days)
    conn = core.connect()
    rows = conn.execute(
        "SELECT a.portal, a.job_id, a.applied_at, j.title, j.company, j.url"
        " FROM applications a LEFT JOIN jobs j ON j.portal=a.portal AND j.job_id=a.job_id"
        " WHERE a.result='submitted' ORDER BY a.applied_at"
    ).fetchall()
    due = due_followups(rows, days=days)[: args.limit]
    conn.close()
    if not due:
        print(f"Belum ada lamaran terkirim yang berumur >= {days} hari.")
        return 0

    print(f"{len(due)} lamaran bisa di-follow-up (>= {days} hari tanpa update):")
    for r in due:
        print(f"  [{r['days_since_applied']}d] {r['portal']} | {(r['title'] or '')[:44]} — "
              f"{(r['company'] or '')[:26]} | {r['applied_at']}")

    out_dir = core.OUT / "followups"
    for r in due:
        body = template(r, args.lang)
        print("\n" + "-" * 60)
        print(body[:600])
        if args.save:
            out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            safe_portal = re.sub(r"[^\w.-]+", "_", str(r["portal"]))
            safe_jid = re.sub(r"[^\w.-]+", "_", str(r["job_id"]))
            fn = out_dir / f"{safe_portal}-{safe_jid}.md"
            core.write_private(fn, body + "\n")
    if args.save:
        print(f"\nTemplate disimpan di {out_dir}")
    print("\nCatatan: follow-up pengingat, bukan jaminan mempercepat respons. "
          "Kirim sekali saja, maksimal 2x dengan jeda >= 1 minggu.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
