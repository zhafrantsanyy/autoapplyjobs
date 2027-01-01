"""Tes komprehensif untuk seluruh fitur baru AutoApply:
- Company blacklist, cooldown, deduplikasi lintas portal, filter work mode & tipe kerja
- Glints discovery, portal adapters (Glints/Dealls/Kalibrr), ATS eksternal autofill
- Multi-provider AI & Ollama lokal, Tailored CV anti-halusinasi, Interview Prep brief
- Mini-CRM stages, catatan/jadwal/.ics, Kanban, & Email Sync read-only
- Multi-channel notify (Telegram/Discord/SMTP), alert real-time, Telegram 2-arah
- Rule tester, Housekeeping, Backup/Restore ZIP, & HTTP endpoint dashboard
"""
from __future__ import annotations

import http.client
import io
import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

from test_dashboard import add_app, add_job, conn, home  # noqa: F401

import ai
import apply_portal
import ats_autofill
import core
import dash_data as data
import dash_runner
import dash_settings as settings
import dashboard
import discover
import email_sync
import interview_prep
import notify
import outcomes
import score
import tailor
import telegram_bot


# ------------------------------------------------------------------ 1. Filter & Anti-Lamar Ganda
def test_company_blacklist_and_normalization():
    assert core.normalize_company("PT Maju Jaya Tbk.") == "maju jaya"
    assert core.normalize_company("Maju Jaya Indonesia, Inc.") == "maju jaya"
    profile = {"exclude_companies": ["PT Maju Jaya", "Agensi X"]}
    assert core.company_blocked("Maju Jaya Group", profile) == "PT Maju Jaya"
    assert core.company_blocked("PT Berkah Abadi", profile) is None

    s, reason, skip = score.score_job(
        {"title": "SEO Specialist", "company": "PT Maju Jaya Tbk", "description": "SEO"},
        {"target_roles": ["seo specialist"], "skills": ["seo"], "exclude_companies": ["Maju Jaya"]},
    )
    assert skip is True and s == 0.0 and "perusahaan diblokir" in reason


def test_work_mode_and_employment_type_filters():
    base_profile = {"target_roles": ["data analyst"], "skills": ["sql"], "lokasi_diterima": ["jakarta"]}
    job_onsite = {
        "title": "Data Analyst (Contract)",
        "company": "PT Contoh",
        "location": "Jakarta - Onsite",
        "description": "Work from office full time SQL contract role",
    }
    assert score.detect_work_mode(job_onsite) == "onsite"
    assert score.detect_employment_type(job_onsite) == "contract"

    # hanya mau remote → onsite di-skip
    _, reason, skip = score.score_job(job_onsite, {**base_profile, "work_modes": ["remote"]})
    assert skip is True and "mode kerja" in reason

    # hanya mau full-time → contract di-skip
    _, reason2, skip2 = score.score_job(job_onsite, {**base_profile, "employment_types": ["full-time"]})
    assert skip2 is True and "tipe kerja" in reason2

    # cocok keduanya → lolos
    sc, _, skip3 = score.score_job(
        job_onsite, {**base_profile, "work_modes": ["onsite", "hybrid"], "employment_types": ["contract"]},
    )
    assert skip3 is False and sc > 0


def test_cross_portal_dedup_and_company_cooldown(conn):  # noqa: F811
    add_job(conn, "js-1", portal="jobstreet", company="PT Maju Jaya Tbk", title="Backend Engineer")
    add_app(conn, "js-1", "submitted", portal="jobstreet")
    add_job(conn, "li-1", portal="linkedin", company="Maju Jaya Indonesia", title="Backend Engineer")
    add_job(conn, "li-2", portal="linkedin", company="Maju Jaya Group", title="Frontend Engineer")

    dup = core.find_cross_portal_duplicate(conn, "linkedin", "li-1", "Maju Jaya Indonesia", "Backend Engineer")
    assert dup is not None and dup["portal"] == "jobstreet" and dup["job_id"] == "js-1"
    # beda judul bukan duplikat lintas portal
    assert core.find_cross_portal_duplicate(conn, "linkedin", "li-2", "Maju Jaya Group", "Frontend Engineer") is None

    # tapi masuk company cooldown bila diaktifkan
    assert core.company_in_cooldown(conn, "Maju Jaya Group", {"company_cooldown_days": 0}) is None
    cd = core.company_in_cooldown(conn, "Maju Jaya Group", {"company_cooldown_days": 30, "max_per_company": 1},
                                  "linkedin", "li-2")
    assert cd is not None and "cooldown" in cd
    # bila max_per_company=2, baru 1 lamaran → belum cooldown
    assert core.company_in_cooldown(conn, "Maju Jaya Group", {"company_cooldown_days": 30, "max_per_company": 2},
                                    "linkedin", "li-2") is None


# ------------------------------------------------------------------ 2. Glints, Portal Adapters, & ATS Autofill
def test_glints_payload_parser():
    payload = {
        "data": {
            "searchJobsV3": {
                "hasMore": False,
                "jobsInPage": [
                    {
                        "id": "gl-901",
                        "title": "Python Developer",
                        "workArrangementOption": "REMOTE",
                        "type": "FULL_TIME",
                        "updatedAt": "2027-01-01T08:00:00Z",
                        "company": {"name": "PT Nusantara Tech"},
                        "city": {"name": "Jakarta"},
                        "country": {"name": "Indonesia"},
                        "salaries": [{"minAmount": 12000000, "maxAmount": 18000000, "CurrencyCode": "IDR"}],
                        "skills": [{"skill": {"name": "Python"}}, {"skill": {"name": "SQL"}}],
                    }
                ],
            }
        }
    }
    rows = discover.parse_glints_payload(payload, keyword="python")
    assert len(rows) == 1
    assert rows[0]["portal"] == "glints"
    assert rows[0]["job_id"] == "gl-901"
    assert "Remote" in rows[0]["location"]
    assert "IDR 12000000-18000000" in rows[0]["salary"]
    assert "Python" in rows[0]["snippet"]
    assert "glints" in discover.FETCHERS


def test_apply_portal_helpers(conn):  # noqa: F811
    assert apply_portal.needs_login("glints", "https://glints.com/id/login", "") is True
    assert apply_portal.needs_login("dealls", "https://dealls.com/loker/abc", "Apply Now") is False
    add_job(conn, "g1", portal="glints", score=80)
    cands = apply_portal.queue_candidates(conn, "glints", limit=5, min_score=50)
    assert [c["job_id"] for c in cands] == ["g1"]


def test_ats_autofill_detection_and_field_mapping(home):  # noqa: F811
    assert ats_autofill.detect_ats("https://boards.greenhouse.io/acme/jobs/123") == "greenhouse"
    assert ats_autofill.detect_ats("https://jobs.lever.co/acme/abc") == "lever"
    assert ats_autofill.detect_ats("https://acme.wd5.myworkdayjobs.com/en-US/jobs") == "workday"
    assert ats_autofill.detect_ats("https://jobs.ashbyhq.com/acme/123") == "ashby"
    assert ats_autofill.detect_ats("https://docs.google.com/forms/d/e/abc/viewform") == "google_forms"
    assert ats_autofill.detect_ats("https://careers.company.id/apply") == "generic"

    profile = {"nama": "Budi Santoso", "email": "budi@mail.id", "telepon": "+62 812 3456 7890"}
    screen = core.load_screen()
    vals = ats_autofill.build_field_values(profile, screen, "Surat lamaran saya.")
    assert vals["first_name"] == "Budi" and vals["last_name"] == "Santoso"
    assert ats_autofill.match_standard_value("First Name", "first_name", "text", vals, screen) == ("Budi", "profile:first_name")
    assert ats_autofill.match_standard_value("Email Address", "email", "email", vals, screen) == ("budi@mail.id", "profile:email")
    # topik terblokir (KTP/agama) wajib ditolak
    assert ats_autofill.match_standard_value("Nomor KTP Anda", "ktp", "text", vals, screen) == ("", "blocked")


# ------------------------------------------------------------------ 3. Multi-Provider AI (Ollama), Tailored CV, Prep
def test_ollama_local_provider_no_api_key_required(home, conn, monkeypatch):  # noqa: F811
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, dict(self.headers), body))
            resp = json.dumps({
                "id": "1",
                "choices": [{"message": {"content": json.dumps({"skor": 82, "alasan": "Cocok sekali", "kurang": []})},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 40},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

        def log_message(self, *_a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_port}"
        settings.save_ai({
            "ai_model": "ollama/local", "ai_fallback": "", "ai_daily_limit": "10",
            "ai_review": True, "ai_letters": False,
            "ai_ollama_url": url, "ai_ollama_model": "qwen2.5",
        })
        cfg = core.load_config()
        assert ai.ready(cfg) is True
        res = ai.review(conn, ai.options(cfg), {"nama": "Budi", "skills": ["python"]}, "CV Python",
                        {"title": "Python Dev", "company": "PT X", "description": "Python SQL"})
        assert res["score"] == 82
        assert calls and calls[0][2]["model"] == "qwen2.5"
        assert "Authorization" not in calls[0][1]
    finally:
        srv.shutdown()
        srv.server_close()


def test_tailored_cv_reorders_without_hallucination(home, conn, monkeypatch):  # noqa: F811
    monkeypatch.setattr(core, "TAILORED_DIR", home / "out" / "tailored")
    cv_text = (
        "BUDI SANTOSO\n"
        "- Mengelola administrasi gudang harian selama 1 tahun\n"
        "- Membangun pipeline ETL menggunakan Python dan SQL untuk laporan mingguan\n"
        "- Membuat dashboard analitik dengan Excel dan Power BI\n"
    )
    conn.execute("INSERT INTO cvs (cv_key, path, text) VALUES ('cv.pdf', 'cv/cv.pdf', ?)", (cv_text,))
    add_job(conn, "10", title="Data Engineer", company="PT Data",
            description="Dicari engineer dengan pengalaman Python, SQL, dan ETL pipeline.")
    res = tailor.export_tailored_cv(conn, "jobstreet", "10", profile={"nama": "Budi", "skills": ["python", "sql"]})
    assert res["verified"] is True
    assert "python" in res["matched_skills"] and "sql" in res["matched_skills"]
    # bullet paling relevan (Python & SQL) harus muncul di urutan pertama
    assert "Python dan SQL" in res["highlighted_bullets"][0]
    assert (home / "out" / "tailored" / "jobstreet-10.md").is_file()
    assert (home / "out" / "tailored" / "jobstreet-10.docx").is_file()


def test_interview_prep_generates_brief(home, conn, monkeypatch):  # noqa: F811
    monkeypatch.setattr(core, "BRIEF_DIR", home / "out" / "briefs")
    conn.execute("INSERT INTO cvs (cv_key, path, text) VALUES ('cv.pdf', 'cv/cv.pdf', '- Mahir Python dan SQL')")
    add_job(conn, "20", title="Data Analyst", company="PT Analitik",
            description="Butuh Python, SQL, dan Tableau untuk reporting.")
    res = interview_prep.generate_prep(conn, "jobstreet", "20", use_ai=False)
    assert "Persiapan Wawancara — Data Analyst" in res["markdown"]
    assert "tableau" in res["missing"]
    assert (home / "out" / "briefs" / "jobstreet-20-prep.md").is_file()


# ------------------------------------------------------------------ 4. CRM, Kanban, ICS, & Email Sync
def test_crm_stages_kanban_and_ics_export(conn):  # noqa: F811
    add_job(conn, "c1", status="applied", title="Backend Dev", company="PT Alpha")
    add_app(conn, "c1", "submitted")
    add_job(conn, "c2", status="applied", title="QA Engineer", company="PT Beta")
    add_app(conn, "c2", "submitted")

    crm = data.save_crm(conn, "jobstreet", "c1", {
        "stage": "hr_interview",
        "recruiter": "Ani HR (ani@alpha.id)",
        "interview_at_sched": "2027-01-15T10:00",
        "salary_offered": "Rp 14.000.000",
        "notes": "Siapkan portofolio API",
    })
    assert crm["stage"] == "hr_interview" and crm["recruiter"] == "Ani HR (ani@alpha.id)"

    fname, ics = data.interview_ics(conn, "jobstreet", "c1")
    assert fname.endswith(".ics")
    assert "BEGIN:VCALENDAR" in ics and "Wawancara: Backend Dev" in ics and "DTSTART:20270115T030000Z" in ics

    kb = data.kanban_data(conn)
    by_col = {c["id"]: len(c["items"]) for c in kb["columns"]}
    assert by_col["interview"] == 1 and by_col["sent"] == 1


def test_email_sync_classification_and_suggestions(conn):  # noqa: F811
    assert email_sync.classify_email("Undangan Wawancara Kerja", "Link Zoom besok jam 10") == "interview"
    assert email_sync.classify_email("Update lamaran Anda", "Mohon maaf kami belum dapat melanjutkan") == "rejected"
    assert email_sync.classify_email("Offering Letter", "We are pleased to offer you the position") == "offer"
    assert email_sync.classify_email("Lamaran Diterima", "Terima kasih telah melamar") == "confirmed"

    add_job(conn, "e1", company="PT Maju Jaya", title="Data Analyst")
    add_app(conn, "e1", "submit_unconfirmed")
    add_job(conn, "e2", status="applied", company="PT Sinar Baru", title="SEO Specialist")
    add_app(conn, "e2", "submitted")

    res = email_sync.ingest_messages(conn, [
        {"id": "m1", "sender": "hr@majujaya.co.id", "subject": "Terima kasih telah melamar Data Analyst",
         "body": "Lamaran Anda telah kami terima di PT Maju Jaya."},
        {"id": "m2", "sender": "talent@sinarbaru.id", "subject": "Undangan Wawancara SEO Specialist",
         "body": "Halo, PT Sinar Baru mengundang wawancara via Google Meet."},
    ])
    assert res["added"] == 2
    sugs = email_sync.list_suggestions(conn)
    assert len(sugs) == 2

    # terapkan konfirmasi → submit_unconfirmed naik jadi submitted
    s_conf = next(s for s in sugs if s["job_id"] == "e1")
    email_sync.apply_suggestion(conn, s_conf["id"], accept=True)
    assert core.has_submitted(conn, "jobstreet", "e1") is True

    # terapkan undangan wawancara → tahap jadi interview
    s_int = next(s for s in sugs if s["job_id"] == "e2")
    email_sync.apply_suggestion(conn, s_int["id"], accept=True)
    assert outcomes.get_crm(conn, "jobstreet", "e2")["stage"] == "interview"
    assert email_sync.list_suggestions(conn) == []


# ------------------------------------------------------------------ 5. Multi-Channel Notify & 2-Way Telegram Bot
def test_notify_secrets_discord_and_alert_cooldown(home, monkeypatch):  # noqa: F811
    posted = []

    class FakeResp:
        status_code = 200

        def json(self):
            return {"ok": True}

    def fake_post(url, json=None, timeout=10):
        posted.append((url, json))
        return FakeResp()

    monkeypatch.setattr(notify.requests, "post", fake_post)
    monkeypatch.setattr(notify, "_LAST_ALERT", {})
    monkeypatch.setattr(notify.time, "monotonic", lambda: 30.0)      # komputer baru menyala 30 detik
    notify.save_secrets({
        "telegram_bot_token": "123:tok", "telegram_chat_id": "999",
        "discord_webhook_url": "https://discord.com/api/webhooks/1/abc",
    })
    cfg = {"notify_telegram_enabled": True, "notify_discord_enabled": True, "notify_alerts": True}
    r1 = notify.send_alert("captcha", "Kena Cloudflare", cfg=cfg)
    assert r1["telegram"] is True and r1["discord"] is True
    # alert identik dalam masa cooldown tidak spam
    r2 = notify.send_alert("captcha", "Kena Cloudflare", cfg=cfg)
    assert r2["telegram"] is None and len(posted) == 2


def test_telegram_bot_two_way_commands_and_auth(home, conn):  # noqa: F811
    add_job(conn, "li-99", portal="linkedin", title="Product Analyst", company="PT Karya", score=88)
    add_app(conn, "li-99", "queued", portal="linkedin")
    (home / "out" / "questions.jsonl").write_text(
        json.dumps({"q": "Bersedia bekerja dengan Docker?", "status": "unresolved", "ts": "2027-01-01T00:00:00Z"}),
        encoding="utf-8",
    )
    sent: list[tuple[str, dict | None]] = []
    telegram_bot._LISTED.clear()

    def send(text, markup=None):
        sent.append((text, markup))

    # chat_id asing harus ditolak diam-diam
    assert telegram_bot.handle_update({"message": {"chat": {"id": 111}, "text": "/status"}}, "999", send_fn=send) == ""
    assert not sent

    # /status & /queue
    st = telegram_bot.handle_update({"message": {"chat": {"id": 999}, "from": {"id": 999}, "text": "/status"}}, "999", send_fn=send)
    assert "Kuota 24 jam" in st
    q_reply = telegram_bot.handle_update({"message": {"chat": {"id": 999}, "from": {"id": 999}, "text": "/queue"}}, "999", send_fn=send)
    assert "Product Analyst" in q_reply
    assert sent[-1][1]["inline_keyboard"][0][0]["callback_data"] == "approve:li-99"

    # nomor baru berlaku setelah daftarnya dikirim
    assert "/questions" in telegram_bot.handle_update(
        {"message": {"chat": {"id": 999}, "from": {"id": 999}, "text": "/jawab 1 Yes"}}, "999", send_fn=send)
    telegram_bot.handle_update({"message": {"chat": {"id": 999}, "from": {"id": 999}, "text": "/questions"}}, "999", send_fn=send)
    # /jawab 1 Yes → menambah aturan ke screening.yaml
    ans = telegram_bot.handle_update({"message": {"chat": {"id": 999}, "from": {"id": 999}, "text": "/jawab 1 Yes"}}, "999", send_fn=send)
    assert "Aturan disimpan" in ans

    # callback archive:li-99 → mengarsipkan lowongan
    cb = telegram_bot.handle_update(
        {"callback_query": {"id": "cb1", "from": {"id": 999}, "message": {"chat": {"id": 999}}, "data": "archive:li-99"}},
        "999", send_fn=send,
    )
    assert "dilewati" in cb.lower()


# ------------------------------------------------------------------ 6. Rule Tester, Backup/Restore, & HTTP API
def test_rule_tester_and_backup_restore_zip(home, conn):  # noqa: F811
    settings.save_screening({"expected_salary": "9000000"})
    res_ok = settings.test_screening_rule("What is your expected monthly salary?")
    assert res_ok["status"] == "matched" and "9.000.000" in res_ok["answer"]
    res_blk = settings.test_screening_rule("Apa agama kamu?")
    assert res_blk["status"] == "blocked"
    res_un = settings.test_screening_rule("Pertanyaan super aneh xyz 999?")
    assert res_un["status"] == "unresolved"

    # backup + restore roundtrip + tolak path traversal
    (home / "cv").mkdir(exist_ok=True)
    (home / "cv" / "my-cv.txt").write_text("Python SQL", encoding="utf-8")
    raw_zip = settings.create_backup_zip()
    # suntikkan file berbahaya ke salinan ZIP
    buf = io.BytesIO(raw_zip)
    with zipfile.ZipFile(buf, "a") as zf:
        zf.writestr("../evil.txt", "bad")
    settings.save_profile({"nama": "Nama Sementara"})
    restored = settings.restore_backup_zip(buf.getvalue())
    assert "profile.yaml" in restored["restored"] and "cv/my-cv.txt" in restored["restored"]
    assert not (home.parent / "evil.txt").exists()


def test_dashboard_new_http_endpoints(home, conn):  # noqa: F811
    add_job(conn, "h1", status="applied", title="Engineer", company="PT HTTP")
    add_app(conn, "h1", "submitted")
    srv = dashboard.Server(0)
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    try:
        def req(method, path, body=None, token=srv.token):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
            hdrs = {"Host": f"127.0.0.1:{srv.server_port}"}
            if token is not None:
                hdrs["X-Dash-Token"] = token
            payload = json.dumps(body).encode() if isinstance(body, dict) else body
            c.request(method, path, body=payload, headers=hdrs)
            r = c.getresponse()
            raw = r.read()
            c.close()
            return r.status, raw

        # CSRF protection tetap ketat
        st_no_tok, _ = req("POST", "/api/screening/test", {"question": "salary"}, token="")
        assert st_no_tok == 403

        st, raw = req("POST", "/api/screening/test", {"question": "Apa agama kamu?"})
        assert st == 200 and json.loads(raw)["status"] == "blocked"

        st, raw = req("POST", "/api/crm", {"portal": "jobstreet", "job_id": "h1", "stage": "interview",
                                           "interview_at_sched": "2027-02-01T09:30", "notes": "Tes HTTP"})
        assert st == 200 and json.loads(raw)["crm"]["stage"] == "interview"

        st, raw = req("GET", "/api/kanban")
        assert st == 200 and any(c["id"] == "interview" and len(c["items"]) == 1 for c in json.loads(raw)["columns"])

        st, raw = req("GET", "/api/ics?portal=jobstreet&id=h1")
        assert st == 200 and b"BEGIN:VCALENDAR" in raw

        st, raw = req("POST", "/api/prep", {"portal": "jobstreet", "job_id": "h1"})
        assert st == 200 and "Persiapan Wawancara" in json.loads(raw)["markdown"]

        st, raw = req("POST", "/api/settings/tools", {
            "notify_telegram_enabled": True, "housekeeping_archive_days": "30", "housekeeping_prune_days": "14",
        })
        assert st == 200

        st, raw = req("POST", "/api/housekeeping/run", {"archive_days": 30, "prune_days": 14})
        assert st == 200 and "archived" in json.loads(raw)

        st, raw = req("POST", "/api/backup", {})
        assert st == 200 and raw[:2] == b"PK"

        # pastikan dash_runner.plan mendukung semua aksi baru
        for action, jid in (("ats_autofill", "linkedin:1"), ("portal_prepare", "glints:1"),
                            ("portal_queue", "glints"), ("email_sync", ""), ("housekeeping", "")):
            title, steps = dash_runner.plan(action, {}, jid)
            assert title and steps
    finally:
        srv.shutdown()
        srv.server_close()
