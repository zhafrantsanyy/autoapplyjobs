"""Tes pass-3: core (gaji, validasi, backup), score, discover, coverletter."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import core
import coverletter as cl
import discover as disc
import score

NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)


# ------------------------------------------------------------------ core
def test_salary_digits_edge_cases():
    assert core.salary_digits("Rp 10k") == "10000"
    assert core.salary_digits("10jt") == "10000000"
    assert core.salary_digits("5rb") == "5000"
    assert core.salary_digits("Est. 2020, gaji Rp 10 juta") == "10000000"
    assert core.salary_digits("10.000.000,00") == "10000000"
    assert core.salary_digits("2,01 juta") == "2010000"
    assert core.salary_digits("Rp 8 million") == "8000000"
    assert core.salary_digits(None) == ""


def test_parse_salary_idr():
    assert core.parse_salary_idr("Rp 5-7 juta") == (5_000_000, 7_000_000)
    assert core.parse_salary_idr("IDR 8.000.000 - 10.000.000 per month") == (8_000_000, 10_000_000)
    assert core.parse_salary_idr("Rp 10 juta/bulan") == (10_000_000, 10_000_000)
    assert core.parse_salary_idr("Rp 96 juta/tahun") == (8_000_000, 8_000_000)
    assert core.parse_salary_idr("Gaji kompetitif") is None
    assert core.parse_salary_idr("SGD 5000") is None
    assert core.parse_salary_idr("USD 3000-4000") is None
    assert core.parse_salary_idr("") is None
    assert core.parse_salary_idr("5-3 juta") is None  # high < low


def test_phrase_any_in_variants():
    assert core.phrase_any_in("intern", "Marketing Internship") is True
    assert core.phrase_any_in("freelance", "Freelancer Designer") is True
    assert core.phrase_any_in("fresh graduate", "Fresh Graduates Program") is True
    assert core.phrase_any_in("intern", "International Sales") is False
    assert core.phrase_any_in("part-time", "Part Time Admin") is True


def test_validate_details_and_placeholder_bypass(monkeypatch, capsys):
    bad_profile = {"nama": "Nama Lengkap Kamu", "email": "emailkamu@gmail.com", "telepon": "+62 8xx xxxx"}
    clean_screen = {
        "expected_salary_text": "Rp 10 million",
        "years_experience_text": "2 years",
        "qualification_text": "Bachelor Degree (S1)",
        "rules": [{"match": "gaji", "value": "10000000"}],
        "blocked_topics": ["driver'?s license"],
    }
    details = core.validate_setup_details(bad_profile, clean_screen, {"portals": ["linkedin"]})
    assert details and all(k == "placeholder" for k, _ in details)

    clean_profile = {"nama": "Budi", "email": "budi@example.id", "telepon": "+628123456"}
    broken_screen = dict(clean_screen, rules=[{"match": "(", "value": "x"}])
    config_details = core.validate_setup_details(
        clean_profile, broken_screen, {"portals": "linkedin", "max_pages": -2})
    kinds = {k for k, _ in config_details}
    assert kinds == {"config"}

    monkeypatch.setenv("AUTOAPPLY_ALLOW_PLACEHOLDERS", "1")
    assert core.preflight_ok(bad_profile, clean_screen, {"portals": ["linkedin"]}) is True
    assert core.preflight_ok(clean_profile, broken_screen, {"portals": ["linkedin"]}) is False
    capsys.readouterr()


def test_validate_portals_all(monkeypatch):
    p = {"nama": "A", "email": "a@b.id", "telepon": "1"}
    s = {"expected_salary_text": "x", "years_experience_text": "y", "qualification_text": "z",
         "rules": [], "blocked_topics": []}
    for portal in ("linkedin", "kalibrr", "dealls", "karirhub", "himalayas", "jobstreet"):
        assert core.validate_setup(p, s, {"portals": [portal]}) == []
    assert core.validate_setup(p, s, {"portals": ["unknown"]}) != []


def test_connect_no_backup_for_fresh_and_prunes_backups(tmp_path):
    db = tmp_path / "jobs.db"
    conn = core.connect(db)
    assert list(tmp_path.glob("jobs.db.bak-*")) == []
    # buat backup berulang, hanya 3 terbaru disimpan
    for _ in range(5):
        core._backup_db(conn)
    baks = list(tmp_path.glob("jobs.db.bak-*"))
    assert len(baks) == 3


def test_connect_backup_before_migration(tmp_path):
    db = tmp_path / "legacy.db"
    raw = sqlite3.connect(db)
    raw.execute(
        "CREATE TABLE jobs (portal TEXT NOT NULL, job_id TEXT NOT NULL, title TEXT,"
        " last_seen TEXT, status TEXT DEFAULT 'new', PRIMARY KEY (portal, job_id))"
    )
    raw.execute("INSERT INTO jobs (portal, job_id, title) VALUES ('jobstreet','1','Old')")
    raw.commit()
    raw.close()
    conn = core.connect(db)
    baks = sorted(tmp_path.glob("legacy.db.bak-*"))
    assert len(baks) == 1
    bak = sqlite3.connect(baks[0])
    bak_cols = {r[1] for r in bak.execute("PRAGMA table_info(jobs)")}
    assert "easy_apply" not in bak_cols
    bak.close()
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    assert {"easy_apply", "cv_id", "description", "detail_tries"} <= cols


def test_submitted_or_unconfirmed_and_retryable(tmp_path):
    conn = core.connect(tmp_path / "jobs.db")
    core.record_application(conn, "linkedin", "1", "cv.pdf", "", "submit_unconfirmed", "")
    conn.commit()
    assert core.has_submitted_or_unconfirmed(conn, "linkedin", "1") is True
    assert core.already_processed(conn, "linkedin", "1") is True
    assert core.already_processed(conn, "linkedin", "1", retry_failed=True) is True
    core.record_application(conn, "jobstreet", "2", "cv.pdf", "", "no_continue", "")
    conn.commit()
    assert core.already_processed(conn, "jobstreet", "2", retry_failed=True) is False


# ------------------------------------------------------------------ score
def _profile(**over):
    base = {
        "target_roles": ["seo specialist"], "skills": ["seo", "python"],
        "lokasi_diterima": ["jakarta"], "dealbreaker": ["intern"], "level": "mid",
        "tahun_pengalaman": 2,
    }
    base.update(over)
    return base


def test_score_dealbreaker_variants():
    _, reason, skip = score.score_job(
        {"title": "Marketing Internship", "location": "Jakarta", "posted": ""}, _profile(), now=NOW)
    assert skip is True and "intern" in reason
    _, _, skip2 = score.score_job(
        {"title": "International Marketing", "location": "Jakarta", "posted": ""}, _profile(), now=NOW)
    assert skip2 is False


def test_score_seniority_variants():
    _, reason, _ = score.score_job(
        {"title": "Staff Marketing", "location": "Jakarta", "posted": ""}, _profile(), now=NOW)
    assert "penalti:seniority" not in reason
    _, reason2, _ = score.score_job(
        {"title": "Head Office Admin", "location": "Jakarta", "posted": ""}, _profile(), now=NOW)
    assert "penalti:seniority" not in reason2
    _, reason3, _ = score.score_job(
        {"title": "Chief Marketing Officer", "location": "Jakarta", "posted": ""}, _profile(), now=NOW)
    assert "penalti:seniority" in reason3


def test_score_remote_negation_and_date_boundary():
    base = {"title": "SEO Specialist", "location": "Surabaya", "posted": "2026-12-17"}
    no_remote = dict(base, description="This is not remote; work from office.")
    _, reason, _ = score.score_job(no_remote, _profile(), now=NOW)
    assert "lokasi:luar" in reason
    remote = dict(base, description="Fully remote role, work from home.")
    _, reason2, _ = score.score_job(remote, _profile(), now=NOW)
    assert "luar" not in reason2
    # tepat 14 hari lalu = fresh; 15 hari bukan
    fresh = dict(base, posted="2026-12-17", description="")
    _, r_fresh, _ = score.score_job(fresh, _profile(), now=NOW)
    assert "fresh" in r_fresh
    old = dict(base, posted="2026-12-16", description="")
    _, r_old, _ = score.score_job(old, _profile(), now=NOW)
    assert "fresh" not in r_old


def test_score_salary_minimum_filter():
    prof = _profile(lokasi_diterima=[], gaji_minimum=8_000_000)
    below = {"title": "SEO Specialist", "location": "Jakarta", "posted": "",
             "salary": "Rp 5-7 juta"}
    s, reason, skip = score.score_job(below, prof, now=NOW)
    assert skip is True and "gaji di bawah minimum" in reason and s == 0.0

    above = dict(below, salary="Rp 9-12 juta")
    _, _, skip2 = score.score_job(above, prof, now=NOW)
    assert skip2 is False

    unknown = dict(below, salary="")
    _, _, skip3 = score.score_job(unknown, prof, now=NOW)
    assert skip3 is False

    desc_only = dict(below, salary="", description="Gaji Rp 6.000.000/bulan\nKerja onsite")
    _, reason4, skip4 = score.score_job(desc_only, prof, now=NOW)
    assert skip4 is True


def test_score_scam_flags_penalize_not_skip():
    job = {"title": "Admin Online", "location": "Jakarta", "posted": "",
           "description": "Lowongan mudah, tanpa wawancara, wajib bayar biaya pendaftaran."}
    plain = {"title": "Admin Online", "location": "Jakarta", "posted": "", "description": "Admin biasa."}
    s_bad, r_bad, skip_bad = score.score_job(job, _profile(), now=NOW)
    s_ok, r_ok, _ = score.score_job(plain, _profile(), now=NOW)
    assert skip_bad is False and "flag:" in r_bad
    assert s_bad < s_ok
    assert score.scam_flags("Mohon kirim foto KTP dan kode OTP")
    assert score.scam_flags("Kami mencari admin") == []


def test_score_alias_dedupe_and_plural():
    prof = _profile(skills=["seo", "search engine optimization", "sql"], lokasi_diterima=[])
    job = {"title": "SEO Specialist", "location": "", "posted": "",
           "description": "Search engine optimization and MySQL experience"}
    _, reason, _ = score.score_job(job, prof, now=NOW)
    # seo + search engine optimization = satu grup; sql cocok via mysql
    skill_part = reason.split("skill:", 1)[1].split(";", 1)[0]
    assert skill_part.split("+").count("seo") == 1
    assert "sql" in skill_part
    assert score.term_in("api", "REST APIs and JSON APIs")
    assert score.term_in("sql", "MySQL database")
    assert not score.term_in("sql", "NoSQL only")


def test_score_preserves_cv_when_draft_exists(tmp_path, monkeypatch):
    import sys

    db = tmp_path / "jobs.db"
    monkeypatch.setattr(core, "DB", db)
    conn = core.connect()
    conn.execute("INSERT INTO cvs (cv_key, path, label, roles, skills) VALUES (?,?,?,?,?)",
                 ("cv-a.pdf", "/a", "SEO", '["seo specialist"]', '["seo"]'))
    conn.execute("INSERT INTO cvs (cv_key, path, label, roles, skills) VALUES (?,?,?,?,?)",
                 ("cv-b.pdf", "/b", "Other", '["seo specialist"]', '["seo"]'))
    conn.execute(
        "INSERT INTO jobs (portal, job_id, title, location, url, description, status, cv_id)"
        " VALUES ('linkedin','1','SEO Specialist','Jakarta','https://x','seo','scored','cv-b.pdf')"
    )
    core.record_application(conn, "linkedin", "1", "cv-b.pdf", "x.md", "draft", "")
    conn.commit()
    monkeypatch.setattr(sys, "argv", ["score.py", "--rescore", "--top", "5"])
    assert score.main() == 0
    row = conn.execute("SELECT cv_id, score FROM jobs WHERE job_id='1'").fetchone()
    assert row["cv_id"] == "cv-b.pdf"      # draft CV tidak diganti
    assert row["score"] > 0


# ------------------------------------------------------------------ discover
def test_excluded_variants_and_dealls_remote_filter(monkeypatch):
    cfg = {"exclude_title": ["intern", "freelance", "fresh graduate"], "must_include_title": []}
    assert disc.excluded("Marketing Internship", cfg) is True
    assert disc.excluded("Freelancer Designer", cfg) is True
    assert disc.excluded("Fresh Graduates Program", cfg) is True
    assert disc.excluded("International Sales", cfg) is False

    payload = {"data": {"docs": [
        {"id": "1", "slug": "a", "role": "SEO", "workplaceType": "onsite",
         "city": {"name": "Bandung"}, "company": {"name": "A", "slug": "a"}, "skills": []},
        {"id": "2", "slug": "b", "role": "SEO", "workplaceType": "remote",
         "city": {"name": "Bandung"}, "company": {"name": "B", "slug": "b"}, "skills": []},
        {"id": "3", "slug": "c", "role": "SEO", "workplaceType": "hybrid",
         "city": {"name": "Jakarta"}, "company": {"name": "C", "slug": "c"}, "skills": []},
    ], "totalPages": 1}}

    class R:
        status_code = 200
        def json(self):
            return payload

    monkeypatch.setattr(disc, "_get", lambda *a, **kw: R())
    items = disc.fetch_dealls("SEO", "jakarta", 1, delay=0)
    ids = {i["job_id"] for i in items}
    assert ids == {"2", "3"}   # Bandung remote & Jakarta hybrid lolos; Bandung onsite tidak


def test_linkedin_parse_numeric_url_and_host_guard():
    body = (
        '<li><div class="base-search-card"><a href="https://www.linkedin.com/jobs/view/4312345678/">'
        '<span class="sr-only">Data Analyst</span></a></div></li>'
        '<li><div class="base-search-card"><a href=\'https://id.linkedin.com/jobs/view/seo-role-9999999/\'>'
        '<span class="sr-only">SEO Role</span></a></div></li>'
        '<li><div class="base-search-card"><a href="https://notlinkedin.com/jobs/view/x-1234567/">'
        '<span class="sr-only">Evil</span></a></div></li>'
    )
    items = disc.parse_linkedin_html(body)
    titles = {i["title"]: i for i in items}
    assert titles["Data Analyst"]["job_id"] == "4312345678"
    assert titles["SEO Role"]["job_id"] == "9999999"
    assert "Evil" not in titles


def test_linkedin_pagination_uses_raw_card_count(monkeypatch):
    page1 = (
        '<li><div class="base-search-card"><a href="https://www.linkedin.com/jobs/view/a-1111111/">'
        '<span class="sr-only">One</span></a></div></li>'
        '<li><div class="base-search-card"><a href="https://www.linkedin.com/jobs/view/b-2222222/">'
        '<span class="sr-only">Two</span></a></div></li>'
        '<li><div class="base-search-card"><a href="https://www.linkedin.com/jobs/view/c-3333333/"></a></div></li>'
    )
    page2 = ('<li><div class="base-search-card"><a href="https://www.linkedin.com/jobs/view/d-4444444/">'
             '<span class="sr-only">Four</span></a></div></li>')
    calls = []

    class Resp:
        status_code = 200
        def __init__(self, text):
            self.text = text

    def fake_get(url, params=None, **kw):
        calls.append(dict(params or {}))
        return Resp(page1 if len(calls) == 1 else page2)

    monkeypatch.setattr(disc, "_get", fake_get)
    monkeypatch.setattr(disc.time, "sleep", lambda s: None)
    items = disc.fetch_linkedin("seo", "Indonesia", 2, delay=0)
    assert [i["job_id"] for i in items] == ["1111111", "2222222", "4444444"]
    assert calls[1]["start"] == 3   # 3 kartu mentah (satu tanpa judul ikut dihitung)


def test_karirhub_and_himalayas_parsers():
    kar = disc.parse_karirhub_payload({"data": [
        {"job_id": "k1", "title": "Admin", "company_name": "PT A",
         "platform_link": "https://glints.com/x", "published_at": 1798481303,
         "show_salary": True, "min_salary_amount": 4000000, "max_salary_amount": 5000000,
         "skills": ["Excel", "Admin"]},
        {"job_id": "", "title": "Broken"},
    ]})
    assert len(kar) == 1
    k = kar[0]
    assert k["portal"] == "karirhub" and k["job_id"] == "k1"
    assert k["salary"] == "IDR 4000000-5000000"
    from datetime import datetime as _dt
    assert k["posted"] == _dt.fromtimestamp(1798481303, timezone.utc).strftime("%Y-%m-%d")
    assert "Excel" in k["snippet"] and k["url"] == "https://glints.com/x"

    him = disc.parse_himalayas_payload({"jobs": [
        {"guid": "https://himalayas.app/companies/x/jobs/seo-role", "title": "SEO Role",
         "companyName": "X", "applicationLink": "https://himalayas.app/jobs/seo-role?utm=api",
         "pubDate": 1798184772, "locationRestrictions": ["Indonesia"],
         "minSalary": 1000, "maxSalary": 2000, "currency": "USD", "salaryPeriod": "annual",
         "description": "<p>Need <b>SEO</b> skills</p>"},
    ]})
    assert len(him) == 1
    h = him[0]
    assert h["portal"] == "himalayas" and h["job_id"] == "seo-role"
    assert h["url"] == "https://himalayas.app/jobs/seo-role?utm=api"
    assert h["salary"] == "USD 1000-2000/annual"
    assert "<p>" not in h["description"] and "SEO" in h["description"]
    assert "karirhub" in disc.FETCHERS and "himalayas" in disc.FETCHERS
    assert disc.parse_karirhub_payload({}) == []
    assert disc.parse_himalayas_payload({"jobs": None}) == []


def test_upsert_stores_description(tmp_path):
    conn = core.connect(tmp_path / "jobs.db")
    job = {"portal": "himalayas", "job_id": "1", "title": "SEO", "company": "X",
           "location": "Remote", "url": "https://x/1", "salary": "", "posted": "",
           "keyword": "seo", "snippet": "short", "description": "long description here"}
    assert disc.upsert(conn, job) == "new"
    conn.commit()
    row = conn.execute("SELECT description, snippet FROM jobs WHERE job_id='1'").fetchone()
    assert row["description"] == "long description here"
    # update tanpa description tidak menghapus deskripsi lama
    disc.upsert(conn, dict(job, description="", title="SEO 2"))
    conn.commit()
    row2 = conn.execute("SELECT title, description FROM jobs WHERE job_id='1'").fetchone()
    assert row2["title"] == "SEO 2" and row2["description"] == "long description here"


# ------------------------------------------------------------------ coverletter
def test_coverletter_stopwords_and_short_continuation():
    kws = cl.keywords("Pengalaman experience skills SQL SEO di bidang data")
    assert "pengalaman" not in kws and "experience" not in kws and "skills" not in kws
    assert "sql" in kws and "seo" in kws

    cv = (
        "EXPERIENCE\n"
        "2022 - 2024\n"
        "Company A\n"
        "- Meningkatkan konversi penjualan lewat optimasi halaman produk dan kampanye email\n"
        "dalam 3 bulan.\n"
        "SKILLS\n"
        "SEO | SQL | Excel\n"
    )
    bl = cl.bullets(cv)
    assert len(bl) == 1
    assert "dalam 3 bulan." in bl[0]
    assert "SKILLS" not in bl[0]


def test_coverletter_dates_indonesian_and_parentheses():
    assert cl.DATE_RE.search("Januari 2020 - Sekarang")
    assert cl.DATE_RE.search("(2022-2024)")
    assert cl.DATE_RE.search("01/2020 - present")
    assert cl.DATE_RE.search("2022 to 2024")


def test_compose_language_id_and_en():
    profile = {"nama": "Budi", "email": "b@x.id", "telepon": "+62",
               "tahun_pengalaman": 2, "cover_letter_language": "en"}
    job = {"title": "SEO Specialist", "company": "PT A"}
    en = cl.compose(profile, job, "SEO", ["Meningkatkan trafik 120%."])
    assert "Subject: Application for SEO Specialist" in en
    assert "Dear PT A Hiring Team," in en
    assert "Sincerely," in en
    assert "Kepada Tim" not in en

    profile_id = dict(profile, cover_letter_language="id")
    ind = cl.compose(profile_id, job, "SEO", ["Meningkatkan trafik 120%."])
    assert "Kepada Tim Rekrutmen PT A," in ind
    assert "Perihal:" in ind

    # --lang override menang atas profile
    ind2 = cl.compose(profile, job, "SEO", [], lang="id")
    assert "Kepada Tim Rekrutmen" in ind2
    # profil tanpa nama / tahun kosong tidak crash
    en2 = cl.compose({}, {"title": "Role", "company": None}, "SEO", [], lang="en")
    assert "Dear your company Hiring Team," in en2
    assert " tahun " not in en2 and "i am ," not in en2.lower()
    assert cl.resolve_language(None, None) == "id"
    assert cl.resolve_language({"cover_letter_language": "EN"}) == "en"
