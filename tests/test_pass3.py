"""Tes pass-3: fill_texts, answer_selects, batch reconnect, select/checkbox JobStreet."""
from __future__ import annotations

import json
import os
import stat

import pytest

import apply_linkedin as li
import batch_apply
import core
import jobstreet_apply as jsa


class FieldPage:
    def __init__(self):
        self.calls = []

    def locator(self, sel):
        page = self

        class L:
            def count(self):
                return 1
            first = property(lambda self: self)

            def is_visible(self):
                return True

            def fill(self, value):
                page.calls.append((sel, "fill", value))

            def select_option(self, label=None):
                page.calls.append((sel, "select", label))

            def check(self, force=False):
                page.calls.append((sel, "check", force))

        return L()

    def wait_for_timeout(self, ms):
        pass

    def evaluate(self, script, arg=None):
        self.calls.append(("evaluate", arg))
        return "clicked:ok"


def test_fill_texts_salary_essay_and_blocked(monkeypatch):
    page = FieldPage()
    info = {"texts": [
        {"id": "t1", "tag": "INPUT", "aria": "Expected monthly salary", "value": ""},
        {"id": "t2", "tag": "TEXTAREA", "aria": "Why do you want to join us?", "value": ""},
        {"id": "t3", "tag": "TEXTAREA", "aria": "Do you have a car?", "value": ""},
        {"id": "t4", "tag": "INPUT", "aria": "Already filled", "value": "existing"},
        {"id": "t5", "tag": "INPUT", "aria": "Notice period", "value": ""},
    ]}
    screen = {
        "rules": [{"match": "expected monthly salary", "value": "Rp 8 million"},
                  {"match": "notice period", "value": "1 month"}],
        "blocked_topics": ["do you have a car"],
    }
    letter = ("Perihal: Lamaran SEO\n\n"
              "Saya Budi, dengan pengalaman sekitar 2 tahun di bidang SEO. Saya tertarik pada posisi ini "
              "karena pekerjaannya sejalan dengan yang saya kerjakan sehari-hari.\n")
    answered, unresolved = li.fill_texts(page, info, screen, letter, company="")
    assert answered == 3
    assert any("blocked" in u and "car" in u.lower() for u in unresolved)
    fills = {(sel, val) for sel, kind, val in page.calls if kind == "fill"}
    assert any(sel.endswith("t1']") and val == "8000000" for sel, val in fills)
    assert any(sel.endswith("t2']") and "Saya Budi" in val for sel, val in fills)
    assert any(sel.endswith("t5']") and val == "1 month" for sel, val in fills)
    assert not any(sel.endswith("t3']") for sel, _ in fills)   # blocked tidak diisi
    assert not any(sel.endswith("t4']") for sel, _ in fills)   # tidak menimpa yang sudah ada


def test_answer_selects_email_language_blocked(monkeypatch):
    monkeypatch.setattr(li, "_my_email", lambda: "me@x.id")
    page = FieldPage()
    info = {"selects": [
        {"id": "s1", "label": "Email address", "value": "", "required": True,
         "options": ["other@y.id", "me@x.id"]},
        {"id": "s2", "label": "Select language", "value": "", "required": False,
         "options": ["English", "Bahasa Indonesia"]},
        {"id": "s3", "label": "Do you have a driver's license?", "value": "", "required": True,
         "options": ["Yes", "No"]},
        {"id": "s4", "label": "Phone country code", "value": "+62", "required": False,
         "options": ["+62", "+1"]},
    ]}
    screen = {"rules": [], "blocked_topics": ["driver'?s license"]}
    answered, unresolved = li.answer_selects(page, info, screen)
    assert answered == 2
    assert len(unresolved) == 1 and unresolved[0].startswith("[blocked]")
    sel_calls = [(sel, val) for sel, kind, val in page.calls if kind == "select"]
    assert any(sel.endswith("s1']") and val == "me@x.id" for sel, val in sel_calls)
    assert any(sel.endswith("s2']") and val == "English" for sel, val in sel_calls)


def test_answer_selects_email_missing_from_options(monkeypatch):
    monkeypatch.setattr(li, "_my_email", lambda: "me@x.id")
    page = FieldPage()
    screen = {"rules": [], "blocked_topics": []}
    # hanya satu opsi email → boleh dipakai
    info = {"selects": [{"id": "s1", "label": "E-Mail-Adresse", "value": "", "required": True,
                         "options": ["only@y.id"]}]}
    answered, unresolved = li.answer_selects(page, info, screen)
    assert answered == 1 and unresolved == []
    # banyak opsi email tapi tidak ada yang cocok → unresolved (tidak asal pilih)
    page2 = FieldPage()
    info2 = {"selects": [{"id": "s1", "label": "Email address", "value": "", "required": True,
                          "options": ["a@y.id", "b@y.id"]}]}
    answered2, unresolved2 = li.answer_selects(page2, info2, screen)
    assert answered2 == 0 and unresolved2


class _Ctx:
    def __init__(self):
        self.pages = []

    def new_page(self):
        self.pages.append("PAGE")
        return "PAGE"


class _BrowserOk:
    def __init__(self):
        self.contexts = [_Ctx()]

    def is_connected(self):
        return True


class _BrowserBroken:
    def __init__(self, connected=False):
        self.contexts = []
        self._connected = connected

    def is_connected(self):
        return self._connected


class _Chromium:
    def __init__(self, result):
        self.result = result
        self.connects = 0

    def connect_over_cdp(self, cdp, timeout=20000):
        self.connects += 1
        return self.result


class _PW:
    def __init__(self, result):
        self.chromium = _Chromium(result)


def test_batch_open_page_reconnects_and_sleeps_once(monkeypatch):
    sleeps = []
    monkeypatch.setattr(batch_apply.time, "sleep", lambda s: sleeps.append(s))
    good = _BrowserOk()
    pw = _PW(good)
    browser, page = batch_apply._open_page(pw, _BrowserBroken(), "http://127.0.0.1:9222", attempts=3)
    assert browser is good and page == "PAGE"
    assert pw.chromium.connects == 1
    assert sleeps == [45]


def test_batch_open_page_gives_up_without_sleeping_after_last(monkeypatch):
    sleeps = []
    monkeypatch.setattr(batch_apply.time, "sleep", lambda s: sleeps.append(s))
    broken = _BrowserBroken(connected=True)   # connected tapi contexts kosong
    pw = _PW(broken)
    browser, page = batch_apply._open_page(pw, broken, "cdp", attempts=3)
    assert page is None
    assert len(sleeps) == 2                    # tidak tidur setelah percobaan terakhir
    assert pw.chromium.connects == 2


def test_jobstreet_select_and_checkbox_handlers(monkeypatch):
    logs = []
    monkeypatch.setattr(jsa, "_append_question_log", lambda e: logs.append(e))

    class FakeSelectPage:
        def __init__(self):
            self.selects = []
            self.args = []

        def evaluate(self, script, arg=None):
            if script == jsa.JS_QUESTIONS:
                return json.dumps([
                    {"kind": "select", "id": "q1", "question": "Are you willing to work onsite?",
                     "options": ["Ya", "Tidak"]},
                    {"kind": "checkbox", "id": "ID_Q_1_V_1",
                     "question": "Which Microsoft Office products can you use?",
                     "options": ["Word", "Excel", "None of these"]},
                ])
            self.args.append(arg)
            return "clicked:1"

        def locator(self, sel):
            page = self

            class L:
                def count(self):
                    return 1
                first = property(lambda self: self)

                def select_option(self, label=None):
                    page.selects.append((sel, label))

            return L()

        def wait_for_timeout(self, ms):
            pass

    screen = {"positive_fallback": False, "blocked_topics": [], "rules": [
        {"match": "onsite", "value": "Yes"},
        {"match": "office", "value": "No"},
    ]}
    page = FakeSelectPage()
    answered, unresolved = jsa.answer_questions(page, screen, job_id="j9")
    assert answered == 2 and unresolved == []
    assert page.selects and page.selects[0][1] == "Ya"
    assert page.args == [["ID_Q_1_V_1", ["None of these"]]]
    assert all(e["job_id"] == "j9" for e in logs)


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_question_log_and_screenshot_permissions(tmp_path, monkeypatch):
    monkeypatch.setattr(jsa, "OUT", tmp_path)
    monkeypatch.setattr(core, "OUT", tmp_path)
    jsa._append_question_log({"ts": "x", "job_id": "1", "q": "Q?", "status": "unresolved"})
    p = tmp_path / "questions.jsonl"
    assert p.exists()
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600


def test_harden_file(tmp_path):
    p = tmp_path / "x.txt"
    p.write_text("secret")
    core.harden_file(p)
    assert p.read_text() == "secret"
    if os.name == "posix":      # Windows tidak punya bit izin 0600
        assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    core.harden_file(tmp_path / "missing.txt")  # tidak error
