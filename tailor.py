#!/usr/bin/env python3
"""Keyword-gap report: bandingkan iklan lowongan dengan CV yang dipilih.

Hanya SARAN (tidak pernah mengubah CV, tidak menambah klaim otomatis):
- matched       : istilah penting di lowongan yang ADA bukti/teksnya di CV
- not_evidenced : istilah penting di lowongan yang TIDAK ditemukan di CV
                  (cek sendiri: mungkin Anda punya, mungkin butuh belajar)
- questions     : pertanyaan yang bisa ditanyakan ke diri sendiri sebelum melamar

Pakai:
    .venv/bin/python tailor.py --job linkedin:123456
    .venv/bin/python tailor.py --top 5
    .venv/bin/python tailor.py --job jobstreet:111 --cv cv-seo.pdf --save
"""
from __future__ import annotations

import argparse
import re

import core
import cv_index
import score

STOP_TERMS = {
    "experience", "pengalaman", "skills", "skill", "team", "tim", "work", "kerja",
    "communication", "komunikasi", "ability", "mampu", "good", "baik",
}


def _job_terms(job_text: str, limit: int = 60) -> list[str]:
    """Kumpulkan istilah relevan dari teks lowongan berdasarkan kamus skill/role."""
    vocab: list[str] = []
    for t in (*cv_index.SKILL_VOCAB, *cv_index.ROLE_VOCAB, *score.TERM_ALIASES.keys()):
        key = (t or "").strip().lower()
        if not key or key in STOP_TERMS or key in vocab:
            continue
        vocab.append(key)
    found = [t for t in vocab if score.term_in(t, job_text)]
    found.sort(key=lambda t: (-job_text.lower().count(t), t))
    return found[:limit]


def analyze(job_text: str, cv_text: str, limit: int = 20) -> dict:
    """Bandingkan istilah lowongan dengan teks CV. Return dict murni untuk dites."""
    terms = _job_terms(job_text)[:limit]
    matched: list[str] = []
    not_evidenced: list[str] = []
    for t in terms:
        if score.term_in(t, cv_text):
            matched.append(t)
        else:
            not_evidenced.append(t)
    questions = [
        f"Pernah pakai {t}? Di proyek mana, berapa lama, dan apa hasilnya?"
        for t in not_evidenced[:8]
    ]
    return {
        "job_terms": terms,
        "matched": matched,
        "not_evidenced": not_evidenced,
        "questions": questions,
        "note": "Saran saja — jangan menambah skill/pengalaman yang tidak benar-benar Anda punya.",
    }


def render_report(title: str, company: str, res: dict) -> str:
    lines = [f"# Keyword gap — {title} ({company or '-'})", ""]
    lines.append("## Sudah ada di CV")
    lines += [f"- {t}" for t in res["matched"]] or ["- (tidak ada yang cocok)"]
    lines += ["", "## Belum terlihat di CV (cek sendiri sebelum melamar)"]
    lines += [f"- {t}" for t in res["not_evidenced"]] or ["- (semua istilah utama sudah ada)"]
    if res["questions"]:
        lines += ["", "## Pertanyaan untuk diri sendiri"]
        lines += [f"- {q}" for q in res["questions"]]
    lines += ["", f"_{res['note']}_", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", help="portal:job_id")
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--cv", help="override CV key (default: cv_id lowongan)")
    ap.add_argument("--save", action="store_true", help="simpan ke out/tailor/<portal>-<id>.md")
    args = ap.parse_args()
    if args.top < 1:
        ap.error("--top harus >= 1")

    conn = core.connect()

    if args.job:
        portal, sep, jid = args.job.partition(":")
        if not sep or not jid:
            print("--job harus berbentuk portal:job_id")
            return 2
        rows = conn.execute("SELECT * FROM jobs WHERE portal=? AND job_id=?", (portal, jid)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE status='scored' AND cv_id IS NOT NULL"
            " ORDER BY score DESC LIMIT ?", (args.top,)
        ).fetchall()
    if not rows:
        print("Lowongan tidak ditemukan / belum ada yang scored.")
        return 1

    out_dir = core.OUT / "tailor"
    made = 0
    for r in rows:
        cv_key = args.cv or r["cv_id"]
        if not cv_key:
            print(f"  - skip {(r['title'] or '')[:40]}: belum ada CV terpilih (pakai --cv)")
            continue
        cv = conn.execute("SELECT text FROM cvs WHERE cv_key=?", (cv_key,)).fetchone()
        if not cv:
            print(f"  - skip {(r['title'] or '')[:40]}: CV {cv_key} belum di-index (cv_index.py --scan)")
            continue
        job_text = score.job_text(dict(r))
        res = analyze(job_text, cv["text"] or "")
        report = render_report(r["title"] or "", r["company"] or "", res)
        print(f"\n=== {r['title']} — {r['company']} (CV: {cv_key}) ===")
        print(report)
        if args.save:
            out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            safe_portal = re.sub(r"[^\w.-]+", "_", str(r["portal"]))
            safe_jid = re.sub(r"[^\w.-]+", "_", str(r["job_id"]))
            fn = out_dir / f"{safe_portal}-{safe_jid}.md"
            core.write_private(fn, report)
            print(f"disimpan: {fn}")
        made += 1
    conn.close()
    return 0 if made else 1


if __name__ == "__main__":
    raise SystemExit(main())
