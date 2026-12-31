#!/usr/bin/env python3
"""Index CV (bisa banyak versi) → SQLite, lalu pilih CV terbaik per lowongan.

Alur:
    cv/*.pdf              (taruh 4 CV di sini)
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
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
DB = HERE / "data" / "jobs.db"
CV_DIR = HERE / "cv"
OVERRIDES = CV_DIR / "cvs.yaml"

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

SCHEMA = """
CREATE TABLE IF NOT EXISTS cvs (
    cv_key    TEXT PRIMARY KEY,     -- nama file
    path      TEXT NOT NULL,
    label     TEXT,
    roles     TEXT,                 -- json list
    skills    TEXT,                 -- json list
    level     TEXT,
    chars     INTEGER,
    text      TEXT,
    indexed_at TEXT
);
"""


def extract_text(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        import pymupdf  # type: ignore

        with pymupdf.open(path) as doc:
            return "\n".join(page.get_text() for page in doc)
    if path.suffix.lower() in {".txt", ".md"}:
        return path.read_text(errors="ignore")
    if path.suffix.lower() == ".docx":
        from docx import Document  # type: ignore

        return "\n".join(p.text for p in Document(str(path)).paragraphs)
    return ""


def detect(text: str, vocab: list[str]) -> list[str]:
    low = re.sub(r"\s+", " ", text.lower())
    return [v for v in vocab if re.search(rf"(?<![a-z]){re.escape(v)}(?![a-z])", low)]


def guess_label(roles: list[str], filename: str) -> str:
    if roles:
        return roles[0].title()
    return filename.rsplit(".", 1)[0].replace("-", " ").replace("_", " ").title()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

    CV_DIR.mkdir(exist_ok=True)
    DB.parent.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB)
    conn.executescript(SCHEMA)
    # tambahkan kolom cv_id ke jobs kalau tabelnya sudah ada tapi kolomnya belum
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "jobs" in tables:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
        if "cv_id" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN cv_id TEXT")
            conn.commit()

    if args.list:
        rows = conn.execute(
            "SELECT cv_key,label,roles,skills,chars FROM cvs ORDER BY cv_key"
        ).fetchall()
        if not rows:
            print("Belum ada CV terindeks. Taruh PDF di cv/ lalu jalankan --scan")
            return 0
        for key, label, roles, skills, chars in rows:
            print(f"- {key}  [{label}]  {chars} chars")
            print(f"    roles : {', '.join(json.loads(roles or '[]'))}")
            print(f"    skills: {', '.join(json.loads(skills or '[]'))}")
        return 0

    if not args.scan:
        ap.print_help()
        return 1

    overrides = {}
    if OVERRIDES.exists():
        overrides = yaml.safe_load(OVERRIDES.read_text()) or {}

    files = sorted(p for p in CV_DIR.iterdir() if p.suffix.lower() in {".pdf", ".docx", ".txt", ".md"})
    if not files:
        print(f"Tidak ada file CV di {CV_DIR}. Taruh PDF-nya dulu.")
        return 1

    for f in files:
        try:
            text = extract_text(f)
        except Exception as exc:  # noqa: BLE001
            print(f"  ! gagal baca {f.name}: {exc}", file=sys.stderr)
            continue
        text = text.strip()
        if len(text) < 200:
            print(f"  ! {f.name}: teks terlalu pendek ({len(text)} char) — mungkin scan gambar, butuh OCR")
            continue
        ov = overrides.get(f.name) or {}
        roles = ov.get("roles") or detect(text, ROLE_VOCAB)
        skills = ov.get("skills") or detect(text, SKILL_VOCAB)
        conn.execute(
            "INSERT INTO cvs (cv_key,path,label,roles,skills,level,chars,text,indexed_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(cv_key) DO UPDATE SET path=excluded.path,label=excluded.label,"
            " roles=excluded.roles, skills=excluded.skills, level=excluded.level,"
            " chars=excluded.chars, text=excluded.text, indexed_at=excluded.indexed_at",
            (
                f.name,
                str(f),
                ov.get("label") or guess_label(roles, f.name),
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
