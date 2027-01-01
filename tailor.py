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
from collections import Counter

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


class SkillMatcher:
    """Skill di iklan vs CV. Istilahnya dari kamus bot + skill di profil pengguna."""

    def __init__(self, profile_skills):
        self.terms: dict[str, tuple[str, ...]] = {}
        self.profile: set[str] = set()
        seen: dict[str, str] = {}
        for own, source in ((True, profile_skills or []), (False, cv_index.SKILL_VOCAB)):
            for raw in source:
                term = str(raw or "").strip()
                if not core.norm(term) or term.lower() in STOP_TERMS:
                    continue
                key = score._canonical_term(term)
                if key not in seen:        # sinonim (ga4/google analytics) cukup sekali
                    seen[key] = term
                    self.terms[term] = tuple(f" {core.norm(v)} " for v in score.term_variants(term))
                    if own:
                        self.profile.add(term)

    def find(self, text: str) -> set[str]:
        padded = f" {core.norm(text)} "
        return {t for t, variants in self.terms.items() if any(v in padded for v in variants)}

    def compare(self, job_text: str, cv_text: str) -> dict[str, list[str]]:
        """matched: ada di CV. unwritten: ada di profil tapi tidak di CV. missing: tidak di keduanya."""
        wanted, have = self.find(job_text), self.find(cv_text)
        return {"matched": sorted(wanted & have), "unwritten": sorted((wanted - have) & self.profile),
                "missing": sorted(wanted - have - self.profile)}


def cv_gaps(conn, profile: dict, min_score: float, limit: int = 50, top: int = 8) -> list[dict]:
    """Per CV: skill yang paling sering diminta lowongan yang cocok dengan CV itu."""
    matcher = SkillMatcher(profile.get("skills"))
    out = []
    for cv in conn.execute("SELECT cv_key, text FROM cvs ORDER BY cv_key").fetchall():
        jobs = conn.execute(
            "SELECT * FROM jobs WHERE cv_id=? AND status IN ('scored','applied') AND score >= ?"
            " AND COALESCE(description, snippet, '') != '' ORDER BY score DESC LIMIT ?",
            (cv["cv_key"], min_score, limit)).fetchall()
        counts = {k: Counter() for k in ("matched", "unwritten", "missing")}
        for job in jobs:
            for k, terms in matcher.compare(score.job_text(dict(job)), cv["text"] or "").items():
                counts[k].update(terms)
        out.append({"cv": cv["cv_key"], "jobs": len(jobs), **{
            k: [{"term": t, "n": n} for t, n in sorted(c.items(), key=lambda x: (-x[1], x[0]))[:top]]
            for k, c in counts.items()}})
    return out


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
