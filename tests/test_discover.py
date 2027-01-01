"""Tes unit discover.py & enrich.py."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import core
import discover as disc
import enrich
import score
from jobstreet_cdp import build_url

BODY = """
<li><div class="base-search-card base-search-card--link">
<a class="base-card__full-link" href="https://id.linkedin.com/jobs/view/seo-specialist-at-pt-a-1234567890?a=b">
<span class="sr-only">SEO Specialist</span>
</a>
<a class="hidden-nested-link" href="/company/a">PT A</a>
<span class="job-search-card__location">Jakarta, Indonesia</span>
</div></li>
<li><div class="base-search-card">
<a class="base-card__full-link" href="https://www.linkedin.com/jobs/view/ai-engineer-at-pt-b-9999999999">
<span class="sr-only">AI Engineer</span>
</a>
<a class="hidden-nested-link" href="/company/b">PT B</a>
</div></li>
<li><div class="base-search-card">
<a class="base-card__full-link" href="https://www.linkedin.com/jobs/view/no-id-job-fallback">
<span class="sr-only">Fallback Job</span>
</a>
</div></li>
"""


def test_excluded_word_boundaries():
    cfg = {"exclude_title": ["intern", "part-time"], "must_include_title": []}
    assert disc.excluded("Marketing Intern", cfg) is True
    assert disc.excluded("International Marketing Manager", cfg) is False
    assert disc.excluded("Internal Audit Staff", cfg) is False
    assert disc.excluded("Part-Time Content Writer", cfg) is True
    cfg_must = {"exclude_title": [], "must_include_title": ["seo"]}
    assert disc.excluded("SEO Specialist", cfg_must) is False
    assert disc.excluded("Seoul Based Marketer", cfg_must) is True


def test_parse_linkedin_html_alignment_and_ids():
    items = disc.parse_linkedin_html(BODY)
    assert len(items) == 3
    assert items[0]["title"] == "SEO Specialist"
    assert items[0]["company"] == "PT A"
    assert items[0]["location"] == "Jakarta, Indonesia"
    assert items[0]["job_id"] == "1234567890"
    assert items[0]["url"].endswith("1234567890?a=b") is False  # query dibuang regex
    # kartu kedua tanpa lokasi — field tidak bergeser
    assert items[1]["title"] == "AI Engineer"
    assert items[1]["company"] == "PT B"
    assert items[1]["location"] == ""
    assert items[1]["job_id"] == "9999999999"
    # fallback id deterministik
    assert items[2]["job_id"] == disc.core.stable_id(items[2]["url"])
    assert items == disc.parse_linkedin_html(BODY)
    assert disc.parse_linkedin_html("") == []


def test_upsert_dedupe_and_preserve_fields(tmp_path):
    conn = disc.core.connect(tmp_path / "jobs.db")
    job = {"portal": "linkedin", "job_id": "1", "title": "SEO", "company": "PT A",
           "location": "Jakarta", "url": "https://x", "salary": "", "posted": "",
           "keyword": "seo", "snippet": "desc"}
    assert disc.upsert(conn, job) == "new"
    assert disc.upsert(conn, dict(job, title="", company="PT B")) == "dupe"
    conn.commit()
    row = conn.execute("SELECT title, company FROM jobs WHERE job_id='1'").fetchone()
    assert row["title"] == "SEO"       # tidak tertimpa kosong
    assert row["company"] == "PT B"


def test_strip_html():
    raw = ("<div><script>evil()</script><p>Hello&nbsp;<b>World</b></p><br/>"
           "<li>Job desc</li></div>")
    out = enrich.strip_html(raw)
    assert "evil" not in out
    assert "Hello" in out and "World" in out
    assert "Job desc" in out


# ------------------------------------------------------------------ filter pencarian
CARD = ('<li><div class="base-search-card"><a href="https://id.linkedin.com/jobs/view/seo-at-x-1234567890?x">'
        '<span class="sr-only">{title}</span></a><span class="job-search-card__location">Jakarta</span>'
        '<time class="job-search-card__listdate--new" datetime="{date}">1 day ago</time></div></li>')


def test_linkedin_posting_date_counts_as_fresh():
    now = datetime(2026, 12, 31, tzinfo=timezone.utc)
    job = disc.parse_linkedin_html(CARD.format(title="Digital Marketer", date="2026-12-30"))[0]
    assert job["posted"] == "2026-12-30"
    profile = {"target_roles": ["digital marketing"], "skills": ["seo"], "lokasi_diterima": ["jakarta"]}
    job["description"] = "seo"
    assert score.score_job(job, profile, now)[0] == 51
    assert disc.parse_linkedin_html(CARD.format(title="A", date=""))[0]["posted"] == ""


def _linkedin(monkeypatch, replies):
    calls = []

    def fake_get(url, params=None, **kw):
        calls.append(params)
        status, body = replies[len(calls) - 1]
        return SimpleNamespace(status_code=status, text=body)

    monkeypatch.setattr(disc, "_get", fake_get)
    jobs = disc.fetch_linkedin("seo", "Indonesia", 1, delay=0, max_age_days=7, easy_apply_only=True)
    return jobs, calls


def test_linkedin_search_sends_filters(monkeypatch):
    jobs, calls = _linkedin(monkeypatch, [(200, CARD.format(title="A", date="2026-12-30"))])
    assert len(jobs) == 1
    assert calls[0]["f_TPR"] == "r604800" and calls[0]["f_AL"] == "true"


def test_linkedin_empty_easy_apply_result_retries_without_it(monkeypatch):
    jobs, calls = _linkedin(monkeypatch, [(200, ""), (200, CARD.format(title="A", date="2026-12-30"))])
    assert len(jobs) == 1 and len(calls) == 2
    assert "f_AL" not in calls[1] and calls[1]["f_TPR"] == "r604800"


def test_linkedin_rate_limit_is_not_retried_without_filter(monkeypatch):
    jobs, calls = _linkedin(monkeypatch, [(429, "")])
    assert jobs == [] and len(calls) == 1


def test_jobstreet_url_uses_nearest_date_range():
    assert build_url("SEO Specialist", 1) == "https://id.jobstreet.com/seo-specialist-jobs"
    assert build_url("seo", 2, 7) == "https://id.jobstreet.com/seo-jobs?daterange=7&page=2"
    assert build_url("seo", 1, 10).endswith("?daterange=14")
    assert build_url("seo", 1, 90).endswith("/seo-jobs")


def test_enrich_marks_company_site_jobs_so_probe_skips_them(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DB", tmp_path / "jobs.db")
    conn = core.connect()
    for jid in ("1", "2"):
        conn.execute("INSERT INTO jobs (portal, job_id, title) VALUES ('linkedin', ?, 'T')", (jid,))
    conn.commit()
    pages = {"1": '<p>Deskripsi</p><code id="applyUrl" style="display: none"><!--"https://x.example"--></code>',
             "2": "<p>Deskripsi</p>"}
    monkeypatch.setattr(enrich.requests, "get", lambda url, **k: SimpleNamespace(
        status_code=200, text=pages[url.rsplit("/", 1)[1]]))
    monkeypatch.setattr(core, "load_config", lambda: {"linkedin_request_delay": 0})
    monkeypatch.setattr("sys.argv", ["enrich.py"])
    assert enrich.main() == 0
    rows = core.connect().execute("SELECT job_id, easy_apply, description FROM jobs ORDER BY job_id").fetchall()
    assert [tuple(r)[:2] for r in rows] == [("1", 0), ("2", None)] and all(r["description"] for r in rows)


class _Resp:
    def __init__(self, status_code, text=""):
        self.status_code, self.text = status_code, text


def test_enrich_gives_up_without_waiting_after_last_429(monkeypatch, capsys):
    sleeps = []
    monkeypatch.setattr(enrich.requests, "get", lambda *a, **k: _Resp(429))
    monkeypatch.setattr(enrich.time, "sleep", sleeps.append)
    assert enrich.fetch("linkedin", "1") == ("", False)
    err = capsys.readouterr().err
    assert len(sleeps) == 2 and err.count("tunggu") == 2
    assert "(3/3), lewati dulu" in err


def test_enrich_progress_line():
    assert enrich.progress(0, 40, 0, 20) == "progres 0/40"
    # 10 lowongan: 9 jeda sudah lewat, jeda ke-10 ikut dihitung → 75 dtk per lowongan
    assert enrich.progress(10, 40, 730, 20) == "progres 10/40, sisa sekitar 38 menit"
    assert enrich.progress(39, 40, 760, 20) == "progres 39/40, sisa kurang dari 1 menit"
    assert enrich.progress(40, 40, 900, 20) == "progres 40/40"


def test_enrich_main_reports_progress_for_failures_too(tmp_path, monkeypatch, capsys):
    conn = disc.core.connect(tmp_path / "jobs.db")
    for jid in ("1", "2"):
        disc.upsert(conn, {"portal": "linkedin", "job_id": jid, "title": f"SEO {jid}", "company": "PT A",
                           "location": "", "url": "https://x", "salary": "", "posted": "",
                           "keyword": "seo", "snippet": ""})
    conn.commit()
    monkeypatch.setattr(enrich.core, "connect", lambda: conn)
    monkeypatch.setattr(enrich.core, "load_config", lambda: {"linkedin_request_delay": 0})
    monkeypatch.setattr(enrich, "fetch", lambda portal, jid: ("deskripsi" if jid == "1" else "", False))
    monkeypatch.setattr("sys.argv", ["enrich.py"])
    assert enrich.main() == 0
    lines = [x for x in capsys.readouterr().out.splitlines() if x.startswith("progres")]
    assert lines == ["progres 0/2", "progres 1/2, sisa kurang dari 1 menit", "progres 2/2"]
