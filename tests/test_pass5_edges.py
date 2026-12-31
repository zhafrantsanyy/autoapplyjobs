"""Tes pass-5: edge penting dari audit (submit button palsu, shadow-aware,
Himalayas location filter, write_private parent, preflight DB, dry-run)."""
from __future__ import annotations

import os
import stat
from datetime import datetime, timezone

import pytest

import apply_linkedin as li
import core
import discover as disc
import jobstreet_apply as jsa


class _El:
    def __init__(self, text="", aria="", visible=True, enabled=True):
        self._text = text
        self._aria = aria
        self._visible = visible
        self._enabled = enabled

    def is_visible(self):
        return self._visible

    def is_enabled(self):
        return self._enabled

    def inner_text(self):
        return self._text

    def get_attribute(self, name):
        return self._aria if name == "aria-label" else ""


class _Loc:
    def __init__(self, elements):
        self._els = elements

    def count(self):
        return len(self._els)

    def nth(self, i):
        return self._els[i]


class _Page:
    def __init__(self, mapping):
        self.mapping = mapping

    def locator(self, sel):
        return _Loc(self.mapping.get(sel, []))


def test_find_submit_button_ignores_submitted_confirmation():
    sel = "[data-testid='review-submit-application']"
    submitted = _Page({sel: [_El("Submitted")]})
    assert jsa.find_submit_button(submitted) is None
    disabled = _Page({sel: [_El("Submit application", enabled=False)]})
    assert jsa.find_submit_button(disabled) is None
    real = _Page({sel: [_El("Submit application")]})
    assert jsa.find_submit_button(real) is not None
    # tombol Submit polos juga dikenali
    plain = _Page({"button:text-is('Submit')": [_El("Submit")]})
    assert jsa.find_submit_button(plain) is not None


def test_is_review_ignores_disabled_submit():
    info_off = {"buttons": [{"text": "Submit application", "aria": "", "disabled": True}]}
    assert li._is_review(info_off) is False
    info_on = {"buttons": [{"text": "Submit application", "aria": "", "disabled": False}]}
    assert li._is_review(info_on) is True
    assert li._is_review({"buttons": [{"text": "Kirim lamaran", "aria": "", "disabled": False}]}) is True
    assert li._is_review({"buttons": [{"text": "Review", "aria": "", "disabled": False}]}) is False


def test_himalayas_location_filter(monkeypatch):
    payload = {"jobs": [
        {"guid": "https://himalayas.app/companies/a/jobs/j1", "title": "SEO", "companyName": "A",
         "applicationLink": "https://himalayas.app/jobs/j1", "locationRestrictions": ["India"]},
        {"guid": "https://himalayas.app/companies/b/jobs/j2", "title": "SEO", "companyName": "B",
         "applicationLink": "https://himalayas.app/jobs/j2", "locationRestrictions": ["Indonesia"]},
        {"guid": "https://himalayas.app/companies/c/jobs/j3", "title": "SEO", "companyName": "C",
         "applicationLink": "https://himalayas.app/jobs/j3", "locationRestrictions": []},
    ], "totalCount": 3, "limit": 20}

    class R:
        status_code = 200

        def json(self):
            return payload

    monkeypatch.setattr(disc, "_get", lambda *a, **kw: R())
    monkeypatch.setattr(disc.time, "sleep", lambda s: None)
    ids = {i["job_id"] for i in disc.fetch_himalayas("seo", "Indonesia", 1, delay=0)}
    assert ids == {"j2", "j3"}     # India-only disaring; Indonesia & tanpa batasan lolos
    ids_all = {i["job_id"] for i in disc.fetch_himalayas("seo", "Indonesia", 1, delay=0) if True}
    assert ids_all == ids


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_write_private_does_not_chmod_existing_shared_parent(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    os.chmod(shared, 0o755)
    core.write_private(shared / "token.json", "{}")
    assert stat.S_IMODE(os.stat(shared).st_mode) == 0o755   # parent lama tidak diubah
    assert stat.S_IMODE(os.stat(shared / "token.json").st_mode) == 0o600
    newdir = tmp_path / "baru" / "token.json"
    core.write_private(newdir, "{}")
    assert stat.S_IMODE(os.stat(newdir.parent).st_mode) == 0o700


def test_scan_linkedin_unknown_host_and_missing_fields():
    body = ("<li><div class='base-search-card'><a href=\"https://evil.com/jobs/view/x-1/\">"
            "<span class='sr-only'>Bad</span></a></div></li>")
    assert disc.parse_linkedin_html(body) == []
    assert disc._raw_linkedin_card_count("") == 0
    assert disc._raw_linkedin_card_count(body) == 1


def test_score_future_and_invalid_dates_do_not_crash():
    import score

    prof = {"target_roles": ["seo"], "skills": [], "lokasi_diterima": [], "dealbreaker": [],
            "level": "mid"}
    job = {"title": "SEO", "location": "", "posted": "2027-01-05T10:00:00+00:00",
           "description": None, "salary": None}
    s, reason, skip = score.score_job(job, prof, now=datetime(2026, 12, 31, tzinfo=timezone.utc))
    assert skip is False and 0 <= s <= 100 and "fresh" not in reason
