#!/usr/bin/env python3
"""AutoApply scoring — ranking lowongan terhadap profile.yaml.

Heuristik, tanpa LLM (gratis & cepat). Skor 0-100:
  title match        40  (role target muncul di judul)
  skill match        30  (skill di deskripsi, maks 6 skill dihitung)
  lokasi             15
  fresh (<=14 hari)  10
  penalti seniority -25  (lowongan senior/lead padahal level junior)
  dealbreaker        -> status 'skipped' (skor 0)

Pakai:
    python score.py              # skor semua status=new
    python score.py --top 15
    python score.py --rescore    # hitung ulang semua yang sudah scored
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
DB = HERE / "data" / "jobs.db"
PROFILE = HERE / "profile.yaml"


def load_profile() -> dict:
    return yaml.safe_load(PROFILE.read_text()) or {}


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9+ ]", " ", (s or "").lower())


def score_job(job: dict, p: dict) -> tuple[float, str, bool]:
    title = norm(job["title"])
    body = norm((job["snippet"] or "") + " " + job["title"])
    loc = norm(job["location"])
    reasons: list[str] = []
    score = 0.0

    for bad in p.get("dealbreaker") or []:
        if norm(bad) and norm(bad) in body:
            return 0.0, f"dealbreaker: {bad}", True

    roles = [r for r in (p.get("target_roles") or []) if r]
    hit_roles = [r for r in roles if norm(r) in title]
    if hit_roles:
        score += 40
        reasons.append(f"role:{hit_roles[0]}")
    elif any(w in title for w in ("analyst", "data", "business intelligence", "bi ",
                                  "marketing", "content", "brand", "growth", "operations",
                                  "product", "business development", "customer success",
                                  "project", "automation")):
        score += 20
        reasons.append("role:adjacent")

    skills = [s for s in (p.get("skills") or []) if s]
    hits = [s for s in skills if norm(s) in body]
    if hits:
        score += min(30, 6 * len(hits))
        reasons.append("skill:" + "+".join(hits[:4]))

    locs = [l for l in (p.get("lokasi_diterima") or []) if l]
    if not locs:
        score += 15
        reasons.append("lokasi:bebas")
    elif any(norm(l) in loc for l in locs) or "remote" in body:
        score += 15
        reasons.append(f"lokasi:{job['location'][:20]}")
    else:
        reasons.append(f"lokasi:luar({job['location'][:16]})")

    posted = (job.get("posted") or "")[:10]
    if posted:
        try:
            d = datetime.fromisoformat(posted).replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - d <= timedelta(days=14):
                score += 10
                reasons.append("fresh")
        except ValueError:
            pass

    level = (p.get("level") or "").lower()
    if level in ("junior", "mid") and re.search(r"\b(senior|lead|head|principal|manager)\b", title):
        score -= 25
        reasons.append("penalti:seniority")

    # automation industri (PLC/instrumentasi) bukan bidang AI automation — turunkan
    industrial = ("instrument", "plc", "maintenance", "mechanical", "electrical", "hvac", "cnc")
    if any(w in title for w in industrial):
        score -= 30
        reasons.append("penalti:industrial")

    return max(0.0, min(100.0, score)), "; ".join(reasons), False


def load_cvs(conn: sqlite3.Connection) -> list[dict]:
    """Ambil CV terindeks (kalau ada). Dipakai untuk memilih CV terbaik per lowongan."""
    try:
        rows = conn.execute("SELECT cv_key,label,roles,skills FROM cvs").fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for key, label, roles, skills in rows:
        out.append(
            {
                "key": key,
                "label": label,
                "roles": json.loads(roles or "[]"),
                "skills": json.loads(skills or "[]"),
            }
        )
    return out


def pick_cv(job: dict, cvs: list[dict]) -> tuple[str | None, str]:
    """Pilih CV dengan overlap tertinggi terhadap judul + deskripsi lowongan."""
    if not cvs:
        return None, ""
    title = norm(job["title"])
    body = norm((job["snippet"] or "") + " " + job["title"])
    best, best_score, best_hits = None, -1, []
    for cv in cvs:
        s = 0
        hits: list[str] = []
        for r in cv["roles"]:
            if norm(r) in title:
                s += 10
                hits.append(r)
        for sk in cv["skills"]:
            if norm(sk) in body:
                s += 2
                hits.append(sk)
        if s > best_score:
            best, best_score, best_hits = cv, s, hits
    if best_score <= 0:
        return None, ""          # tidak ada CV yang benar-benar cocok
    return (best["key"] if best else None), (", ".join(best_hits[:4]) if best_hits else "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--rescore", action="store_true")
    args = ap.parse_args()

    p = load_profile()
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "jobs" in tables:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
        if "cv_id" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN cv_id TEXT")
            conn.commit()
    cvs = load_cvs(conn)
    if cvs:
        print(f"CV terindeks: {len(cvs)} → {', '.join(c['key'] for c in cvs)}")

    where = "status IN ('new','scored')" if args.rescore else "status='new'"
    rows = conn.execute(f"SELECT * FROM jobs WHERE {where}").fetchall()
    if not rows:
        print("Tidak ada lowongan baru. Jalankan discover.py dulu.")
        return 0

    scored = 0
    for r in rows:
        s, reason, skip = score_job(dict(r), p)
        cv_key, cv_hits = pick_cv(dict(r), cvs)
        if cv_hits:
            reason = f"{reason}; cv:{cv_hits}"
        conn.execute(
            "UPDATE jobs SET score=?, reason=?, status=?, cv_id=? WHERE portal=? AND job_id=?",
            (s, reason, "skipped" if skip else "scored", cv_key, r["portal"], r["job_id"]),
        )
        scored += 1
    conn.commit()

    top = conn.execute(
        "SELECT portal,title,company,location,score,url,reason,status,cv_id FROM jobs "
        "WHERE status='scored' ORDER BY score DESC LIMIT ?",
        (args.top,),
    ).fetchall()

    skipped = conn.execute("SELECT COUNT(*) FROM jobs WHERE status='skipped'").fetchone()[0]
    print(f"diskor: {scored} | skipped(dealbreaker): {skipped}")
    print(f"\n=== TOP {len(top)} ===")
    for i, t in enumerate(top, 1):
        cvtag = f" | CV: {t['cv_id']}" if t["cv_id"] else ""
        print(f"{i:2}. [{t['score']:.0f}] {t['title'][:48]} — {t['company'][:24]} ({t['location'][:18]}){cvtag}")
        print(f"    {t['reason'][:110]}")
        print(f"    {t['url']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
