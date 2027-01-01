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
import outcomes

MIN_DAYS_FLOOR = 5


def _age_days(iso, now: datetime) -> int | None:
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return (now - (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc))).days


def waiting(conn) -> list[dict]:
    """Lamaran terkirim yang belum ada kabar dan belum di-follow up sampai batasnya."""
    return [dict(r) for r in conn.execute(
        "SELECT a.portal, a.job_id, MAX(a.applied_at) AS applied_at, j.title, j.company, j.url,"
        " COALESCE(o.followups, 0) AS followups, o.followed_at"
        " FROM applications a LEFT JOIN jobs j ON j.portal=a.portal AND j.job_id=a.job_id"
        " LEFT JOIN outcomes o ON o.portal=a.portal AND o.job_id=a.job_id"
        f" WHERE a.result='submitted' AND {outcomes.NO_REPLY_SQL} AND COALESCE(o.followups, 0) < ?"
        " GROUP BY a.portal, a.job_id", (outcomes.MAX_FOLLOWUPS,))]


def due_followups(rows, days: int = 7, now: datetime | None = None) -> list[dict]:
    """Filter baris applications (portal, job_id, applied_at, title, company, url)
    yang berstatus submitted dan umurnya >= days. Yang sudah di-follow up (followed_at)
    muncul lagi setelah `days` hari sejak follow up itu."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    out: list[dict] = []
    for r in rows:
        applied = r[2] if not isinstance(r, dict) else r.get("applied_at")
        age_days = _age_days(applied, now)
        if age_days is None:
            continue
        followed = _age_days(r.get("followed_at"), now) if isinstance(r, dict) else None
        if age_days >= days and (followed is None or followed >= days):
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
    due = due_followups(waiting(conn), days=days)[: args.limit]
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
