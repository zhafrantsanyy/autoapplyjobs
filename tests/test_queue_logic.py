"""Tes antrean: lowongan tidak boleh hangus, macet, atau dilamar dua kali."""
from __future__ import annotations

import os
import sys
import time

import pytest

import apply_linkedin as li
import batch_apply
import core
import coverletter
import jobstreet_apply as jsa
import score

PROFILE = {"nama": "Budi", "email": "b@x.id", "telepon": "1", "target_roles": ["seo specialist"],
           "skills": ["seo"], "lokasi_diterima": ["jakarta", "remote", "indonesia"], "level": "mid"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    """DB, folder, dan aturan sementara; browser & jeda dipalsukan."""
    monkeypatch.setattr(core, "HERE", tmp_path)
    monkeypatch.setattr(core, "DB", tmp_path / "jobs.db")
    monkeypatch.setattr(core, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(core, "CV_DIR", tmp_path / "cv")
    monkeypatch.setattr(core, "BRIEF_DIR", tmp_path / "briefs")
    monkeypatch.setattr(core, "OUT", tmp_path)
    monkeypatch.setattr(batch_apply, "OUT", tmp_path)
    monkeypatch.setattr(core, "COVERLETTER_DIR", tmp_path / "cl")
    monkeypatch.setattr(coverletter, "OUT", tmp_path / "cl")
    monkeypatch.setattr(core, "load_profile", lambda: dict(PROFILE))
    monkeypatch.setattr(core, "load_config", lambda: {"daily_apply_limit": 20})
    monkeypatch.setattr(core, "preflight_ok", lambda *a: True)
    rules = tmp_path / "screening.yaml"
    rules.write_text("rules: []\n")
    old = time.time() - 3600
    os.utime(rules, (old, old))

    class PW:
        chromium = type("C", (), {"connect_over_cdp": staticmethod(lambda *a, **k: "browser")})

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return None

    class Page:
        closed = 0

        def close(self):
            Page.closed += 1

    sleeps: list[float] = []
    monkeypatch.setattr(batch_apply, "sync_playwright", PW)
    monkeypatch.setattr(batch_apply, "_open_page", lambda pw, b, cdp: (b, Page()))
    monkeypatch.setattr(batch_apply.time, "sleep", sleeps.append)
    conn = core.connect()
    conn.execute("INSERT INTO cvs (cv_key, path, label, text) VALUES ('cv.pdf','/x','SEO','teks cv')")
    conn.commit()
    return type("Env", (), {"conn": conn, "sleeps": sleeps, "page": Page, "rules": rules})


def _jobs(conn, portal, n, skor=70.0, easy=None, start=0):
    for i in range(start, start + n):
        conn.execute("INSERT INTO jobs (portal, job_id, title, company, status, score, cv_id, easy_apply)"
                     " VALUES (?,?,'SEO Specialist','PT A','scored',?,'cv.pdf',?)", (portal, str(i), skor - i, easy))
    conn.commit()


def _batch(monkeypatch, result, *args):
    seen = []

    def flow(page, job_id, row, letter, screen, submit):
        seen.append(job_id)
        assert letter
        return {"result": result(job_id) if callable(result) else result}

    monkeypatch.setattr(jsa, "run_flow", flow)
    monkeypatch.setattr(sys, "argv", ["batch_apply.py", "--min-score", "10", *args])
    return batch_apply.main(), seen


def _results(conn):
    return dict(conn.execute("SELECT result, COUNT(*) FROM applications GROUP BY result").fetchall())


def test_missing_letter_is_generated_not_skipped_forever(env, monkeypatch):
    _jobs(env.conn, "jobstreet", 3)
    rc, seen = _batch(monkeypatch, "submitted")
    assert rc == 0 and seen == ["0", "1", "2"]
    assert _results(env.conn) == {"draft": 3, "submitted": 3}
    assert len(env.sleeps) == 2                    # jeda hanya di antara lamaran sungguhan


def test_old_no_letter_skips_are_recovered(env):
    core.record_application(env.conn, "jobstreet", "1", "cv.pdf", "", "skipped", "surat belum ada")
    core.record_application(env.conn, "jobstreet", "2", "cv.pdf", "", "skipped", "dealbreaker: intern")
    assert batch_apply.already_applied(env.conn, "1") is False
    assert batch_apply.already_applied(env.conn, "2") is True


def test_job_without_indexed_cv_does_not_use_quota(env, monkeypatch):
    _jobs(env.conn, "jobstreet", 3)
    env.conn.execute("UPDATE jobs SET cv_id='hilang.pdf' WHERE job_id='0'")
    env.conn.commit()
    _, seen = _batch(monkeypatch, "submitted", "--limit", "2")
    assert seen == ["1", "2"]
    assert batch_apply.already_applied(env.conn, "0") is False


@pytest.mark.parametrize("problem", ["login_required", "challenge"])
def test_session_problem_stops_batch_without_burning_jobs(env, monkeypatch, problem):
    _jobs(env.conn, "jobstreet", 5)
    rc, seen = _batch(monkeypatch, lambda j: "submitted" if j == "0" else problem)
    assert rc == 2 and seen == ["0", "1"]          # exit 2 → jalan.bat berhenti
    assert _results(env.conn)["submitted"] == 1 and problem not in _results(env.conn)
    assert batch_apply.already_applied(env.conn, "1") is False
    assert env.page.closed == 1                    # tab login/captcha dibiarkan terbuka


def test_needs_review_retried_once_per_rule_change(env, monkeypatch):
    _jobs(env.conn, "jobstreet", 1)
    assert _batch(monkeypatch, "needs_review")[1] == ["0"]
    assert _batch(monkeypatch, "needs_review")[1] == []
    assert _batch(monkeypatch, "needs_review", "--retry-review")[1] == ["0"]
    future = time.time() + 60
    os.utime(env.rules, (future, future))
    assert _batch(monkeypatch, "submitted")[1] == ["0"]
    assert _batch(monkeypatch, "submitted", "--retry-review")[1] == []


def test_unconfirmed_counts_toward_quota_and_is_never_retried(env, monkeypatch):
    _jobs(env.conn, "jobstreet", 1)
    _batch(monkeypatch, "submit_unconfirmed")
    assert core.submitted_last_24h(env.conn) == 1
    assert core.already_processed(env.conn, "jobstreet", "0", retry_failed=True, retry_review=True)


def test_batch_rejects_bad_limits(env, monkeypatch):
    for bad in (["--limit", "-1"], ["--min-gap", "9", "--max-gap", "1"]):
        with pytest.raises(SystemExit):
            _batch(monkeypatch, "submitted", *bad)


def test_linkedin_queue_moves_past_needs_review(env):
    _jobs(env.conn, "linkedin", 6, easy=1)
    first = [r["job_id"] for r in li.queue_candidates(env.conn, 3, 10)]
    for j in first:
        core.record_application(env.conn, "linkedin", j, "cv.pdf", "", "needs_review")
    second = [r["job_id"] for r in li.queue_candidates(env.conn, 3, 10)]
    assert first == ["0", "1", "2"] and second == ["3", "4", "5"]
    core.record_application(env.conn, "linkedin", "3", "cv.pdf", "", "failed")
    assert "3" not in [r["job_id"] for r in li.queue_candidates(env.conn, 9, 10)]
    assert "3" in [r["job_id"] for r in li.queue_candidates(env.conn, 9, 10, retry_failed=True)]


def test_coverletter_top_ignores_processed_jobs(env, monkeypatch):
    _jobs(env.conn, "linkedin", 2, skor=90)
    _jobs(env.conn, "jobstreet", 1, skor=50)
    for j in ("0", "1"):
        core.record_application(env.conn, "linkedin", j, "cv.pdf", "", "failed")
    env.conn.commit()
    monkeypatch.setattr(sys, "argv", ["coverletter.py", "--top", "2"])
    assert coverletter.main() == 0
    assert (core.COVERLETTER_DIR / "jobstreet-0.md").exists()


def test_letter_body_ignores_dashes_in_title():
    text = "# SEO --- Jakarta — PT X\n\n- Skor: 65\n\n---\n\nHalo\n\n---\nSalam\n"
    assert core.letter_body(text) == "Halo\n\n---\nSalam"


# ------------------------------------------------------------------ penilaian
def _score(profile=None, **job):
    base = {"title": "SEO Specialist", "location": "Jakarta", "description": "seo"}
    return score.score_job({**base, **job}, {**PROFILE, **(profile or {})})


@pytest.mark.parametrize("location,skip", [
    ("Jakarta Selatan, Jakarta Raya", False), ("Jayapura, Papua", True), ("Surabaya, East Java, Indonesia", True),
    ("Indonesia", False), ("Remote", False), ("", False), ("Jabodetabek", False),
])
def test_location_is_a_filter(location, skip):
    s, reason, skipped = _score(location=location)
    assert skipped is skip
    if skip:
        assert s == 0 and "lokasi:luar" in reason


def test_location_filter_options():
    assert _score(location="Jayapura", description="seo, fully remote")[2] is False
    assert _score({"filter_lokasi": False}, location="Jayapura")[2] is False
    assert _score({"lokasi_diterima": ["indonesia"]}, location="Jayapura")[2] is False


def test_adjacent_title_without_skill_stays_below_apply_threshold():
    today = core.now_iso()[:10]
    assert _score(title="Product Packing Staff", description="packing barang", posted=today)[0] < 45
    assert "role:adjacent" in _score({"target_roles": ["digital marketing"]}, title="Marketing Officer",
                                    description="seo", posted=today)[1]


@pytest.mark.parametrize("description,skip", [
    ("Dibutuhkan 2 orang staf SEO. Gaji kompetitif dan bonus.", False),
    ("Minimal 3 tahun pengalaman SEO, gaji menarik, 5 hari kerja", False),
    ("Kami butuh SEO. Gaji: Rp 3.000.000 - Rp 4.000.000 per bulan", True),
    ("SEO, gaji 3-4 juta", True),
    ("SEO, gaji 6 - 8 juta, uang makan 500 ribu", False),
    ("SEO, upah Rp 150.000 per hari", False),
])
def test_salary_read_from_description(description, skip):
    assert _score({"gaji_minimum": 5_000_000}, description=description)[2] is skip
