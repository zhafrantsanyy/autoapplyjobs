#!/usr/bin/env python3
"""Generator lembar persiapan wawancara (Interview Prep Brief).

Menyusun ringkasan JD, kekuatan CV yang cocok, gap skill yang perlu diantisipasi,
latihan pertanyaan wawancara (teknis & behavioral), dan pertanyaan balik untuk
rekruter/user. Hasil disimpan ke `out/briefs/<portal>-<job_id>-prep.md`.

Bekerja 100% offline dengan analisis heuristik; bila AI aktif, bisa memperkaya
pertanyaan wawancara secara opsional (tetap anti-halusinasi).

Pakai:
    .venv/bin/python interview_prep.py --job linkedin:123456
    .venv/bin/python interview_prep.py --job jobstreet:999 --ai
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import ai
import core
import score
import tailor

_AI_PREP_INSTR = """Kamu membantu pelamar mempersiapkan wawancara kerja berdasarkan <profil>, <cv>, dan <lowongan>.
- Buat 5 pertanyaan wawancara teknis/spesifik yang paling mungkin ditanyakan sesuai kebutuhan lowongan.
- Buat 3 pertanyaan behavioral/studi kasus yang mengaitkan pengalaman nyata pelamar di <cv>.
- Buat 3 pertanyaan cerdas yang bisa ditanyakan balik oleh pelamar ke pewawancara.
- Jangan mengarang pengalaman pelamar yang tidak ada di <cv>. Bahasa Indonesia yang ringkas dan praktis."""


def brief_path(portal: str, job_id: str) -> Path:
    safe_p = re.sub(r"[^\w.-]+", "_", str(portal))
    safe_j = re.sub(r"[^\w.-]+", "_", str(job_id))
    return core.BRIEF_DIR / f"{safe_p}-{safe_j}-prep.md"


def build_heuristic_prep(job: dict, cv_text: str, profile: dict) -> dict:
    """Susun poin persiapan wawancara secara deterministik tanpa AI."""
    jtext = score.job_text(job)
    matcher = tailor.SkillMatcher((profile or {}).get("skills"))
    comp = matcher.compare(jtext, cv_text or "")
    bullets = tailor.reorder_cv_highlights(jtext, cv_text or "", profile)["highlighted_bullets"]

    title = job.get("title") or "posisi ini"
    company = job.get("company") or "perusahaan"
    matched = comp["matched"]
    gaps = comp["missing"] + comp["unwritten"]

    tech_qs = [
        f"Ceritakan pengalaman paling relevan Anda menggunakan {sk} dan dampak terukurnya."
        for sk in matched[:4]
    ]
    for g in gaps[:3]:
        tech_qs.append(
            f"Lowongan menyebut {g} yang belum menonjol di CV Anda — sejauh mana pemahaman Anda "
            f"dan bagaimana strategi belajar cepat jika dibutuhkan?"
        )
    if not tech_qs:
        tech_qs.append(f"Apa tantangan utama yang biasa dihadapi seorang {title} dan bagaimana Anda menyelesaikannya?")

    behav_qs = [
        f"Mengapa Anda tertarik bergabung sebagai {title} di {company}?",
        "Ceritakan proyek paling menantang di CV Anda (metode STAR: Situation, Task, Action, Result).",
        "Bagaimana cara Anda berkolaborasi lintas tim atau menangani prioritas yang bentrok?",
    ]
    ask_back = [
        f"Apa target paling penting untuk {title} dalam 30–90 hari pertama?",
        "Seperti apa struktur tim, alur kerja harian, dan ukuran keberhasilan di posisi ini?",
        "Bagaimana tahapan proses rekrutmen selanjutnya dan perkiraan waktunya?",
    ]
    return {
        "matched": matched,
        "unwritten": comp["unwritten"],
        "missing": comp["missing"],
        "bullets": bullets[:5],
        "tech_questions": tech_qs[:6],
        "behavioral_questions": behav_qs,
        "questions_to_ask": ask_back,
        "used_ai": False,
    }


def generate_prep(conn, portal: str, job_id: str, use_ai: bool = False) -> dict:
    """Buat dan simpan Interview Prep Brief ke `out/briefs/`."""
    row = conn.execute("SELECT * FROM jobs WHERE portal=? AND job_id=?", (portal, job_id)).fetchone()
    if row is None:
        raise ValueError("Lowongan tidak ditemukan")
    job = dict(row)
    profile = core.load_profile()
    cv_text = ""
    if job.get("cv_id"):
        cv = conn.execute("SELECT text FROM cvs WHERE cv_key=?", (job["cv_id"],)).fetchone()
        if cv:
            cv_text = cv["text"] or ""

    prep = build_heuristic_prep(job, cv_text, profile)
    cfg = core.load_config()
    if use_ai and ai.ready(cfg):
        try:
            opt = ai.options(cfg)
            data = ai._ask(
                conn, "prep", opt, _AI_PREP_INSTR, ai.candidate(profile, cv_text), ai._job(job),
                {
                    "pertanyaan_teknis": {"type": "array", "items": {"type": "string"}},
                    "pertanyaan_behavioral": {"type": "array", "items": {"type": "string"}},
                    "pertanyaan_balik": {"type": "array", "items": {"type": "string"}},
                },
                "low",
            )
            if data.get("pertanyaan_teknis"):
                prep["tech_questions"] = [core.clean(x) for x in data["pertanyaan_teknis"] if core.clean(x)][:6]
            if data.get("pertanyaan_behavioral"):
                prep["behavioral_questions"] = [core.clean(x) for x in data["pertanyaan_behavioral"] if core.clean(x)][:4]
            if data.get("pertanyaan_balik"):
                prep["questions_to_ask"] = [core.clean(x) for x in data["pertanyaan_balik"] if core.clean(x)][:4]
            prep["used_ai"] = True
        except ai.AiError:
            pass

    title = job.get("title") or "(tanpa judul)"
    company = job.get("company") or "-"
    lines = [
        f"# Persiapan Wawancara — {title}",
        f"**Perusahaan:** {company}  |  **Portal:** {portal}  |  **Lokasi:** {job.get('location') or '-'}",
        f"**Gaji:** {job.get('salary') or '-'}  |  **CV dipakai:** {job.get('cv_id') or '-'}",
        "",
        "## 1. Kekuatan CV yang Cocok dengan Lowongan",
        *([f"- {s}" for s in prep["matched"]] or ["- (tidak ada kata kunci spesifik yang terdeteksi)"]),
        "",
    ]
    if prep["bullets"]:
        lines += ["## 2. Poin Pengalaman di CV untuk Ditekankan (STAR)", *[f"- {b}" for b in prep["bullets"]], ""]
    lines += [
        "## 3. Gap Skill yang Perlu Diantisipasi",
        *([f"- {s} _(ada di profil, belum tertulis di CV)_" for s in prep["unwritten"]]
          + [f"- {s}" for s in prep["missing"]]
          or ["- Semua skill utama di iklan sudah tercermin di CV"]),
        "",
        "## 4. Latihan Pertanyaan Teknis & Spesifik",
        *[f"{i}. {q}" for i, q in enumerate(prep["tech_questions"], 1)],
        "",
        "## 5. Pertanyaan Behavioral",
        *[f"{i}. {q}" for i, q in enumerate(prep["behavioral_questions"], 1)],
        "",
        "## 6. Pertanyaan Balik untuk Pewawancara",
        *[f"- {q}" for q in prep["questions_to_ask"]],
        "",
        "## 7. Checklist Sebelum Wawancara",
        f"- [ ] Riset produk, berita terbaru, dan profil LinkedIn {company}",
        "- [ ] Siapkan ekspektasi gaji & alasan pindah kerja secara ringkas",
        "- [ ] Cek link meeting, audio/kamera, dan salinan CV yang dikirim",
        "",
    ]
    markdown = "\n".join(lines)
    path = brief_path(portal, job_id)
    core.write_private(path, markdown)
    return {"path": str(path), "markdown": markdown, **prep}


def main() -> int:
    ap = argparse.ArgumentParser(description="Buat lembar persiapan wawancara (out/briefs/)")
    ap.add_argument("--job", required=True, help="portal:job_id")
    ap.add_argument("--ai", action="store_true", help="perkaya pertanyaan dengan AI jika aktif")
    args = ap.parse_args()
    portal, sep, jid = args.job.partition(":")
    if not sep or not jid:
        print("--job harus berbentuk portal:job_id")
        return 2
    conn = core.connect()
    try:
        res = generate_prep(conn, portal, jid, use_ai=args.ai)
    except ValueError as exc:
        print(exc)
        return 1
    finally:
        conn.close()
    print(res["markdown"])
    print(f"\nDisimpan ke: {res['path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
