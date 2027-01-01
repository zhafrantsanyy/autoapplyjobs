"""Tes kabar setelah melamar, saran CV, dan batas yang bisa diatur."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone

import pytest
from test_dashboard import add_app, add_job, conn, home  # noqa: F401  (fixture bersama)

import apply_linkedin as li
import batch_apply
import core
import dash_data as data
import dash_settings as settings
import followup
import outcomes
import tailor
import tracker


def sent(conn, job_id, days=10, **kw):  # noqa: F811
    add_job(conn, job_id, status="applied", **kw)
    add_app(conn, job_id, "submitted", portal=kw.get("portal", "jobstreet"))
    age(conn, "applications", "applied_at", job_id, days)


def age(conn, table, col, job_id, days):  # noqa: F811
    at = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    conn.execute(f"UPDATE {table} SET {col}=? WHERE job_id=?", (at, job_id))
    conn.commit()


def due(conn):  # noqa: F811
    return [r["job_id"] for r in data.followups(conn)]


def act(conn, job_id, action):  # noqa: F811
    return data.job_action(conn, "jobstreet", job_id, action)


# ------------------------------------------------------------------ kabar & follow up
def test_old_database_gets_outcomes_table(home):  # noqa: F811
    c = core.connect()
    c.execute("DROP TABLE outcomes")
    c.commit()
    c.close()
    c = core.connect()
    assert outcomes.stats(c) == {"cv": [], "portal": []}
    c.close()


@pytest.mark.parametrize("stage", list(outcomes.STAGES))
def test_answered_application_leaves_followup(conn, stage):  # noqa: F811
    sent(conn, "1")
    assert due(conn) == ["1"]
    act(conn, "1", stage)
    assert due(conn) == []
    assert data.applications(conn, "submitted")[0]["outcome"] == stage
    act(conn, "1", "no_reply")
    assert due(conn) == ["1"]


def test_followup_returns_after_a_week_then_stops_at_two(conn):  # noqa: F811
    sent(conn, "1", days=20)
    act(conn, "1", "followed_up")
    assert due(conn) == []
    age(conn, "outcomes", "followed_at", "1", 7)
    assert due(conn) == ["1"]
    act(conn, "1", "followed_up")
    age(conn, "outcomes", "followed_at", "1", 30)
    assert due(conn) == []


def test_undo_followup(conn):  # noqa: F811
    sent(conn, "1")
    act(conn, "1", "followed_up")
    act(conn, "1", "undo_followup")
    assert due(conn) == ["1"]
    assert data.applications(conn, "submitted")[0]["followups"] == 0


def test_cli_followup_uses_the_same_list(conn, monkeypatch, capsys):  # noqa: F811
    sent(conn, "1", title="Akuntan")
    sent(conn, "2", title="Perawat")
    act(conn, "1", "replied")
    monkeypatch.setattr(sys, "argv", ["followup.py"])
    assert followup.main() == 0
    out = capsys.readouterr().out
    assert "Perawat" in out and "Akuntan" not in out


def test_outcome_needs_a_sent_application(conn):  # noqa: F811
    add_job(conn, "1")
    for action in ("replied", "followed_up"):
        with pytest.raises(data.ActionError):
            act(conn, "1", action)


def test_rejected_after_interview_still_counts_as_interview(conn):  # noqa: F811
    for j in ("1", "2", "3"):
        sent(conn, j)
    sent(conn, "4", portal="linkedin")
    act(conn, "1", "interview")
    act(conn, "1", "rejected")
    act(conn, "2", "interview")
    act(conn, "2", "replied")          # membetulkan salah klik
    st = outcomes.stats(conn)
    js = next(r for r in st["portal"] if r["name"] == "jobstreet")
    assert js == {"name": "jobstreet", "sent": 3, "answered": 2, "interview": 1, "rejected": 1}
    assert st["cv"][0]["sent"] == 4


def test_job_sent_twice_counts_once(conn):  # noqa: F811
    sent(conn, "1")
    add_app(conn, "1", "submitted")
    assert outcomes.stats(conn)["portal"][0]["sent"] == 1


def test_export_stage_column(conn):  # noqa: F811
    for j in ("1", "2", "3"):
        sent(conn, j)
    act(conn, "1", "interview")
    act(conn, "2", "followed_up")
    got = {r["job_id"]: tracker.tahap(r) for r in tracker.fetch_rows(conn)}
    assert got == {"1": "Wawancara", "2": "Sudah di-follow up", "3": "Terkirim"}


# ------------------------------------------------------------------ saran CV
def test_skill_groups_and_synonyms():
    m = tailor.SkillMatcher(["Pemasangan infus", "SEO"])
    got = m.compare("Butuh pemasangan infus, search engine optimization, Excel, GA4, Google Analytics",
                    "Terbiasa memakai Excel")
    assert got["matched"] == ["excel"]
    assert got["unwritten"] == ["Pemasangan infus", "SEO"]
    assert len(got["missing"]) == 1                # ga4 = google analytics


def test_cv_gaps_counts_only_matching_jobs(conn):  # noqa: F811
    conn.execute("INSERT INTO cvs (cv_key, path, text) VALUES ('cv.pdf', 'x', 'Excel')")
    add_job(conn, "1", title="Staf", description="Excel dan SQL")
    add_job(conn, "2", title="Staf", description="SQL dan Python")
    add_job(conn, "3", description="Python", score=10)
    add_job(conn, "4", description="Python", status="archived")
    row = tailor.cv_gaps(conn, {"skills": ["python"]}, 45)[0]
    assert row["jobs"] == 2
    assert row["missing"][0] == {"term": "sql", "n": 2}
    assert row["unwritten"] == [{"term": "python", "n": 1}]
    assert row["matched"] == [{"term": "excel", "n": 1}]


def test_job_detail_without_indexed_cv(conn):  # noqa: F811
    add_job(conn, "1", description="Excel")
    assert data.job_detail(conn, "jobstreet", "1")["skills"] is None


# ------------------------------------------------------------------ batas
def test_limits_default_and_saved(home):  # noqa: F811
    assert (core.min_score({}), core.linkedin_queue_limit({})) == (45, 3)
    assert core.min_score({"min_apply_score": "rusak"}) == 45
    settings.save_config({"min_apply_score": "70", "linkedin_queue_limit": "5"})
    cfg = core.load_config()
    assert (core.min_score(cfg), core.linkedin_queue_limit(cfg)) == (70, 5)
    for bad in ({"min_apply_score": "101"}, {"linkedin_queue_limit": "16"}):
        with pytest.raises(settings.SettingsError):
            settings.save_config(bad)


def test_min_score_changes_ready_count(conn):  # noqa: F811
    add_job(conn, "1", score=50)
    assert data.overview(conn)["ready"] == 1
    settings.save_config({"min_apply_score": "60"})
    o = data.overview(conn)
    assert (o["ready"], o["min_score"]) == (0, 60)


def test_broken_config_keeps_dashboard_open(conn, home):  # noqa: F811
    (home / "config.yaml").write_text("a: [", encoding="utf-8")
    assert data.overview(conn)["problems"]


class FakePlaywright:
    """Pengganti sync_playwright: cukup untuk sampai ke perintah yang dipilih."""

    def __enter__(self):
        self.chromium = self
        self.contexts = [1]
        return self

    def __exit__(self, *_a):
        return False

    def connect_over_cdp(self, *_a, **_k):
        return self


@pytest.mark.parametrize("argv,want", [
    (["--queue"], (7, 62)), (["--queue", "2", "--min-score", "30"], (2, 30)),
])
def test_linkedin_queue_reads_config(home, monkeypatch, argv, want):  # noqa: F811
    settings.save_config({"min_apply_score": "62", "linkedin_queue_limit": "7"})
    got = []
    monkeypatch.setattr(sys, "argv", ["apply_linkedin.py", *argv])
    monkeypatch.setattr(core, "preflight_ok", lambda *_a: True)
    monkeypatch.setattr(li, "sync_playwright", FakePlaywright)
    monkeypatch.setattr(li, "cmd_queue", lambda _b, _c, limit, score, *_a, **_k: got.append((limit, score)) or 0)
    assert li.main() == 0
    assert got == [want]


def test_batch_apply_reads_config(conn, monkeypatch, capsys):  # noqa: F811
    add_job(conn, "1", score=50)
    settings.save_config({"min_apply_score": "60"})
    monkeypatch.setattr(sys, "argv", ["batch_apply.py", "--dry-run"])
    assert batch_apply.main() == 0
    assert "kandidat match: 0" in capsys.readouterr().out
