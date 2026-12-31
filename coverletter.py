#!/usr/bin/env python3
"""Generate cover letter per lowongan dari CV yang dipilih (cv_id).

Tanpa LLM: ambil bullet CV yang paling relevan (overlap keyword + ada angka metrik),
susun jadi surat 3 paragraf. Hasil disimpan ke out/coverletters/ dan tabel applications.

    .venv/bin/python coverletter.py --top 5
    .venv/bin/python coverletter.py --job kalibrr:276205
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
DB = HERE / "data" / "jobs.db"
OUT = HERE / "out" / "coverletters"
PROFILE = HERE / "profile.yaml"

STOP = set(
    "dan atau yang untuk dengan pada dari ke di the and for with our your you we are will "
    "a an of to in on as is be this that role team work".split()
)


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9+ ]", " ", (s or "").lower())


def keywords(text: str, limit: int = 12) -> list[str]:
    low = norm(text)
    counts: dict[str, int] = {}
    for w in low.split():
        if len(w) < 4 or w in STOP:
            continue
        counts[w] = counts.get(w, 0) + 1
    return [w for w, _ in sorted(counts.items(), key=lambda kv: -kv[1])[:limit]]


DATE_RE = re.compile(
    r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{4}", re.I
)


def bullets(cv_text: str) -> list[str]:
    """Pecah CV jadi 'achievement blocks'.

    Menangani dua format: bullet bertanda • dan paragraf yang kepotong PDF
    (baris disambung sampai tanda baca akhir kalimat).
    """
    lines = [l.strip() for l in cv_text.splitlines() if l.strip()]
    blocks: list[str] = []
    cur = ""

    for line in lines:
        if re.match(r"^[•\-\u2022]", line):
            if cur:
                blocks.append(cur)
            cur = re.sub(r"^[•\-\u2022]\s*", "", line)
            continue

        is_date = bool(DATE_RE.match(line))
        is_header = line.isupper() or (line.count("|") == 1 and len(line) < 70) or len(line) < 25
        if is_date or (is_header and not cur):
            if cur:
                blocks.append(cur)
                cur = ""
            continue

        cur = (cur + " " + line).strip() if cur else line
        if cur.endswith((".", "!", "?", ";", ":")) and len(cur) > 55:
            blocks.append(cur)
            cur = ""
    if cur:
        blocks.append(cur)

    out: list[str] = []
    for b in blocks:
        b = re.sub(r"\s+", " ", b).strip()
        b = re.sub(r"([A-Za-z])-\s+([a-z])", r"\1-\2", b)   # "YMYL- compliant" → "YMYL-compliant"
        b = re.sub(r"[\s,;:|\-–]+$", "", b)
        if len(b) < 60:
            continue
        if b.count("|") >= 2:      # daftar skill, bukan pencapaian
            continue
        if " | " in b and len(b) < 95 and not b.endswith("."):   # baris judul posisi
            continue
        if len(b) > 240:
            b = b[:237].rsplit(" ", 1)[0] + "…"
        out.append(b)
    return out


def relevant(cv_text: str, job_text: str, n: int = 3) -> list[str]:
    jk = set(keywords(job_text, 20))
    scored: list[tuple[int, int, str]] = []
    for b in bullets(cv_text):
        bk = set(norm(b).split())
        overlap = len(bk & jk)
        metric = len(re.findall(r"\d+([.,]\d+)?\s*(%|x|IDR|USD|k\b|jt|M\b|\+)", b, re.I))
        scored.append((overlap * 2 + metric, metric, b))
    scored.sort(key=lambda x: -x[0])

    picked: list[str] = []
    for _score, _metric, b in scored:
        if _score <= 0:
            continue
        if any(b[:60] in p for p in picked):
            continue
        picked.append(b)
        if len(picked) >= n:
            break

    # fallback: deskripsi lowongan minim keyword (umum di LinkedIn) → pakai bullet
    # dengan metrik terbanyak, supaya surat tidak kosong
    if len(picked) < 2:
        for _score, metric, b in sorted(scored, key=lambda x: -x[1]):
            if metric <= 0 or any(b[:60] in p for p in picked):
                continue
            picked.append(b)
            if len(picked) >= 2:
                break
    return picked


def compose(profile: dict, job: dict, cv_label: str, picks: list[str]) -> str:
    title = job["title"]
    company = job["company"] or "perusahaan Anda"
    who = profile.get("nama") or "Saya"
    years = profile.get("tahun_pengalaman") or ""
    lines = [
        f"Perihal: Lamaran {title} — {who}",
        "",
        f"Kepada Tim Rekrutmen {company},",
        "",
        f"Saya {who}, dengan pengalaman sekitar {years} tahun di bidang "
        f"{cv_label}. Saya tertarik pada posisi {title} karena pekerjaannya sejalan "
        "dengan yang saya kerjakan sehari-hari: membangun sistem yang terukur, bukan sekadar menjalankan tugas.",
        "",
    ]
    for p in picks:
        text = p.rstrip(".")
        lines.append(f"- {text}" if text.endswith("…") else f"- {text}.")
    lines += [
        "",
        "Saya terbiasa bekerja lintas fungsi dan mengambil keputusan berdasarkan data, "
        "termasuk menyiapkan pekerjaan yang bisa diverifikasi hasilnya. Saya senang bila "
        "bisa membahas bagaimana cara kerja ini bisa membantu tim Anda.",
        "",
        "Terima kasih atas waktu dan pertimbangannya.",
        "",
        profile.get("nama", ""),
        profile.get("email", ""),
        profile.get("telepon", ""),
    ]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--job", help="portal:job_id")
    args = ap.parse_args()

    profile = yaml.safe_load(PROFILE.read_text()) or {}
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row

    if args.job:
        portal, jid = args.job.split(":", 1)
        rows = conn.execute(
            "SELECT * FROM jobs WHERE portal=? AND job_id=?", (portal, jid)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE status='scored' ORDER BY score DESC LIMIT ?",
            (args.top,),
        ).fetchall()

    if not rows:
        print("Tidak ada lowongan berstatus scored.")
        return 1

    OUT.mkdir(parents=True, exist_ok=True)
    made = 0
    for r in rows:
        cv_key = r["cv_id"]
        if not cv_key:
            print(f"  - skip {r['title'][:40]}: belum ada CV terpilih")
            continue
        row = conn.execute("SELECT text,label FROM cvs WHERE cv_key=?", (cv_key,)).fetchone()
        if not row:
            print(f"  - skip {r['title'][:40]}: CV {cv_key} tidak ada di index")
            continue
        job_text = f"{r['title']} {r['snippet'] or ''}"
        picks = relevant(row["text"], job_text, 3)
        body = compose(profile, dict(r), row["label"] or cv_key, picks)

        fn = OUT / f"{r['portal']}-{r['job_id']}.md"
        fn.write_text(
            f"# {r['title']} — {r['company']}\n\n"
            f"- Portal: {r['portal']}\n- URL: {r['url']}\n- Skor: {r['score']}\n"
            f"- CV: {cv_key}\n- Dibuat: {datetime.now(timezone.utc).isoformat(timespec='seconds')}\n\n"
            f"---\n\n{body}\n"
        )
        conn.execute(
            "DELETE FROM applications WHERE portal=? AND job_id=? AND result='draft'",
            (r["portal"], r["job_id"]),
        )
        conn.execute(
            "INSERT INTO applications (portal, job_id, applied_at, cv_path, cover_letter, result) "
            "VALUES (?,?,?,?,?,?)",
            (r["portal"], r["job_id"], datetime.now(timezone.utc).isoformat(timespec="seconds"),
             cv_key, str(fn), "draft"),
        )
        print(f"  + {r['title'][:44]} → {fn.name} ({len(picks)} bullet)")
        made += 1

    conn.commit()
    print(f"\n{made} cover letter dibuat di {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
