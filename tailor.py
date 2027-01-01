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


# ------------------------------------------------------------------ Tailored CV (anti-halusinasi)
_BULLET_RE = re.compile(r"^\s*(?:[-*•▪●–—]|\d+[.)])\s+(.+)$")


def extract_bullets(cv_text: str) -> list[str]:
    """Ekstrak poin/bullet asli dari teks CV tanpa mengubah isinya.

    Teks dari PDF memotong poin panjang jadi beberapa baris. Sambungannya dikenali dari huruf
    kecil/angka di awal baris, atau baris sebelumnya yang jelas belum selesai.
    """
    items: list[str] = []
    open_item = False
    for raw in (cv_text or "").splitlines():
        line = raw.strip()
        m = _BULLET_RE.match(raw)
        if m:
            items.append(m.group(1).strip())
            open_item = True
        elif open_item and line and not items[-1].endswith((".", ";", ":")) and (
                line[0].islower() or items[-1].endswith((",", "-", "&", "/"))
                or re.search(r"\b(dan|atau|dengan|untuk|di|ke|dari|yang|and|or|with|for|to|of|in|the|a)$", items[-1], re.I)):
            items[-1] += line if items[-1].endswith("-") else " " + line
        else:
            open_item = False
    bullets: list[str] = []
    seen: set[str] = set()
    for raw in items:
        item = core.clean(raw)
        key = core.norm(item)
        if len(item) >= 15 and key and key not in seen:
            seen.add(key)
            bullets.append(item)
    return bullets


def reorder_cv_highlights(job_text: str, cv_text: str, profile: dict | None = None) -> dict:
    """Urutkan ulang skill & poin pengalaman yang SUDAH ADA di CV berdasarkan relevansi lowongan.

    Prinsip anti-halusinasi:
    - Tidak pernah menambah skill, angka, atau kalimat yang tidak ada di CV asli.
    - Setiap item diverifikasi muncul di `cv_text`.
    """
    profile = profile or {}
    matcher = SkillMatcher(profile.get("skills"))
    comp = matcher.compare(job_text, cv_text)
    all_have = sorted(matcher.find(cv_text))
    matched_skills = [s for s in comp["matched"] if s in all_have]
    other_skills = [s for s in all_have if s not in set(matched_skills)]
    ordered_skills = matched_skills + other_skills

    job_terms = _job_terms(job_text, limit=40)
    bullets = extract_bullets(cv_text)

    def _relevance(line: str) -> tuple[int, int]:
        hits = sum(1 for t in job_terms if score.term_in(t, line))
        hits += sum(2 for s in matched_skills if score.term_in(s, line))
        return hits, len(line)

    ranked_bullets = sorted(bullets, key=_relevance, reverse=True)
    # verifikasi anti-halusinasi: setiap bullet wajib berasal dari cv_text asli
    cv_norm = f" {core.norm(cv_text)} "
    verified_bullets = [b for b in ranked_bullets if f" {core.norm(b)} " in cv_norm]
    return {
        "matched_skills": matched_skills,
        "other_skills": other_skills,
        "ordered_skills": ordered_skills,
        "highlighted_bullets": verified_bullets[:10],
        "other_bullets": verified_bullets[10:],
        "unwritten": comp["unwritten"],
        "missing": comp["missing"],
        "verified": True,
    }


def export_tailored_cv(conn, portal: str, job_id: str, profile: dict | None = None,
                       cv_override: str | None = None) -> dict:
    """Susun versi CV terurut ulang (Markdown + DOCX) untuk satu lowongan tanpa mengubah CV master.

    Teks lengkap CV ikut di kedua file: poin yang dipilih tidak menyebut perusahaan, jabatan,
    atau tahunnya, jadi tanpa itu riwayat kerjanya hilang.
    """
    row = conn.execute("SELECT * FROM jobs WHERE portal=? AND job_id=?", (portal, job_id)).fetchone()
    if row is None:
        raise ValueError("Lowongan tidak ditemukan")
    cv_key = cv_override or row["cv_id"]
    if not cv_key:
        raise ValueError("Lowongan belum punya CV terpilih")
    cv = conn.execute("SELECT text, label FROM cvs WHERE cv_key=?", (cv_key,)).fetchone()
    if cv is None or not (cv["text"] or "").strip():
        raise ValueError(f"CV {cv_key} belum di-index")

    profile = profile if profile is not None else core.load_profile()
    jtext = score.job_text(dict(row))
    data = reorder_cv_highlights(jtext, cv["text"], profile)

    title = row["title"] or "(tanpa judul)"
    company = row["company"] or "-"
    name = "" if core.is_placeholder(profile.get("nama")) else str(profile.get("nama") or "")
    email = "" if core.is_placeholder(profile.get("email")) else str(profile.get("email") or "")
    phone = "" if core.is_placeholder(profile.get("telepon")) else str(profile.get("telepon") or "")

    md_lines = [f"# {name or 'CV Tailored'} — {title} ({company})", ""]
    contact = " | ".join(x for x in (email, phone) if x)
    if contact:
        md_lines += [contact, ""]
    md_lines += [f"_Sumber CV master: `{cv_key}` (hanya mengurutkan ulang fakta asli CV, tanpa klaim baru)._", ""]
    if data["ordered_skills"]:
        md_lines += ["## Keahlian Utama (Diurutkan sesuai Lowongan)", ", ".join(data["ordered_skills"]), ""]
    if data["highlighted_bullets"]:
        md_lines += ["## Pengalaman & Pencapaian Paling Relevan"]
        md_lines += [f"- {b}" for b in data["highlighted_bullets"]]
        md_lines.append("")
    if data["other_bullets"]:
        md_lines += ["## Pengalaman Lainnya"]
        md_lines += [f"- {b}" for b in data["other_bullets"]]
        md_lines.append("")
    md_lines += ["## Teks Lengkap CV Master", cv["text"].strip(), ""]
    md_text = "\n".join(md_lines)

    core.TAILORED_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    safe_portal = re.sub(r"[^\w.-]+", "_", str(portal))
    safe_jid = re.sub(r"[^\w.-]+", "_", str(job_id))
    md_path = core.TAILORED_DIR / f"{safe_portal}-{safe_jid}.md"
    core.write_private(md_path, md_text)

    docx_path = core.TAILORED_DIR / f"{safe_portal}-{safe_jid}.docx"
    try:
        import docx  # python-docx
        doc = docx.Document()
        doc.add_heading(name or title, level=0)
        if contact:
            doc.add_paragraph(contact)
        doc.add_paragraph(f"Target Posisi: {title}, {company}")
        if data["ordered_skills"]:
            doc.add_heading("Keahlian Utama", level=1)
            doc.add_paragraph(", ".join(data["ordered_skills"]))
        if data["highlighted_bullets"]:
            doc.add_heading("Pencapaian & Pengalaman Relevan", level=1)
            for b in data["highlighted_bullets"]:
                doc.add_paragraph(b, style="List Bullet")
        if data["other_bullets"]:
            doc.add_heading("Pengalaman Lainnya", level=1)
            for b in data["other_bullets"]:
                doc.add_paragraph(b, style="List Bullet")
        doc.add_heading("Riwayat Lengkap", level=1)
        for line in cv["text"].splitlines():
            if line.strip():
                # karakter kontrol dari PDF membuat file DOCX gagal disimpan
                doc.add_paragraph(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", line.strip()))
        doc.save(str(docx_path))
        core.harden_file(docx_path)
    except Exception:  # noqa: BLE001
        docx_path = None

    return {
        "portal": portal,
        "job_id": job_id,
        "cv": cv_key,
        "md_path": str(md_path),
        "docx_path": str(docx_path) if docx_path and docx_path.exists() else "",
        "markdown": md_text,
        **data,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", help="portal:job_id")
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--cv", help="override CV key (default: cv_id lowongan)")
    ap.add_argument("--save", action="store_true", help="simpan ke out/tailor/<portal>-<id>.md")
    ap.add_argument("--tailor", action="store_true", help="buat versi CV terurut ulang (MD + DOCX) di out/tailored/")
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
        if args.tailor:
            res_t = export_tailored_cv(conn, r["portal"], r["job_id"], cv_override=cv_key)
            print(f"CV tailored disimpan: {res_t['md_path']}")
            if res_t["docx_path"]:
                print(f"DOCX disimpan: {res_t['docx_path']}")
            made += 1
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
