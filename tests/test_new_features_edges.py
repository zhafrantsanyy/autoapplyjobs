"""Tes regresi fitur lanjutan: kasus tepi yang merusak data, salah isi, atau salah catat."""
from __future__ import annotations

import email
import io
import json
import sqlite3
import zipfile

import pytest
from test_browser_flow import browser, open_page  # noqa: F401
from test_dashboard import add_app, add_job, conn, home  # noqa: F401

import ai
import apply_portal
import ats_autofill
import core
import dash_data as data
import dash_runner
import dash_settings as settings
import discover
import email_sync
import outcomes
import score
import tailor
import telegram_bot

PROFILE = {"nama": "Budi Santoso", "email": "budi@mail.id", "telepon": "+62 812 3456 7890"}
SCREEN = {"rules": [{"match": "linkedin url", "value": "https://linkedin.com/in/budi"},
                    {"match": "current company", "value": "PT Lama"},
                    {"match": "how many years", "value": "3"}],
          "blocked_topics": [r"\bktp\b", "agama"]}


# ------------------------------------------------------------------ perusahaan
def test_generic_company_names_are_not_shortened():
    blocked = {"exclude_companies": ["Bank Indonesia"]}
    assert core.company_blocked("PT Bank Indonesia (Persero)", blocked) == "Bank Indonesia"
    assert core.company_blocked("PT Bank Central Asia Tbk", blocked) is None
    assert core.normalize_company("Bank Indonesia") != core.normalize_company("PT Bank Group")
    assert core.normalize_company("Shopee Indonesia") == core.normalize_company("PT Shopee")
    assert core.company_blocked("Shopee", {"exclude_companies": ["PT Shopee Indonesia"]})


def test_anonymous_employers_are_not_the_same_company(conn):  # noqa: F811
    add_job(conn, "a", company="Private Advertiser", title="Admin")
    add_app(conn, "a", "submitted")
    assert core.find_cross_portal_duplicate(conn, "linkedin", "b", "Private Advertiser", "Admin") is None
    assert core.company_in_cooldown(conn, "Private Advertiser", {"company_cooldown_days": 30}) is None


def test_only_permanent_reasons_are_recorded(conn):  # noqa: F811
    cfg = {"company_cooldown_days": 30}
    args = ("linkedin", "l1", "PT Maju Jaya", "Admin", {}, cfg)
    add_job(conn, "j1", title="Kasir")
    add_app(conn, "j1", "submitted")
    reason, permanent = core.company_skip_reason(conn, *args)
    assert "cooldown" in reason and not permanent
    add_job(conn, "j2", title="Admin")
    add_app(conn, "j2", "queued")
    reason, permanent = core.company_skip_reason(conn, *args)
    assert "jobstreet:j2" in reason and not permanent          # antrean bisa dibatalkan
    add_app(conn, "j2", "submitted")
    assert core.company_skip_reason(conn, *args)[1] is True


@pytest.mark.parametrize("job,expected", [
    ({"title": "Contract Manager"}, ""),
    ({"title": "Admin", "description": "Full-time. Membimbing intern dan negosiasi contract vendor."}, ""),
    ({"title": "Admin", "description": "Posisi full-time"}, "full-time"),
    ({"title": "Data Analyst (Contract)"}, "contract"),
])
def test_ambiguous_employment_type_is_not_a_reason_to_skip(job, expected):
    assert score.detect_employment_type(job) == expected


def test_remote_sensing_is_not_remote_work():
    assert score.detect_work_mode({"title": "Remote Sensing Analyst", "location": "Bogor"}) == ""


# ------------------------------------------------------------------ CRM & email
def test_late_reply_does_not_erase_interview(conn):  # noqa: F811
    add_job(conn, "1", status="applied")
    add_app(conn, "1", "submitted")
    outcomes.set_stage(conn, "jobstreet", "1", "hr_interview")
    assert outcomes.advance_stage(conn, "jobstreet", "1", "replied") is False
    assert outcomes.advance_stage(conn, "jobstreet", "1", "interview") is False
    assert outcomes.get_crm(conn, "jobstreet", "1")["stage"] == "hr_interview"
    outcomes.set_stage(conn, "jobstreet", "1", "ghosted")
    assert outcomes.advance_stage(conn, "jobstreet", "1", "offer") is True
    assert outcomes.get_crm(conn, "jobstreet", "1")["stage"] == "offer"


def test_ghosted_is_not_an_answer(conn):  # noqa: F811
    add_job(conn, "1", status="applied")
    add_app(conn, "1", "submitted")
    outcomes.set_stage(conn, "jobstreet", "1", "ghosted")
    assert outcomes.stats(conn)["portal"][0]["answered"] == 0


@pytest.mark.parametrize("subject,body,expected", [
    ("Application received", "Thank you for applying. If shortlisted, we will contact you for an interview.", "confirmed"),
    ("Undangan", "Kami mengundang Anda untuk mengikuti sesi wawancara besok", "interview"),
    ("Undangan Psikotes", "Silakan ikuti tes online", "test"),
    ("Lamaran Anda", "Mohon maaf atas keterlambatan kabar. Lamaran Anda lolos, kami undang wawancara.", "interview"),
    ("Job alert: PT Maju Jaya is hiring", "10 lowongan baru", ""),
    ("Update", "Unfortunately we will not move forward", "rejected"),
])
def test_email_classification(subject, body, expected):
    assert email_sync.classify_email(subject, body) == expected


def test_html_only_and_odd_charset_email_is_readable():
    raw = (b"Subject: =?utf-8?q?Undang?= =?utf-8?q?an?=\r\nMIME-Version: 1.0\r\n"
           b"Content-Type: multipart/mixed; boundary=x\r\n\r\n--x\r\n"
           b"Content-Type: text/html; charset=unknown-8bit\r\n\r\n"
           b"<style>p{color:red}</style><p>Halo <b>Budi</b></p>\r\n--x--\r\n")
    msg = email.message_from_bytes(raw)
    assert email_sync._extract_body(msg) == "Halo Budi"
    assert email_sync._decode_mime(msg["Subject"]) == "Undangan"
    nested = {"mimeType": "multipart/mixed", "parts": [{"mimeType": "multipart/alternative", "parts": [
        {"mimeType": "text/plain", "body": {"data": "SGFsbyBCdWRp"}}]}]}
    assert email_sync._gmail_body(nested) == "Halo Budi"


def test_email_suggestion_keeps_sent_date_and_runs_once(conn):  # noqa: F811
    add_job(conn, "1")
    add_app(conn, "1", "submit_unconfirmed", evidence="shot.png")
    conn.execute("UPDATE applications SET applied_at='2026-12-20T01:00:00+00:00'")
    mail = {"sender": "hr@majujaya.co.id", "subject": "Undangan wawancara SEO Specialist", "body": "PT Maju Jaya"}
    res = email_sync.ingest_messages(conn, [
        {**mail, "id": "lama", "received_at": "Sat, 19 Dec 2026 10:00:00 +0700"},       # sebelum melamar
        {**mail, "id": "baru", "received_at": "Mon, 21 Dec 2026 10:00:00 +0700"}])
    assert res["added"] == 1
    sid = email_sync.list_suggestions(conn)[0]["id"]
    email_sync.apply_suggestion(conn, sid)
    row = conn.execute("SELECT * FROM applications").fetchone()
    assert (row["result"], row["applied_at"][:10], row["evidence"]) == ("submitted", "2026-12-20", "shot.png")
    assert outcomes.get_crm(conn, "jobstreet", "1")["stage"] == "interview"
    with pytest.raises(data.ActionError, match="sudah diproses"):
        data.handle_email_suggestion(conn, sid, True)


def test_wrong_imap_password_is_explained(conn, monkeypatch):  # noqa: F811
    def refuse(*_a, **_k):
        raise email_sync.imaplib.IMAP4.error("AUTHENTICATIONFAILED")

    monkeypatch.setattr(email_sync, "fetch_imap_messages", refuse)
    with pytest.raises(ValueError, match="App Password"):
        email_sync.scan_inbox(conn, {})


def test_ics_lines_are_folded():
    ics = outcomes.build_ics({"title": "Analis", "portal": "x", "job_id": "1"},
                             {"interview_at_sched": "2027-01-15T10:00", "notes": "é" * 200 + "\r\nEND:VEVENT"})
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))
    assert ics.count("\r\nEND:VEVENT\r\n") == 1


# ------------------------------------------------------------------ backup
def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_backup_includes_recent_rows_and_restores_over_open_database(conn, tmp_path):  # noqa: F811
    add_job(conn, "lama")           # conn tetap terbuka, jadi baris ini masih di jobs.db-wal
    raw = settings.create_backup_zip()
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        (tmp_path / "cek.db").write_bytes(zf.read("data/jobs.db"))
    db = sqlite3.connect(tmp_path / "cek.db")
    assert db.execute("SELECT job_id FROM jobs").fetchall() == [("lama",)]
    db.close()

    add_job(conn, "baru")
    settings.restore_backup_zip(raw)
    assert [r[0] for r in conn.execute("SELECT job_id FROM jobs")] == ["lama"]
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert list(core.DB.parent.glob("jobs.db.bak-*"))


@pytest.mark.parametrize("bad", [
    {"data/jobs.db": b"SQLite format 3\x00rusak"}, {"config.yaml": b"portals: [linkedin"}, {"config.yaml": b"\xff\xfe"}])
def test_broken_backup_changes_nothing(home, conn, bad):  # noqa: F811
    add_job(conn, "1")
    before = (home / "profile.yaml").read_bytes()
    with pytest.raises(settings.SettingsError):
        settings.restore_backup_zip(_zip({"profile.yaml": b"nama: Orang Lain\n", "cv/baru.pdf": b"x", **bad}))
    assert (home / "profile.yaml").read_bytes() == before
    assert not (home / "cv" / "baru.pdf").exists()
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


def test_restore_only_accepts_cv_files(home, conn):  # noqa: F811
    res = settings.restore_backup_zip(_zip({"cv/a.pdf": b"x", "cv/run.bat": b"x", "cv/../b.pdf": b"x", "cv/.c.pdf": b"x"}))
    assert res["restored"] == ["cv/a.pdf"]


# ------------------------------------------------------------------ jadwal, Telegram, AI, lain-lain
def test_enabled_maintenance_runs_with_the_pipeline():
    ids = [s.id for s in dash_runner.plan("full", {"email_sync_enabled": True, "housekeeping_prune_days": 14})[1]]
    assert ids[-2:] == ["email_sync", "housekeeping"]
    assert "email_sync" not in [s.id for s in dash_runner.plan("full", {})[1]]
    assert all(s.portal for s in dash_runner.plan("search", {"email_sync_enabled": True})[1][-1:])


def _msg(text, chat=9, user=9):
    return {"message": {"chat": {"id": chat}, "from": {"id": user}, "text": text}}


def test_telegram_group_members_cannot_command(home, conn):  # noqa: F811
    sent = []
    assert telegram_bot.handle_update(_msg("/status", chat=-100, user=5), "-100", send_fn=sent.append) == ""
    assert telegram_bot.handle_update(
        {"callback_query": {"id": "1", "from": {"id": 5}, "message": {"chat": {"id": -100}}, "data": "approve:1"}},
        "-100", send_fn=sent.append) == ""
    assert not sent


def test_telegram_answer_number_refers_to_the_list_that_was_sent(home, conn):  # noqa: F811
    def log(*questions):
        (home / "out" / "questions.jsonl").write_text("\n".join(
            json.dumps({"q": q, "status": "unresolved"}) for q, n in questions for _ in range(n)), encoding="utf-8")

    send = lambda *_a: None  # noqa: E731
    log(("Bersedia memakai Docker?", 2), ("Punya laptop sendiri?", 1))
    telegram_bot.handle_update(_msg("/questions"), "9", send_fn=send)
    log(("Bersedia memakai Docker?", 2), ("Punya laptop sendiri?", 5))        # urutannya sekarang terbalik
    assert "Docker" in telegram_bot.handle_update(_msg("/jawab 1 Yes"), "9", send_fn=send)
    assert "berubah" in telegram_bot.handle_update(_msg("/jawab 1 No"), "9", send_fn=send)


def test_telegram_waits_after_rejected_poll(home, monkeypatch):  # noqa: F811
    bot = telegram_bot.TelegramBot(None)
    waits = []
    monkeypatch.setattr(core, "load_config", lambda: {"telegram_bot_enabled": True})
    monkeypatch.setattr(telegram_bot.notify, "telegram_credentials", lambda: ("t", "9"))
    monkeypatch.setattr(telegram_bot.requests, "get", lambda *_a, **_k: type("R", (), {"status_code": 401})())
    monkeypatch.setattr(bot._stop, "wait", lambda s: (waits.append(s), bot._stop.set()))
    bot._loop()
    assert waits == [telegram_bot.RETRY_WAIT]


def test_openai_gets_the_limit_name_it_accepts(home, conn, monkeypatch):  # noqa: F811
    bodies = []
    monkeypatch.setattr(ai, "_post", lambda info, key, s, body: bodies.append(body) or {
        "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]})
    for model in ("openai/gpt-6-luna", "groq/openai/gpt-oss-120b"):
        ai._ask_openai(conn, "review", model, "k", "i", "c", "p", {}, "low", opt={})
    assert "max_completion_tokens" in bodies[0] and "max_tokens" not in bodies[0]
    assert "max_tokens" in bodies[1] and bodies[1]["model"] == "openai/gpt-oss-120b"


def test_glints_error_response_is_reported(monkeypatch, capsys):
    resp = type("R", (), {"status_code": 200, "json": lambda self: {"data": None, "errors": [{"message": "bad field"}]}})
    monkeypatch.setattr(discover.requests, "post", lambda *_a, **_k: resp())
    assert discover.fetch_glints("x", "Indonesia", 2, delay=0) == []
    assert "bad field" in capsys.readouterr().err


def test_wrapped_bullets_stay_whole_and_docx_keeps_history(home, conn, monkeypatch):  # noqa: F811
    docx = pytest.importorskip("docx")
    monkeypatch.setattr(core, "TAILORED_DIR", home / "out" / "tailored")
    cv = "PT Sinar, 2021-2024\n• Membangun pipeline ETL dengan Python untuk\n  laporan mingguan direksi\nPENDIDIKAN\nS1 Statistika\x0c"
    assert tailor.extract_bullets(cv) == ["Membangun pipeline ETL dengan Python untuk laporan mingguan direksi"]
    conn.execute("INSERT INTO cvs (cv_key, path, text) VALUES ('cv.pdf', 'x', ?)", (cv,))
    add_job(conn, "1", description="Python")
    res = tailor.export_tailored_cv(conn, "jobstreet", "1", profile={"nama": "Budi", "skills": ["python"]})
    text = "\n".join(p.text for p in docx.Document(res["docx_path"]).paragraphs)
    assert "PT Sinar, 2021-2024" in text and "S1 Statistika" in text


# ------------------------------------------------------------------ ATS
@pytest.mark.parametrize("url,ats", [
    ("https://clever.com/careers", "generic"), ("https://x.id/?ref=lever.co", "generic"),
    ("https://docs.google.com/spreadsheets/d/1", "generic"), ("https://job-boards.greenhouse.io/a", "greenhouse")])
def test_ats_is_detected_from_host(url, ats):
    assert ats_autofill.detect_ats(url) == ats


@pytest.mark.parametrize("label,name,kind,source", [
    ("Name *", "name", "text", "profile:full_name"),
    ("", "candidate[firstName]", "text", "profile:first_name"),
    ("Alamat surel", "email", "text", "profile:email"),
    ("Mobile", "", "text", "profile:phone"),
    ("Mobile development experience", "q1", "text", ""),
    ("Emergency contact phone", "phone2", "tel", ""),
    ("Referrer's email", "ref", "email", ""),
    ("Company name", "name", "text", ""),
    ("High school", "hs", "text", ""),
    ("How many years have you worked in mobile?", "q2", "text", "screening"),
    ("Nomor KTP", "x", "text", "blocked"),
])
def test_ats_field_matching(label, name, kind, source):
    values = ats_autofill.build_field_values(PROFILE, SCREEN, "Surat")
    assert ats_autofill.match_standard_value(label, name, kind, values, SCREEN)[1] == source


FORM = """
<form onsubmit="document.title='TERKIRIM'">
<label for=n>Full name*</label><input id=n required>
<label for=e>Email</label><input id=e type=email>
<input name=website style="position:absolute;left:-9999px">
<label for=f>Foto</label><input id=f type=file accept="image/*">
<label for=r>Resume</label><input id=r type=file>
<label for=s>Pendidikan</label><select id=s required><option value="">Pilih</option><option>S1</option></select>
<fieldset><legend>Bersedia WFO?</legend><label><input type=radio name=w required>Ya</label></fieldset>
<label for=k>Nomor KTP</label><input id=k>
<button>Submit</button></form>"""


def test_autofill_fills_embedded_form_and_never_submits(open_page, tmp_path):  # noqa: F811
    page = open_page({
        "https://karier.contoh.id/": "<iframe src='https://boards.greenhouse.io/embed' width=900 height=900></iframe>"
                                     "<iframe src='https://iklan.example/' width=300 height=300></iframe>",
        "https://boards.greenhouse.io/": FORM,
        "https://iklan.example/": "<label for=e>Email</label><input id=e type=email>"})
    page.goto("https://karier.contoh.id/")
    res = ats_autofill.autofill_page(page, PROFILE, SCREEN, tmp_path / "cv" / "cv-marketing.pdf", "")
    ats = next(f for f in page.frames if "greenhouse" in f.url)
    assert res["ats"] == "greenhouse" and res["uploaded_cv"]
    assert ats.input_value("#n") == "Budi Santoso" and ats.input_value("#e") == "budi@mail.id"
    assert ats.input_value("[name=website]") == "" and ats.input_value("#k") == ""
    assert ats.evaluate("[f.files.length, r.files.length]") == [0, 1]
    assert ats.title() != "TERKIRIM"
    assert next(f for f in page.frames if "iklan" in f.url).input_value("#e") == ""
    assert {"Pendidikan (pilih sendiri)", "Bersedia WFO? (pilih sendiri)", "Nomor KTP (blocked)"} <= set(res["unresolved"])


def test_external_form_is_opened_from_linkedin(open_page):  # noqa: F811
    page = open_page({
        "https://www.linkedin.com/": "<button onclick=\"document.title='SALAH'\">Easy Apply</button>"
                                     "<button onclick=\"window.open('https://jobs.lever.co/a')\">Apply</button>",
        "https://jobs.lever.co/": "<input name=email type=email>"})
    page.goto("https://www.linkedin.com/jobs/view/1/")
    tab = ats_autofill.open_external_form(page)
    assert tab is not None and ats_autofill.detect_ats(tab.url) == "lever"
    assert page.title() != "SALAH"


JOB = {"job_id": "1", "portal": "glints", "url": "https://glints.com/id/opportunities/jobs/1", "cv_id": "cv-marketing.pdf"}


@pytest.mark.parametrize("body,expected", [
    (f"<a>Lamaran Saya</a><button onclick='document.body.innerHTML = F'>Lamar Cepat</button>"
     f"<script>const F = {json.dumps(FORM)}</script>", "needs_review"),
    ("<button onclick=\"document.body.innerHTML='<label for=e>Email</label><input id=e type=email>'\">Lamar</button>", "queued"),
    ("<button onclick=\"document.body.innerHTML='Lamaran berhasil dikirim'\">Lamar Cepat</button>", "submitted"),
    ("<button onclick=''>Lamar Sekarang</button>", "needs_review"),
    ("<a>Applied</a><button>Sudah Dilamar</button>", "submitted"),
    ("<a>Applied</a><button>Apply filter</button>", "external_site"),
    ("<h1>Masuk ke Glints</h1>", "login_required"),
], ids=["formulir", "terisi-semua", "langsung-terkirim", "tidak-terjadi-apa-apa", "sudah-dilamar", "bukan-tombol-lamar", "login"])
def test_portal_result_matches_what_happened(open_page, body, expected):  # noqa: F811
    page = open_page({"https://glints.com/": f"<body>{body}</body>"})
    assert apply_portal.prepare_job(page, "glints", JOB, PROFILE, SCREEN, "")["result"] == expected
