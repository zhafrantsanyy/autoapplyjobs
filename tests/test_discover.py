"""Tes unit discover.py & enrich.py."""
from __future__ import annotations

import discover as disc
import enrich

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
