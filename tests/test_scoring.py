"""Tes unit untuk score.py (heuristik tanpa network/browser)."""
from __future__ import annotations

from datetime import datetime, timezone

import score

NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)
PROFILE = {
    "target_roles": ["ai automation", "seo specialist"],
    "skills": ["python", "sql", "seo", "api"],
    "lokasi_diterima": ["jakarta", "remote"],
    "dealbreaker": ["intern", "magang", "5+ years", "entry level"],
    "level": "mid",
    "tahun_pengalaman": 2,
}


def test_dealbreaker_word_boundary_title_only():
    s, reason, skip = score.score_job(
        {"title": "International Marketing Manager", "description": "", "snippet": "",
         "location": "Jakarta", "posted": ""}, PROFILE, now=NOW)
    assert skip is False
    assert "dealbreaker" not in reason

    s, reason, skip = score.score_job(
        {"title": "Marketing Intern", "description": "Great role", "snippet": "",
         "location": "Jakarta", "posted": ""}, PROFILE, now=NOW)
    assert skip is True and s == 0.0 and "intern" in reason

    # dealbreaker tidak dicek di deskripsi (hanya judul)
    s, reason, skip = score.score_job(
        {"title": "SEO Specialist", "description": "No internships here", "snippet": "",
         "location": "Jakarta", "posted": ""}, PROFILE, now=NOW)
    assert skip is False


def test_skill_match_uses_description_and_word_boundaries():
    job_title = {"title": "SEO Specialist", "description": "", "snippet": "",
                 "location": "Jakarta", "posted": ""}
    s_no_desc, _, _ = score.score_job(job_title, PROFILE, now=NOW)
    job_desc = {"title": "SEO Specialist", "description": "We need python and sql skills. Capital funding.",
                "snippet": "", "location": "Jakarta", "posted": ""}
    s_desc, reason, _ = score.score_job(job_desc, PROFILE, now=NOW)
    assert s_desc > s_no_desc
    # "api" tidak boleh cocok dengan "capital"
    _, reason2, _ = score.score_job(
        {"title": "Marketing Manager", "description": "capital raising", "snippet": "",
         "location": "Jakarta", "posted": ""}, PROFILE, now=NOW)
    assert "api" not in reason2


def test_freshness_requires_non_future_date():
    base = {"title": "SEO Specialist", "description": "", "snippet": "", "location": "Jakarta"}
    fresh, r1, _ = score.score_job(dict(base, posted="2026-12-20"), PROFILE, now=NOW)
    future, r2, _ = score.score_job(dict(base, posted="2027-01-10"), PROFILE, now=NOW)
    old, r3, _ = score.score_job(dict(base, posted="2026-01-01"), PROFILE, now=NOW)
    assert "fresh" in r1
    assert "fresh" not in r2
    assert "fresh" not in r3
    assert fresh > future and fresh > old


def test_seniority_penalty_and_lead_generation_exemption():
    senior, r1, _ = score.score_job(
        {"title": "Senior SEO Specialist", "description": "", "snippet": "",
         "location": "Jakarta", "posted": ""}, PROFILE, now=NOW)
    lead_gen, r2, _ = score.score_job(
        {"title": "Lead Generation Specialist", "description": "", "snippet": "",
         "location": "Jakarta", "posted": ""}, PROFILE, now=NOW)
    assert "penalti:seniority" in r1
    assert "penalti:seniority" not in r2
    assert senior < 55  # kena penalti seniority


def test_location_remote_from_description():
    remote, r1, _ = score.score_job(
        {"title": "SEO Specialist", "description": "Fully remote role", "snippet": "",
         "location": "Surabaya", "posted": ""}, PROFILE, now=NOW)
    assert "lokasi:" in r1 and "luar" not in r1
    outside, r2, _ = score.score_job(
        {"title": "SEO Specialist", "description": "", "snippet": "",
         "location": "Surabaya", "posted": ""}, PROFILE, now=NOW)
    assert "luar" in r2
    assert remote > outside


def test_score_bounds_and_none_fields():
    s, reason, skip = score.score_job(
        {"title": None, "description": None, "snippet": None, "location": None, "posted": None},
        PROFILE, now=NOW)
    assert 0 <= s <= 100
    assert skip is False


def test_pick_cv_prefers_role_and_returns_none_without_overlap():
    cvs = [
        {"key": "cv-seo.pdf", "label": "SEO", "roles": ["seo specialist"], "skills": ["seo"]},
        {"key": "cv-ai.pdf", "label": "AI", "roles": ["ai automation"], "skills": ["python", "api"]},
    ]
    key, hits = score.pick_cv({"title": "AI Automation Engineer", "description": "python api",
                               "snippet": ""}, cvs)
    assert key == "cv-ai.pdf"
    assert "ai automation" in hits
    key2, hits2 = score.pick_cv({"title": "Graphic Designer", "description": "photoshop",
                                 "snippet": ""}, cvs)
    assert key2 is None and hits2 == ""


def test_dealbreaker_hit_helper():
    assert score.dealbreaker_hit("Entry-Level SEO", PROFILE) == "entry level"
    assert score.dealbreaker_hit("Senior SEO", PROFILE) is None
