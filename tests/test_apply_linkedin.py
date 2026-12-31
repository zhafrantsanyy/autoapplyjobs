"""Tes unit helper apply_linkedin.py tanpa browser."""
from __future__ import annotations

import apply_linkedin as li


class FakePage:
    def __init__(self):
        self.clicked = []
        self.waited = []

    def evaluate(self, script, arg=None):
        self.clicked.append(arg)
        return True

    def wait_for_timeout(self, ms):
        self.waited.append(ms)


SCREEN = {
    "rules": [
        {"match": "sql", "value": "Yes"},
        {"match": "notice period", "value": "1 month"},
    ],
    "blocked_topics": ["driver'?s license"],
}


def test_url_is_job_exact_id():
    assert li.url_is_job("https://www.linkedin.com/jobs/view/123456/", "123456") is True
    assert li.url_is_job("https://www.linkedin.com/jobs/view/123456?x=1", "123456") is True
    assert li.url_is_job("https://www.linkedin.com/jobs/view/1234567/", "123456") is False
    assert li.url_is_job("https://www.linkedin.com/jobs/view/seo-role-123456/", "123456") is True
    assert li.url_is_job("https://www.linkedin.com/jobs/view/seo-role-1234567/", "123456") is False
    assert li.url_is_job("https://www.linkedin.com/feed/", "123456") is False


def test_id_selector_escapes_quotes():
    assert li._id_sel("select", "abc") == "select[id='abc']"
    assert li._id_sel("input", "a'b") == "input[id='a\\'b']"


def test_answer_groups_exact_and_blocked():
    page = FakePage()
    info = {"groups": [
        {"question": "Do you have SQL experience?", "options": [
            {"id": "r1", "text": "Yes"}, {"id": "r2", "text": "No"}]},
        {"question": "Do you have a driver's license?", "options": [
            {"id": "r3", "text": "Yes"}, {"id": "r4", "text": "No"}]},
        {"question": "Notice period?", "options": [
            {"id": "r5", "text": "1 month"}, {"id": "r6", "text": "2 months"}]},
        {"question": "Unknown question?", "options": [{"id": "r7", "text": "Yes"}]},
    ]}
    answered, unresolved = li.answer_groups(page, info, SCREEN)
    assert answered == 2
    assert any("blocked" in u for u in unresolved)
    assert any("Unknown question" in u for u in unresolved)
    assert any(c == "r1" for c in page.clicked)
    assert any(c == "r5" for c in page.clicked)
    assert not any(c == "r3" for c in page.clicked)


def test_answer_groups_no_does_not_match_not_available():
    page = FakePage()
    screen = {"rules": [{"match": "relocate", "value": "No"}], "blocked_topics": []}
    info = {"groups": [{"question": "Willing to relocate?", "options": [
        {"id": "r1", "text": "Not available"}, {"id": "r2", "text": "No"}]}]}
    answered, unresolved = li.answer_groups(page, info, screen)
    assert answered == 1
    assert page.clicked == ["r2"]
    assert unresolved == []


def test_company_brief_slug(tmp_path, monkeypatch):
    monkeypatch.setattr(li, "BRIEF_DIR", tmp_path)
    (tmp_path / "pt-maju-jaya.md").write_text("ringkasan perusahaan", encoding="utf-8")
    assert li.company_brief("PT Maju Jaya") == "ringkasan perusahaan"
    assert li.company_brief("") == ""
    assert li.company_brief("Tidak Ada") == ""
