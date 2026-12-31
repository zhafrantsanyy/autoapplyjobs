#!/usr/bin/env python3
"""Index CV (bisa banyak versi) → SQLite, lalu pilih CV terbaik per lowongan.

Alur:
    cv/*.pdf              (taruh CV di sini)
    .venv/bin/python cv_index.py --scan      # extract teks + deteksi skill
    .venv/bin/python cv_index.py --list      # lihat hasil index

Setiap CV otomatis diberi label & skill dari isi PDF. Kalau deteksinya kurang pas,
timpa manual di cv/cvs.yaml (lihat contoh di bawah).

cv/cvs.yaml:
    "cv-data-analyst.pdf":
      label: "Data Analyst"
      roles: ["data analyst", "business analyst"]
      skills: ["sql", "python", "tableau", "excel"]
      level: junior
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import core

HERE = core.HERE
DB = core.DB
CV_DIR = core.CV_DIR
OVERRIDES = CV_DIR / "cvs.yaml"
SCHEMA = core.SCHEMA
CV_SUFFIXES = (".pdf", ".docx", ".txt", ".md")

SKILL_VOCAB = [
    "sql", "mysql", "postgresql", "bigquery", "python", "pandas", "numpy", "r studio",
    "excel", "google sheets", "tableau", "power bi", "looker studio", "metabase",
    "statistics", "a/b testing", "machine learning", "tensorflow", "scikit-learn",
    "seo", "google analytics", "ga4", "search console", "meta ads", "google ads",
    "content marketing", "copywriting", "social media", "email marketing", "crm",
    "hubspot", "salesforce", "figma", "canva", "photoshop", "illustrator",
    "html", "css", "javascript", "react", "node.js", "php", "laravel", "typescript",
    "api", "rest api", "git", "docker", "aws", "gcp", "linux", "jira", "agile", "scrum",
    "project management", "product management", "business analysis", "data visualization",
    "financial modeling", "accounting", "budgeting", "recruitment", "payroll",
    "customer service", "operations", "supply chain", "negotiation", "presentation",
]

ROLE_VOCAB = [
    "data analyst", "business analyst", "data scientist", "data engineer",
    "marketing", "digital marketing", "seo specialist", "content writer",
    "product manager", "project manager", "frontend developer", "backend developer",
    "full stack developer", "ui ux designer", "graphic designer", "finance",
    "accounting", "human resources", "operations", "customer success", "sales",
]


def extract_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        import pypdfium2  # type: ignore

        doc = pypdfium2.PdfDocument(path)
        try:
            text = "\n".join(page.get_textpage().get_text_range() for page in doc)
        finally:
            doc.close()
        # PDFium menandai kata yang terpotong di ujung baris dengan U+FFFE / U+0002
        return re.sub("[\ufffe\x02]", "-", text.replace("\r\n", "\n"))
    if suffix in {".txt", ".md"}:
        return path.read_text(encoding="utf-8", errors="ignore")
    if suffix == ".docx":
        try:
            from docx import Document  # type: ignore
        except ImportError as exc:
            raise RuntimeError("python-docx belum terpasang (pip install python-docx)") from exc
        doc = Document(str(path))
        parts = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" ".join(cell.text for cell in row.cells))
        return "\n".join(parts)
    return ""


def detect(text: str, vocab: list[str]) -> list[str]:
    low = re.sub(r"\s+", " ", (text or "").lower())
    return [v for v in vocab if re.search(rf"(?<![a-z]){re.escape(v)}(?![a-z])", low)]


def guess_label(roles: list[str], filename: str) -> str:
    if roles:
        return roles[0].title()
    return filename.rsplit(".", 1)[0].replace("-", " ").replace("_", " ").title()


def _as_list(val) -> list[str]:
    if isinstance(val, str):
        return [val] if val.strip() else []
    if isinstance(val, (list, tuple)):
        return [str(v) for v in val if str(v).strip()]
    return []


def cv_files() -> list[Path]:
    """File CV di folder cv/ (README.txt bawaan adalah petunjuk, bukan CV)."""
    if not CV_DIR.exists():
        return []
    return sorted(p for p in CV_DIR.iterdir()
                  if p.suffix.lower() in CV_SUFFIXES and p.name.lower() != "readme.txt")


def with_profile_terms(vocab: list[str], terms) -> list[str]:
    """Istilah dari profil dulu, lalu kosakata bawaan (yang condong ke bidang digital)."""
    own = [re.sub(r"\s+", " ", str(t)).strip().lower() for t in terms or []]
    return list(dict.fromkeys([t for t in own if t] + vocab))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

    CV_DIR.mkdir(exist_ok=True)
    conn = core.connect()

    if args.list:
        rows = conn.execute(
            "SELECT cv_key,label,roles,skills,chars FROM cvs ORDER BY cv_key"
        ).fetchall()
        if not rows:
            print("Belum ada CV terindeks. Taruh PDF di cv/ lalu jalankan --scan")
            return 0
        for r in rows:
            try:
                roles = json.loads(r["roles"] or "[]")
                skills = json.loads(r["skills"] or "[]")
            except ValueError:
                roles, skills = [], []
            print(f"- {r['cv_key']}  [{r['label']}]  {r['chars']} chars")
            print(f"    roles : {', '.join(roles)}")
            print(f"    skills: {', '.join(skills)}")
        return 0

    if not args.scan:
        ap.print_help()
        return 1

    overrides = core.load_yaml(OVERRIDES) if OVERRIDES.exists() else {}

    profile = core.load_profile()
    role_vocab = with_profile_terms(ROLE_VOCAB, profile.get("target_roles"))
    skill_vocab = with_profile_terms(SKILL_VOCAB, profile.get("skills"))
    # dipakai di surat ("di bidang ...") kalau tidak ada posisi yang terdeteksi di CV
    fallback_role = [str(r) for r in (profile.get("target_roles") or [])[:1]]

    files = cv_files()
    # file yang sudah dihapus (atau README yang dulu ikut terindeks) tidak boleh terpilih sebagai CV
    names = {f.name for f in files}
    for (key,) in conn.execute("SELECT cv_key FROM cvs").fetchall():
        if key not in names:
            conn.execute("DELETE FROM cvs WHERE cv_key=?", (key,))
    conn.commit()
    if not files:
        print(f"Tidak ada file CV di {CV_DIR}. Taruh PDF-nya dulu.")
        return 1

    for f in files:
        try:
            text = extract_text(f)
        except Exception as exc:  # noqa: BLE001
            print(f"  ! gagal baca {f.name}: {exc}", file=sys.stderr)
            continue
        text = (text or "").strip()
        if len(text) < 200:
            print(f"  ! {f.name}: teks terlalu pendek ({len(text)} char) — mungkin scan gambar, butuh OCR")
            continue
        ov = overrides.get(f.name) if isinstance(overrides.get(f.name), dict) else {}
        roles = _as_list(ov.get("roles")) or detect(text, role_vocab)
        skills = _as_list(ov.get("skills")) or detect(text, skill_vocab)
        conn.execute(
            "INSERT INTO cvs (cv_key,path,label,roles,skills,level,chars,text,indexed_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(cv_key) DO UPDATE SET path=excluded.path,label=excluded.label,"
            " roles=excluded.roles, skills=excluded.skills, level=excluded.level,"
            " chars=excluded.chars, text=excluded.text, indexed_at=excluded.indexed_at",
            (
                f.name,
                str(f),
                ov.get("label") or guess_label(roles or fallback_role, f.name),
                json.dumps(roles),
                json.dumps(skills),
                ov.get("level"),
                len(text),
                text,
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
        )
        print(f"  + {f.name}: {len(text)} chars, {len(roles)} role, {len(skills)} skill")
    conn.commit()
    print(f"\n{len(files)} file diproses. Lihat dengan --list")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
