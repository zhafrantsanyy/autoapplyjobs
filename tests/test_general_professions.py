"""Bot harus berguna untuk profesi apa pun, bukan hanya bidang digital marketing/AI."""
from __future__ import annotations

import pytest

import core
import coverletter
import cv_index
import score

NURSE = {"target_roles": ["perawat"], "skills": ["pemasangan infus", "rekam medis"], "level": "mid"}


def test_profile_skills_are_detected_in_cv():
    cv = "Perawat ruang rawat inap. Pemasangan infus,  rekam medis elektronik."
    roles = cv_index.detect(cv, cv_index.with_profile_terms(cv_index.ROLE_VOCAB, ["Perawat"]))
    skills = cv_index.detect(cv, cv_index.with_profile_terms(cv_index.SKILL_VOCAB, NURSE["skills"]))
    assert roles[0] == "perawat" and set(NURSE["skills"]) <= set(skills)


def test_single_cv_is_used_for_target_role_only():
    cvs = [{"key": "cv.pdf", "label": "Perawat", "roles": [], "skills": []}]
    assert score.choose_cv({"title": "Perawat Klinik"}, cvs, NURSE)[0] == "cv.pdf"
    assert score.choose_cv({"title": "Data Analyst"}, cvs, NURSE)[0] is None
    assert score.choose_cv({"title": "Perawat Klinik"}, cvs * 2, NURSE)[0] is None


@pytest.mark.parametrize("roles,title,related", [
    (["perawat"], "Digital Marketing", False),
    (["staf akuntansi"], "Senior Akuntansi Officer", True),
    (["software engineer"], "Civil Engineer", False),        # kata jabatan umum tidak dihitung
    (["digital marketing"], "Marketing Officer", True),
])
def test_related_title_follows_target_roles(roles, title, related):
    assert score.related_title(title, roles) is related


def test_industrial_jobs_not_penalised_for_technicians():
    job = {"title": "Electrical Maintenance Technician", "description": "PLC"}
    tech = {"target_roles": ["maintenance technician", "automation technician"], "skills": ["plc"]}
    assert "industrial" not in score.score_job(job, tech)[1]
    assert "industrial" in score.score_job(job, {"target_roles": ["ai automation"], "skills": ["python"]})[1]


def test_keywords_default_to_target_roles():
    assert core.search_keywords({"keywords": []}, NURSE) == ["perawat"]
    assert core.search_keywords({"keywords": ["suster"]}, NURSE) == ["suster"]


@pytest.mark.parametrize("lang", ["id", "en"])
def test_letter_has_no_claims_beyond_profile(lang):
    body = coverletter.compose({"nama": "Sari", "tahun_pengalaman": 0},
                               {"title": "Perawat", "company": "RS A"}, "Perawat", [], lang=lang)
    low = body.lower()
    assert not any(w in low for w in ("sistem", "data", "systems", "0 tahun", "0 years", "sehari-hari"))
    assert "—" not in body
