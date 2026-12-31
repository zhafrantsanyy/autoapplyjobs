"""Tes pencocokan jawaban: jawaban yang salah lebih buruk daripada berhenti."""
from __future__ import annotations

import pytest

import core
import dash_settings as settings
import jobstreet_apply as jsa
import matching as m


@pytest.mark.parametrize("want,options,expected", [
    # "ya" adalah potongan dari "saya": dulu memilih jawaban kebalikannya
    ("Yes", ["Tidak, saya tidak bersedia", "Ya, saya bersedia"], "Ya, saya bersedia"),
    ("No", ["Ya, saya bersedia", "Tidak, saya tidak bersedia"], "Tidak, saya tidak bersedia"),
    ("Yes", ["Saya belum pernah", "Ya, pernah"], "Ya, pernah"),
    ("Yes", ["I don't have it", "No, never"], None),
    ("Yes", ["Yes, full-time", "Yes, part-time", "No"], None),          # ambigu
    ("No", ["Not available", "Unknown", "Prefer not to say"], None),
    ("Indonesian citizen", ["I'm not an Indonesian citizen", "I'm an Indonesian citizen"],
     "I'm an Indonesian citizen"),
    # lama waktu
    ("3 years", ["1-3 years", "3-5 years"], "3-5 years"),
    ("1 years", ["Kurang dari 1 tahun", "1 tahun", "2 tahun"], "1 tahun"),
    ("2 years", ["Less than 2 years", "2 - 4 years", "More than 4 years"], "2 - 4 years"),
    ("7 years", ["1 tahun", "5 tahun", "Lebih dari 5 tahun"], "Lebih dari 5 tahun"),
    ("7 years", ["0-1", "2-5", "5+"], "5+"),
    ("5 years", ["3-5 years", "More than 5 years"], "3-5 years"),
    ("1 month", ["Less than 1 month", "1 - 3 months"], "1 - 3 months"),
    ("8 years", ["1 year", "2 years"], None),
    # gaji
    ("Rp 7.5 million", ["Rp 7 juta", "Rp 7.5 juta", "Rp 8 juta"], "Rp 7.5 juta"),
    ("Rp 10 million", ["Rp 5 - 8 juta", "Rp 8 - 12 juta"], "Rp 8 - 12 juta"),
    ("Rp 10 million", ["SGD 5000", "USD 700"], None),
    ("Advanced", ["Basic", "Professional", "Native or bilingual"], "Professional"),
])
def test_choose_option(want, options, expected):
    assert m.choose_option(options, want) == expected


def test_checkboxes_only_claim_known_skills():
    tools = ["HubSpot", "Google Ads", "Salesforce", "None of these"]
    assert m.choose_checkboxes(tools, "Yes", ["google ads", "seo"]) == ["Google Ads"]
    assert m.choose_checkboxes(tools, "Yes", []) == []                  # berhenti, bukan centang semua
    assert m.choose_checkboxes(tools, "No", ["google ads"]) == ["None of these"]
    assert m.choose_checkboxes(["Saya setuju"], "Yes", []) == ["Saya setuju"]
    assert m.choose_checkboxes(["Yes", "No"], "Yes", []) == ["Yes"]


def test_experience_answer_depends_on_known_skill():
    scr = {"years_experience_text": "3 years", "known_terms": ["seo", "digital marketing"],
           "skill_years": {"google ads": 1}}
    q = "How many years of experience do you have with {}?"
    assert m.experience_answer(q.format("SEO"), scr) == "3 years"
    assert m.experience_answer(q.format("Google Ads"), scr) == "1 years"
    assert m.experience_answer(q.format("Kubernetes"), scr) == ""
    assert m.experience_answer("How many years of work experience do you have?", scr) == "3 years"
    assert m.experience_answer("Berapa tahun pengalaman kerja kamu di posisi ini?", scr) == "3 years"
    assert m.experience_answer("Berapa tahun pengalaman kamu sebagai akuntan?", scr) == ""


@pytest.mark.parametrize("label,want,numeric,expected", [
    ("How many years of work experience do you have with SEO?", "2 years", False, "2"),
    ("Years of experience", "2 years", True, "2"),
    ("Notice period (in days)", "1 month", False, "30"),
    ("Notice period (in days)", "Immediately", False, None),
    ("Notice period", "1 month", False, "1 month"),
    ("Expected monthly salary", "Rp 8 million", False, "8000000"),
    ("Expected salary in SGD", "Rp 8 million", False, None),
    # "rp" di dalam "corporate" bukan rupiah
    ("How soon can you join our corporate team?", "Within 2 weeks", False, "Within 2 weeks"),
    ("Current company", "PT 88", False, "PT 88"),
])
def test_text_answer(label, want, numeric, expected):
    assert m.text_answer(label, want, numeric) == expected


# ------------------------------------------------------------------ screening.yaml bawaan
@pytest.fixture
def screen():
    choices = {"work_permit": "Yes", "willing_relocate": "Yes", "notice_period": "1 month"}
    text = (core.TEMPLATE_DIR / "screening.yaml").read_text(encoding="utf-8")
    s = settings.fill_screening(text, choices)[1]
    s.update(expected_salary_text="Rp 10 million", years_experience_text="2 years",
             qualification_text="Bachelor Degree (S1)", known_terms=["seo", "google ads"])
    return s


@pytest.mark.parametrize("question", [
    "Are you legally authorized to work in the United States?",
    "Have you ever failed a background check?",
    "Have you been convicted of a crime?",
    "Do you require relocation assistance?",
    "Do you have experience with PLC and SCADA?",
    "Do you have hands-on hardware or IoT experience?",
    "Have you shipped an LLM or ML system?",
    "Do you have experience in team management?",
    "Do you have experience with test automation?",
    "Do you have experience with Power BI?",             # tidak ada di profil
    "How many years of experience do you have with Kubernetes?",
    "Apa preferensi lokasi kerja kamu?",
    "What is your current salary?",                      # current_salary_text kosong
    "Do you have a Master's degree?",
])
def test_default_rules_stop_instead_of_claiming(screen, question):
    assert not jsa.match_rule(question, screen)


@pytest.mark.parametrize("question,answer", [
    ("Do you have experience with SEO?", "Yes"),
    ("Are you legally authorized to work in Indonesia?", "Yes"),
    ("Are you willing to undergo a background check?", "Yes"),
    ("Are you willing to relocate?", "Yes"),
    ("What is your notice period?", "1 month"),
    ("What are your salary expectations?", "Rp 10 million"),
    ("Apakah kamu memiliki gelar S1?", "Yes"),
    ("Berapa gaji yang kamu inginkan?", "Rp 10 million"),
])
def test_default_rules_still_answer_safe_questions(screen, question, answer):
    assert jsa.match_rule(question, screen) == answer


@pytest.mark.parametrize("question", [
    "Are you willing to relocate?", "Bersedia bekerja shift?", "Kota domisili kamu?", "LinkedIn URL",
])
def test_unfilled_template_text_is_never_typed(question):
    raw = core.load_yaml(core.TEMPLATE_DIR / "screening.yaml")
    assert not jsa.match_rule(question, raw)


@pytest.mark.parametrize("question,known,claimed", [
    ("Apakah kamu punya pengalaman pemasangan infus?", ["pemasangan infus"], True),
    ("Do you have experience using Accurate software?", ["accurate"], True),
    ("Apakah kamu pernah menggunakan SAP?", ["accurate"], False),
    ("Do you have experience in SEO and Kubernetes?", ["seo"], False),     # sebagian saja
    ("Are you an expert in SEO?", ["seo"], False),
    ("Do you have at least 5 experience in SEO?", ["seo"], False),
    ("Do you have experience?", ["seo"], False),
])
def test_skill_claim_needs_whole_topic(question, known, claimed):
    assert m.skill_claim(question, known) is claimed


def test_degree_answer_follows_qualification(screen):
    screen["qualification_text"] = "SMA"
    assert not jsa.match_rule("Do you have a bachelor degree?", screen)


def test_default_config_requires_real_values():
    problems = "\n".join(core.validate_setup(
        {"nama": "A", "email": "a@b.id", "telepon": "1"}, core.load_yaml(core.TEMPLATE_DIR / "screening.yaml")))
    for key in ("expected_salary_text", "years_experience_text", "qualification_text"):
        assert key in problems


# ------------------------------------------------------------------ klasifikasi halaman
@pytest.mark.parametrize("url,kind", [
    ("https://id.jobstreet.com/id/job/1/apply", "jobstreet"),
    ("https://careers.acme.com/apply?utm_source=jobstreet.com", "external"),
    ("https://jobstreet.com.evil.com/apply", "external"),
    ("https://acme.com/login?next=/apply", "external"),
    ("https://login.seek.com/login?returnUrl=https://id.jobstreet.com/job/1/apply", "login"),
    ("https://id.jobstreet.com/oauth/login?returnUrl=/job/1/apply", "login"),
])
def test_classify_url_uses_host(url, kind):
    assert jsa.classify_url(url) == kind


@pytest.mark.parametrize("text,sent", [
    ("Your application has been sent to PT Maju", True),
    ("Application submitted!", True),
    ("Lamaran kamu berhasil dikirim", True),
    ("Your application was NOT sent. Try again", False),
    ("Your application couldn’t be submitted", False),
    ("Your application will be sent to PT Maju", False),
    ("Lamaran gagal dikirim", False),
    ("Verify you are human", False),
    ("Submit application", False),
])
def test_sent_messages(text, sent):
    assert bool(jsa.sent_messages(text)) is sent
