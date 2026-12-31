"""Tes tambahan pass-2: fallback/blocked JobStreet, multipass, Dealls, report, backup, sinonim."""
from __future__ import annotations

import json

import apply_linkedin as li
import core
import discover as disc
import jobstreet_apply as jsa
import report
import score


class FakeJS:
    """Page palsu: melayani JS_QUESTIONS dan mencatat pemanggilan handler jawaban."""

    def __init__(self, question_pages, handler_results=None):
        self.question_pages = list(question_pages)
        self.q_calls = 0
        self.handler_calls = []
        self.handler_results = list(handler_results or [])
        self.waited = 0

    def evaluate(self, script, arg=None):
        if script == jsa.JS_QUESTIONS:
            idx = min(self.q_calls, len(self.question_pages) - 1)
            self.q_calls += 1
            return json.dumps(self.question_pages[idx])
        self.handler_calls.append(arg)
        if self.handler_results:
            return self.handler_results.pop(0)
        return "clicked:ok"

    def wait_for_timeout(self, ms):
        self.waited += ms


def _run_jsa(monkeypatch, page, screen, job_id="job1"):
    logs = []
    monkeypatch.setattr(jsa, "_append_question_log", lambda entry: logs.append(entry))
    answered, unresolved = jsa.answer_questions(page, screen, job_id=job_id)
    return answered, unresolved, logs


def test_answer_questions_blocked_never_falls_back_even_when_fallback_on(monkeypatch):
    screen = {"positive_fallback": True, "rules": [
        {"match": "driver", "value": "Yes"}  # rule pun tidak boleh menang atas blocked
    ], "blocked_topics": ["driver'?s license"]}
    page = FakeJS([[{"kind": "radio", "id": "q1",
                     "question": "Do you have a driver's license?", "options": []}]])
    answered, unresolved, logs = _run_jsa(monkeypatch, page, screen)
    assert answered == 0
    assert len(unresolved) == 1 and unresolved[0].startswith("[blocked]")
    assert page.handler_calls == []            # tidak ada klik jawaban
    assert logs[-1]["status"] == "blocked"
    assert logs[-1]["job_id"] == "job1"


def test_answer_questions_unknown_radio_fallback_off_vs_on(monkeypatch):
    q = [{"kind": "radio", "id": "q1", "question": "Do you enjoy teamwork?", "options": ["Yes", "No"]}]
    page_off = FakeJS([q])
    ans_off, unres_off, _ = _run_jsa(monkeypatch, page_off, {"positive_fallback": False})
    assert ans_off == 0 and unres_off and page_off.handler_calls == []

    page_on = FakeJS([q])
    screen_on = {"positive_fallback": True, "blocked_topics": []}
    ans_on, unres_on, logs = _run_jsa(monkeypatch, page_on, screen_on)
    assert ans_on == 1 and unres_on == []
    assert page_on.handler_calls and page_on.handler_calls[0][2] == "Yes"
    assert logs[-1]["status"] == "fallback"


def test_answer_questions_conditional_multipass(monkeypatch):
    q1 = {"kind": "radio", "id": "q1", "question": "Do you know SQL?", "options": ["Yes", "No"]}
    q2 = {"kind": "radio", "id": "q2", "question": "Do you know Python?", "options": ["Yes", "No"]}
    # pass 1: hanya q1; setelah dijawab, q2 muncul (pertanyaan kondisional)
    page = FakeJS([[q1], [q1, q2], [q1, q2]],
                  handler_results=["clicked:yes", "clicked:yes"])
    screen = {"positive_fallback": False, "blocked_topics": [], "rules": [
        {"match": "sql", "value": "Yes"},
        {"match": "python", "value": "Yes"},
    ]}
    answered, unresolved, logs = _run_jsa(monkeypatch, page, screen)
    assert answered == 2
    assert unresolved == []
    assert len(page.handler_calls) == 2
    assert [entry["q"] for entry in logs] == ["Do you know SQL?", "Do you know Python?"]


def test_answer_questions_blocked_in_multipass_stops(monkeypatch):
    q1 = {"kind": "radio", "id": "q1", "question": "Do you know SQL?", "options": ["Yes", "No"]}
    q2 = {"kind": "radio", "id": "q2", "question": "What is your religion?", "options": ["Yes", "No"]}
    page = FakeJS([[q1], [q1, q2]])
    screen = {"rules": [{"match": "sql", "value": "Yes"}],
              "blocked_topics": ["\\b(religion|agama)\\b"]}
    answered, unresolved, _ = _run_jsa(monkeypatch, page, screen)
    assert answered == 1
    assert unresolved and unresolved[0].startswith("[blocked]")


def test_score_term_aliases():
    prof = {"target_roles": ["seo specialist"], "skills": ["seo", "google ads", "ml"],
            "lokasi_diterima": [], "level": "mid", "dealbreaker": []}
    job = {"title": "SEO Specialist", "location": "", "posted": "",
           "description": "Own search engine optimization and adwords; machine learning basics.",
           "snippet": ""}
    s, reason, _ = score.score_job(job, prof)
    assert "skill:" in reason
    assert "seo" in reason and "google ads" in reason and "ml" in reason
    assert score.term_in("google ads", "we run AdWords campaigns")
    assert score.term_in("k8s", "kubernetes cluster")
    assert not score.term_in("go", "good morning")


def test_dealls_parse_and_fields():
    payload = {"data": {"docs": [
        {"id": "abc123", "slug": "seo-specialist", "role": "SEO Specialist",
         "workplaceType": "hybrid", "publishedAt": "2026-12-29T08:21:51.885Z",
         "city": {"name": "Jakarta"}, "salaryRange": {"start": 5000000, "end": 6000000},
         "company": {"name": "PT Maju", "slug": "pt-maju"},
         "skills": [{"name": "SEO"}, {"name": "Copywriting"}]},
        {"id": "def456", "slug": "no-company-slug", "role": "Data Analyst",
         "company": {"name": "PT B"}, "city": None, "skills": None},
        {"id": "", "slug": "x", "role": "Broken", "company": {"name": "X", "slug": "x"}},
    ]}}
    items = disc.parse_dealls_payload(payload)
    assert len(items) == 2
    a = items[0]
    assert a["portal"] == "dealls" and a["job_id"] == "abc123"
    assert a["title"] == "SEO Specialist" and a["company"] == "PT Maju"
    assert a["url"] == "https://dealls.com/loker/seo-specialist~pt-maju"
    assert a["location"] == "Jakarta (hybrid)"
    assert "remote" not in a["snippet"].lower() and "hybrid" in a["snippet"]
    assert "SEO" in a["snippet"] and "Copywriting" in a["snippet"]
    assert a["salary"] == "IDR 5000000-6000000"
    assert a["posted"] == "2026-12-29"
    b = items[1]
    assert b["url"] == "https://dealls.com/loker/no-company-slug"
    assert b["location"] == "" and b["salary"] == "" and b["snippet"] == ""
    assert disc.parse_dealls_payload({}) == []
    assert disc.parse_dealls_payload({"data": {"docs": None}}) == []


def test_migrate_creates_backup_for_legacy_db(tmp_path):
    db = tmp_path / "jobs.db"
    import sqlite3

    raw = sqlite3.connect(db)
    raw.execute(
        "CREATE TABLE jobs (portal TEXT NOT NULL, job_id TEXT NOT NULL, title TEXT,"
        " status TEXT DEFAULT 'new', score REAL, reason TEXT, PRIMARY KEY (portal, job_id))"
    )
    raw.execute("INSERT INTO jobs (portal, job_id, title) VALUES ('jobstreet','1','Old')")
    raw.commit()
    raw.close()

    core.connect(db)
    baks = sorted(tmp_path.glob("jobs.db.bak-*"))
    assert len(baks) == 1
    # backup berisi data lama, belum ada kolom baru
    bak = sqlite3.connect(baks[0])
    cols = {r[1] for r in bak.execute("PRAGMA table_info(jobs)")}
    assert "easy_apply" not in cols
    assert bak.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
    bak.close()


def test_report_db_and_questions(tmp_path):
    db = tmp_path / "jobs.db"
    conn = core.connect(db)
    conn.execute("INSERT INTO jobs (portal, job_id, title, company, status, score, cv_id)"
                 " VALUES ('linkedin','1','SEO','PT A','scored',88,'cv.pdf')")
    conn.execute("INSERT INTO jobs (portal, job_id, title, status) VALUES ('jobstreet','2','X','new')")
    conn.execute("INSERT INTO cvs (cv_key, path) VALUES ('cv.pdf','/x')")
    core.record_application(conn, "jobstreet", "2", "cv.pdf", "", "submitted", "")
    core.record_application(conn, "linkedin", "1", "cv.pdf", "", "queued", "")
    conn.commit()
    rep = report.db_report(conn, {"daily_apply_limit": 5})
    assert rep["cvs"] == 1
    assert rep["quota"] == {"cap": 5, "used_24h": 1, "remaining": 4}
    assert rep["linkedin_waiting"] == 1
    assert rep["jobs_by_portal_status"]["linkedin:scored"] == 1
    assert rep["applications_by_result"]["jobstreet:submitted"] == 1
    assert rep["top_jobs"][0]["job_id"] == "1"

    qfile = tmp_path / "questions.jsonl"
    qfile.write_text(
        "\n".join([
            json.dumps({"q": "Punya SIM?", "status": "blocked"}),
            json.dumps({"q": "Punya SIM?", "status": "blocked"}),
            json.dumps({"q": "Unknown?", "status": "unresolved"}),
            json.dumps({"q": "Fine", "status": "answered"}),
            "bukan json",
        ]),
        encoding="utf-8",
    )
    stats = report.question_stats(qfile, 5)
    assert stats[0] == ("blocked", "Punya SIM?", 2)
    assert ("unresolved", "Unknown?", 1) in stats
    assert report.question_stats(tmp_path / "missing.jsonl") == []


def test_linkedin_prepare_detects_stall(monkeypatch):
    class StallEl:
        def is_visible(self):
            return True

        def is_enabled(self):
            return True

        def click(self, timeout=8000):
            return None

    class StallLocator:
        def count(self):
            return 1

        def nth(self, i):
            return StallEl()

    class StallPage:
        def evaluate(self, script):
            if script == li.JS_INFO:
                return json.dumps({"progress": "1/5", "heading": "Contact info",
                                   "buttons": [{"text": "Next", "aria": "", "disabled": False}],
                                   "radios": [], "selects": [], "texts": [], "groups": [], "blanks": []})
            return None

        def locator(self, sel):
            return StallLocator()

        def wait_for_timeout(self, ms):
            pass

    # tombol Next selalu bisa diklik tapi halaman tidak berubah → stuck setelah 3 langkah
    page = StallPage()
    res = li.prepare(page, "cv.pdf", {"rules": [], "blocked_topics": []}, max_steps=5)
    assert res["result"] == "stuck"
    assert len(res["steps"]) == 3


def test_linkedin_is_review_variants():
    assert li._is_review({"buttons": [{"text": "Submit application", "aria": ""}]})
    assert li._is_review({"buttons": [{"text": "Submit", "aria": ""}]})
    assert li._is_review({"buttons": [{"text": "", "aria": "Submit application"}]})
    assert not li._is_review({"buttons": [{"text": "Next", "aria": ""}]})


def test_manual_list_includes_dealls(tmp_path, monkeypatch, capsys):
    import sys

    import manual_list

    db = tmp_path / "jobs.db"
    monkeypatch.setattr(core, "DB", db)
    conn = core.connect()
    conn.execute(
        "INSERT INTO jobs (portal, job_id, title, company, location, url, status, score, cv_id)"
        " VALUES ('dealls','d1','SEO Specialist','PT Maju','Jakarta (hybrid)',"
        " 'https://dealls.com/loker/seo-specialist~pt-maju','scored',80,'cv-seo.pdf')"
    )
    conn.commit()
    monkeypatch.setattr(sys, "argv", ["manual_list.py", "--min-score", "50"])
    assert manual_list.main() == 0
    out = capsys.readouterr().out
    assert "SEO Specialist" in out
    assert "https://dealls.com/loker/seo-specialist~pt-maju" in out
