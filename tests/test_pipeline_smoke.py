"""Smoke test pipeline tanpa browser/network: score → coverletter → manual_list."""
from __future__ import annotations

import sys

import core
import coverletter
import manual_list
import score

CV_TEXT = """BUDI SANTOSO
SEO Specialist | Python | SQL
EXPERIENCE
2022 - 2024
PT Maju Jaya
- Meningkatkan trafik organik 120% dalam 6 bulan dengan SEO on-page dan keyword research.
- Membangun workflow automation n8n dan API integration untuk laporan mingguan tim.
"""


def test_pipeline_score_coverletter_manual_list(tmp_path, monkeypatch):
    db = tmp_path / "jobs.db"
    monkeypatch.setattr(core, "DB", db)
    monkeypatch.setattr(coverletter, "OUT", tmp_path / "coverletters")
    monkeypatch.setattr(coverletter, "PROFILE", core.TEMPLATE_DIR / "profile.yaml")

    conn = core.connect()
    conn.execute(
        "INSERT INTO cvs (cv_key, path, label, roles, skills, chars, text) VALUES (?,?,?,?,?,?,?)",
        ("cv-test.pdf", "/tmp/cv-test.pdf", "SEO", '["seo specialist"]',
         '["python", "sql", "seo"]', len(CV_TEXT), CV_TEXT),
    )
    conn.execute(
        "INSERT INTO jobs (portal, job_id, title, company, location, url, status, description, posted)"
        " VALUES ('linkedin','777','SEO Specialist','PT Maju','Jakarta','https://x/777','new',"
        " 'Butuh python sql seo dan google analytics','2026-12-30')"
    )
    conn.commit()

    monkeypatch.setattr(sys, "argv", ["score.py", "--top", "5"])
    assert score.main() == 0
    row = conn.execute("SELECT status, score, cv_id FROM jobs WHERE job_id='777'").fetchone()
    assert row["status"] == "scored"
    assert row["cv_id"] == "cv-test.pdf"
    assert row["score"] > 0

    monkeypatch.setattr(sys, "argv", ["coverletter.py", "--top", "5"])
    assert coverletter.main() == 0
    fn = tmp_path / "coverletters" / "linkedin-777.md"
    assert fn.exists()
    text = fn.read_text(encoding="utf-8")
    assert "SEO Specialist" in text
    assert "Meningkatkan trafik organik" in text or "workflow automation" in text
    draft = conn.execute(
        "SELECT result FROM applications WHERE portal='linkedin' AND job_id='777'"
    ).fetchone()
    assert draft["result"] == "draft"

    # idempotent: jalankan coverletter lagi tidak menggandakan draft
    monkeypatch.setattr(sys, "argv", ["coverletter.py", "--job", "linkedin:777"])
    assert coverletter.main() == 0
    n = conn.execute(
        "SELECT COUNT(*) FROM applications WHERE portal='linkedin' AND job_id='777' AND result='draft'"
    ).fetchone()[0]
    assert n == 1

    monkeypatch.setattr(sys, "argv", ["manual_list.py", "--min-score", "1"])
    assert manual_list.main() == 0
