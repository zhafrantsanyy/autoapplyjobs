"""Tes unit logika screening JobStreet (tanpa browser)."""
from __future__ import annotations

import jobstreet_apply as jsa

SCREEN = {
    "positive_fallback": False,
    "expected_salary_text": "Rp 10 million",
    "years_experience_text": "2 years",
    "qualification_text": "Bachelor Degree (S1)",
    "rules": [
        {"match": "expected salary|gaji yang diinginkan", "value": "salary"},
        {"match": "how many years", "value": "experience"},
        {"match": "education|pendidikan", "value": "qualification"},
        {"match": "sql", "value": "Yes"},
        {"match": "rate your english", "value": "Advanced"},
        {"match": "bad regex (", "value": "Broken"},
    ],
    "blocked_topics": [
        "driver'?s license",
        "\\bsim\\s*[abc]\\b",
        "willing to take a pay cut",
        "\\b(agama|religion|gender)\\b",
    ],
}


def test_is_blocked_uses_regex():
    assert jsa.is_blocked("Do you have a Driver's License?", SCREEN) is True
    assert jsa.is_blocked("Apakah Anda memiliki SIM A?", SCREEN) is True
    assert jsa.is_blocked("Simulasi kerja?", SCREEN) is False
    assert jsa.is_blocked("Apa agama Anda?", SCREEN) is True
    assert jsa.is_blocked("What is your expected salary?", SCREEN) is False


def test_match_rule_blocked_returns_none_even_if_rule_matches():
    screen = dict(SCREEN, rules=SCREEN["rules"] + [{"match": "driver", "value": "Yes"}])
    assert jsa.match_rule("Do you have a driver's license?", screen) is None
    assert jsa.is_blocked("Do you have a driver's license?", screen) is True


def test_match_rule_resolves_sentinels_and_skips_bad_regex():
    assert jsa.match_rule("What is your expected salary?", SCREEN) == "Rp 10 million"
    assert jsa.match_rule("How many years of experience do you have?", SCREEN) == "2 years"
    assert jsa.match_rule("Pendidikan terakhir Anda?", SCREEN) == "Bachelor Degree (S1)"
    assert jsa.match_rule("Do you know SQL?", SCREEN) == "Yes"
    assert jsa.match_rule("Where did you hear about us?", SCREEN) is None


def test_positive_fallback_defaults_false():
    assert jsa.positive_fallback_enabled({}) is False
    assert jsa.positive_fallback_enabled({"positive_fallback": False}) is False
    assert jsa.positive_fallback_enabled({"positive_fallback": True}) is True


def test_answer_candidates_case_insensitive():
    cands = jsa.answer_candidates("Yes")
    assert cands[0] == "Yes"
    assert any(c.lower() == "ya" for c in cands)


def test_pick_option_exact_substring_numeric_guard():
    assert jsa.pick_option(["Diploma 1", "Bachelor Degree (S1)"], "Bachelor Degree (S1)") == "Bachelor Degree (S1)"
    # angka 1 dari "S1" tidak boleh memilih "Diploma 1"
    assert jsa.pick_option(["Diploma 1", "Diploma 3"], "Bachelor Degree (S1)") is None
    assert jsa.pick_option(["2 years", "4 years"], "2 years") == "2 years"
    assert jsa.pick_option(["4 years", "10 million"], "Rp 10 million") == "10 million"
    assert jsa.pick_option(["Ya", "Tidak"], "") is None


def test_positive_pick_prefers_positive_tokens_not_substrings():
    best = jsa.positive_pick(["Malaysia only", "Ya, saya bersedia"])
    assert best == "Ya, saya bersedia"
    assert jsa.positive_pick(["Tidak", "Bukan"]) is not None
    assert jsa.positive_pick([]) is None
    best2 = jsa.positive_pick(["No", "Bachelor Degree"])
    assert best2 == "Bachelor Degree"
