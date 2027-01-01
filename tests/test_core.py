"""Tes unit untuk core.py: util teks, DB/migrasi, kuota, preflight, CV tokens."""
from __future__ import annotations

import os
import sqlite3
import stat

import pytest

import core


def test_phrase_in_word_boundaries():
    assert core.phrase_in("intern", "Marketing Intern") is True
    assert core.phrase_in("intern", "International Marketing Manager") is False
    assert core.phrase_in("intern", "Internal Audit") is False
    assert core.phrase_in("entry level", "Entry-Level Analyst") is True
    assert core.phrase_in("5+ years", "5+ years experience") is True
    assert core.phrase_in("5+ years", "15+ years experience") is False
    assert core.phrase_in("seo", "Seoul based") is False
    assert core.phrase_in("seo", "SEO Specialist") is True
    assert core.phrase_in("", "anything") is False


def test_clean_and_norm():
    assert core.clean("  Hello&nbsp;  <b>world</b>  ") == "Hello <b>world</b>"
    assert core.clean(None) == ""
    assert core.norm("AI-Automation, 5+ years!") == "ai automation 5+ years"


def test_stable_id_deterministic():
    a = core.stable_id("https://www.linkedin.com/jobs/view/123")
    b = core.stable_id("https://www.linkedin.com/jobs/view/123")
    assert a == b and len(a) == 16
    assert a != core.stable_id("https://www.linkedin.com/jobs/view/124")


def test_salary_digits():
    assert core.salary_digits("Rp 8 million") == "8000000"
    assert core.salary_digits("IDR 10000000 per month") == "10000000"
    assert core.salary_digits("10000000") == "10000000"
    assert core.salary_digits("Rp 7,5 juta") == "7500000"
    assert core.salary_digits("Rp 10 Jt") == "10000000"
    assert core.salary_digits("Rp 10.000.000") == "10000000"
    assert core.salary_digits("8,000,000") == "8000000"
    assert core.salary_digits("7000") == "7000"
    assert core.salary_digits("negotiable") == ""


def test_connect_creates_schema(tmp_path):
    conn = core.connect(tmp_path / "jobs.db")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    assert {"cv_id", "description", "easy_apply", "detail_tries", "status", "score"} <= cols
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"jobs", "applications", "cvs"} <= tables
    # idempotent: connect dua kali tidak error
    conn.close()
    conn2 = core.connect(tmp_path / "jobs.db")
    conn2.close()


def test_connect_migrates_legacy_db(tmp_path):
    db = tmp_path / "legacy.db"
    raw = sqlite3.connect(db)
    raw.execute(
        "CREATE TABLE jobs (portal TEXT NOT NULL, job_id TEXT NOT NULL, title TEXT, company TEXT,"
        " location TEXT, url TEXT, salary TEXT, posted TEXT, keyword TEXT, snippet TEXT,"
        " first_seen TEXT, last_seen TEXT, status TEXT DEFAULT 'new', score REAL, reason TEXT,"
        " PRIMARY KEY (portal, job_id))"
    )
    raw.execute("INSERT INTO jobs (portal, job_id, title) VALUES ('jobstreet','1','Old Job')")
    raw.commit()
    raw.close()

    conn = core.connect(db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    assert {"cv_id", "description", "easy_apply", "detail_tries"} <= cols
    row = conn.execute("SELECT title FROM jobs WHERE job_id='1'").fetchone()
    assert row["title"] == "Old Job"


def test_record_application_idempotent_and_state_helpers(tmp_path):
    conn = core.connect(tmp_path / "jobs.db")
    core.record_application(conn, "jobstreet", "1", "cv.pdf", "", "needs_review", "")
    core.record_application(conn, "jobstreet", "1", "cv.pdf", "", "needs_review", "")
    conn.commit()
    n = conn.execute("SELECT COUNT(*) FROM applications WHERE job_id='1'").fetchone()[0]
    assert n == 1
    assert core.processed_result(conn, "jobstreet", "1") == "needs_review"
    assert core.already_processed(conn, "jobstreet", "1") is True
    assert core.already_processed(conn, "jobstreet", "1", retry_failed=True) is True
    assert core.already_processed(conn, "jobstreet", "unknown") is False

    core.record_application(conn, "jobstreet", "2", "cv.pdf", "", "failed", "")
    conn.commit()
    assert core.already_processed(conn, "jobstreet", "2") is True
    assert core.already_processed(conn, "jobstreet", "2", retry_failed=True) is False

    # draft bukan lamaran
    core.record_application(conn, "jobstreet", "3", "cv.pdf", "x.md", "draft", "")
    conn.commit()
    assert core.processed_result(conn, "jobstreet", "3") == ""
    assert core.already_processed(conn, "jobstreet", "3") is False


def test_quota_counts_all_portals(tmp_path):
    conn = core.connect(tmp_path / "jobs.db")
    core.record_application(conn, "jobstreet", "1", "cv.pdf", "", "submitted", "")
    core.record_application(conn, "linkedin", "2", "cv.pdf", "", "submitted", "")
    core.record_application(conn, "jobstreet", "3", "cv.pdf", "", "needs_review", "")
    conn.commit()
    assert core.submitted_last_24h(conn) == 2
    assert core.submitted_last_24h(conn, "jobstreet") == 1
    assert core.remaining_quota(conn, {"daily_apply_limit": 3}) == 1
    assert core.remaining_quota(conn, {"daily_apply_limit": 0}) == 0
    assert core.daily_cap({}) == core.DEFAULT_DAILY_LIMIT
    assert core.daily_cap({"daily_apply_limit": 0}) == 0


def test_cv_matches_whole_file_name_only():
    assert core.cv_matches("cv-marketing.pdf", "cv-marketing.pdf")
    assert core.cv_matches("cv-marketing.pdf", "CV_Marketing.pdf\nAdded 3 days ago")
    assert core.cv_matches("cv-marketing.pdf", "Select resume cv-marketing.pdf")
    assert core.cv_matches("cv-marketing.pdf", "cv marketing")
    assert core.cv_matches("resume.pdf", "Select resume resume.pdf")
    # CV lain yang namanya memuat kata yang sama tidak boleh terpilih
    assert not core.cv_matches("cv-marketing.pdf", "cv-digital-marketing.pdf")
    assert not core.cv_matches("marketing.pdf", "cv-marketing.pdf")
    assert not core.cv_matches("cv-seo.pdf", "cv-seo.pdf.docx")
    assert not core.cv_matches("cv-marketing.pdf", "Marketing")
    assert not core.cv_matches("", "cv.pdf")


def test_validate_setup_detects_placeholders_and_clean_passes():
    profile = {"nama": "Budi Santoso", "email": "budi@example.id", "telepon": "+628123456789"}
    screen = {
        "expected_salary_text": "Rp 10 million",
        "years_experience_text": "2 years",
        "qualification_text": "Bachelor Degree (S1)",
        "rules": [{"match": "gaji", "value": "10000000"}],
        "blocked_topics": ["willing to take a pay cut"],
    }
    cfg = {"max_pages": 1, "portals": ["linkedin"], "daily_apply_limit": 20}
    assert core.validate_setup(profile, screen, cfg) == []

    bad_profile = {"nama": "Nama Lengkap Kamu", "email": "emailkamu@gmail.com", "telepon": "+62 8xx xxxx"}
    bad_screen = dict(screen, rules=[{"match": "headline", "value": "GANTI: headline LinkedIn"}])
    problems = core.validate_setup(bad_profile, bad_screen, cfg)
    joined = "\n".join(problems)
    assert "placeholder" in joined
    assert "screening.yaml" in joined

    broken = dict(screen, rules=[{"match": "(", "value": "x"}], blocked_topics=["["])
    joined2 = "\n".join(core.validate_setup(profile, broken, {"portals": ["portal_asing"], "max_pages": -1}))
    assert "regex rules[0] tidak valid" in joined2
    assert "blocked_topics[0]" in joined2
    assert "portal tidak dikenal" in joined2
    assert "tidak boleh negatif" in joined2


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_write_private_permissions(tmp_path):
    p = tmp_path / "sub" / "token.json"
    core.write_private(p, '{"x":1}')
    assert p.read_text() == '{"x":1}'
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(p.parent).st_mode) == 0o700
