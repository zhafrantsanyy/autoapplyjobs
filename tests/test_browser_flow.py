"""Alur lamaran di browser sungguhan dengan halaman tiruan (tidak ada akses internet).

Dilewati kalau tidak ada Chrome/Chromium di mesin ini.
"""
from __future__ import annotations

import json
import os

import pytest

import apply_linkedin as li
import core
import jobstreet_apply as jsa

sync_api = pytest.importorskip("playwright.sync_api")

SCREEN = {
    "positive_fallback": False, "known_terms": ["seo", "hubspot"], "skill_years": {},
    "years_experience_text": "2 years",
    "rules": [{"match": "lembur", "value": "Yes"}, {"match": "marketing tools", "value": "Yes"},
              {"match": "how many years", "value": "experience"}, {"match": "current city", "value": "Jakarta"}],
    "blocked_topics": [],
}
ROW = {"cv_id": "cv-marketing.pdf"}


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        for opts in ({"executable_path": "/opt/pw-browsers/chromium"}, {"channel": "chrome"}, {}):
            if "executable_path" in opts and not os.path.exists(opts["executable_path"]):
                continue
            try:
                # semua nama host diblokir: halaman hanya boleh berasal dari ctx.route
                b = pw.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND", "--no-proxy-server"], **opts)
                break
            except sync_api.Error:
                continue
        else:
            pytest.skip("tidak ada Chrome/Chromium")
        yield b
        b.close()


@pytest.fixture
def open_page(browser, tmp_path, monkeypatch):
    """open_page({awalan_url: html}) → page; semua request dilayani dari dict itu."""
    for mod in (core, jsa, li):
        monkeypatch.setattr(mod, "OUT", tmp_path)
    monkeypatch.setattr(core, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(core, "COVERLETTER_DIR", tmp_path / "cl")
    monkeypatch.setattr(core, "BRIEF_DIR", tmp_path / "briefs")
    cv = tmp_path / "cv"
    cv.mkdir()
    (cv / "cv-marketing.pdf").write_bytes(b"%PDF-1.4")
    for mod in (jsa, li, core):
        monkeypatch.setattr(mod, "CV_DIR", cv)
    contexts = []

    def _open(pages: dict[str, str]):
        ctx = browser.new_context()
        contexts.append(ctx)

        def serve(route):
            html = next((h for u, h in pages.items() if route.request.url.startswith(u)), "")
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)

        ctx.route("**/*", serve)
        page = ctx.new_page()
        real_wait = page.wait_for_timeout
        monkeypatch.setattr(page, "wait_for_timeout", lambda ms: real_wait(min(ms, 30)))
        return page

    yield _open
    for ctx in contexts:
        ctx.close()


def _apply_page(final_step: str, first: str = "<label><input type=radio name=cv>cv-marketing.pdf</label>") -> dict:
    return {"https://id.jobstreet.com/": (
        f"<body>{first}<button data-testid='continue-button' "
        f"onclick='document.body.innerHTML = NEXT'>Continue</button>"
        f"<script>const NEXT = {json.dumps(final_step)}</script></body>")}


def _submit(js: str) -> str:
    return (f"<button data-testid='review-submit-application' onclick=\"{js}\">Submit application</button>"
            "<div id=m></div>")


SENT = "document.body.innerHTML='Your application has been sent to PT Maju'"


def _run(page, submit=True):
    return jsa.run_flow(page, "1", ROW, "surat", SCREEN, submit=submit)


def test_submitted_needs_positive_confirmation(open_page):
    assert _run(open_page(_apply_page(_submit(SENT))))["result"] == "submitted"


@pytest.mark.parametrize("after_click", [
    "this.disabled=true; m.innerText='Something went wrong. Your application was NOT sent'",
    "document.body.innerHTML='<h1>Verify you are human</h1>'",
    "document.body.innerHTML=''",
    "",
])
def test_vanished_submit_button_is_not_success(open_page, after_click):
    assert _run(open_page(_apply_page(_submit(after_click))))["result"] == "submit_unconfirmed"


def test_error_after_click_is_never_retryable(open_page, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("koneksi putus")
    monkeypatch.setattr(jsa, "wait_until_sent", boom)
    res = _run(open_page(_apply_page(_submit(SENT))))
    assert res["result"] == "submit_unconfirmed"
    assert "submit_unconfirmed" not in core.RETRYABLE_RESULTS


def test_external_site_gets_no_cv_and_no_click(open_page):
    page = open_page({
        "https://id.jobstreet.com/": "<script>location.href='https://careers.acme.example/apply?utm_source=jobstreet.com'</script>",
        "https://careers.acme.example/": "<input type=file accept='.pdf'>"
                                         "<button onclick='window.clicked=1'>Submit application</button>",
    })
    page.goto("https://id.jobstreet.com/job/1/apply")
    page.wait_for_url("https://careers.acme.example/**")
    monkey_goto = page.goto
    page.goto = lambda *a, **k: None      # sudah berada di hasil redirect
    try:
        assert _run(page)["result"] == "external_site"
    finally:
        page.goto = monkey_goto
    assert page.evaluate("document.querySelector('input').files.length") == 0
    assert not page.evaluate("window.clicked")


def test_redirect_to_external_midway_stops(open_page):
    pages = _apply_page("")
    pages["https://id.jobstreet.com/"] = (
        "<label><input type=radio name=cv>cv-marketing.pdf</label><button data-testid='continue-button' "
        "onclick=\"location.href='https://acme.example/apply'\">Continue</button>")
    pages["https://acme.example/"] = "<button onclick='window.clicked=1'>Submit application</button>"
    page = open_page(pages)
    real_wait = page.wait_for_timeout
    page.wait_for_timeout = lambda ms: real_wait(300)
    assert _run(page)["result"] == "external_site"
    assert not page.evaluate("window.clicked")


def test_cloudflare_challenge_is_reported_as_session_problem(open_page):
    page = open_page({"https://id.jobstreet.com/": "<title>Just a moment...</title><h1>Verify</h1>"})
    res = _run(page)
    assert res["result"] == "challenge" and res["result"] in jsa.SESSION_RESULTS


def test_unanswered_text_question_stops_before_submit(open_page):
    q = "<label for=q>Kenapa kamu ingin pindah kerja?</label><textarea id=q></textarea>"
    res = _run(open_page(_apply_page(q + _submit(SENT))))
    assert res["result"] == "needs_review" and "pindah kerja" in res["unresolved"][0]


def test_known_text_question_is_filled_and_optional_fields_ignored(open_page):
    q = ("<header><input type=text aria-label='Cari lowongan?'></header>"
         "<label for=a>Nickname</label><input type=text id=a>"
         "<label for=q>How many years of experience do you have with SEO?</label><input type=text id=q required>")
    res = _run(open_page(_apply_page(q + _submit("if(q.value==='2')" + SENT))))
    assert res["result"] == "submitted" and res["answered"] == 1


def test_radio_and_checkbox_click_the_right_options(open_page):
    page = open_page({})
    page.set_content(
        "<fieldset role=radiogroup><legend>Apakah kamu bersedia lembur?</legend>"
        "<label><input type=radio name=a value=no>Tidak, saya tidak bersedia</label>"
        "<label><input type=radio name=a value=yes>Ya, saya bersedia</label></fieldset>"
        "<div><p>Which marketing tools have you used?</p>" + "".join(
            f"<label><input type=checkbox id=ID_Q_1_V_1_A_{i} value='{n}'>{n}</label>"
            for i, n in enumerate(["HubSpot", "Marketo", "Klaviyo", "None of these"])) + "</div>")
    assert jsa.answer_questions(page, SCREEN) == (2, [])
    assert page.evaluate("[...document.querySelectorAll('input:checked')].map((x) => x.value)") == ["yes", "HubSpot"]


def test_similar_cv_is_not_picked_and_right_one_is_uploaded(open_page):
    page = open_page({})
    page.set_content("<label><input type=radio name=r>cv-digital-marketing.pdf</label>"
                     "<input type=file accept='.pdf'>")
    assert jsa.pick_or_upload_resume(page, "cv-marketing.pdf") == "diunggah via input: cv-marketing.pdf"
    assert not page.evaluate("document.querySelector('input[type=radio]').checked")


# ------------------------------------------------------------------ LinkedIn
def test_linkedin_years_question_gets_plain_number(open_page):
    page = open_page({})
    page.set_content(
        "<label for=x>How many years of work experience do you have with SEO?</label><input id=x type=text required>"
        "<button onclick=\"if(/^\\d+$/.test(x.value))document.body.innerHTML='<button>Submit application</button>'\">"
        "Next</button>")
    assert li.prepare(page, "cv-marketing.pdf", SCREEN)["result"] == "at_review"


def test_linkedin_external_apply_button_is_not_easy_apply(open_page):
    page = open_page({})
    page.set_content("<button class='jobs-apply-button' aria-label='Apply to SEO on company website'>Apply</button>")
    assert li.has_easy_apply(page) is False
    assert li.start_easy_apply(page) is False
    page.set_content("<button class='jobs-apply-button' aria-label='Easy Apply to SEO at PT A'>Easy Apply</button>")
    assert li.has_easy_apply(page) is True


@pytest.mark.parametrize("after_click,result,status", [
    ("document.body.innerHTML='<h2>Application sent</h2>'", "submitted", "applied"),
    ("this.disabled=true; m.innerText='Failed to submit'", "submit_unconfirmed", "scored"),
])
def test_linkedin_approve_needs_confirmation(open_page, browser, tmp_path, after_click, result, status):
    page = open_page({"https://www.linkedin.com/":
                      f"<button onclick=\"{after_click}\">Submit application</button><div id=m></div>"})
    page.goto("https://www.linkedin.com/jobs/view/123456/")
    conn = core.connect(tmp_path / "jobs.db")
    conn.execute("INSERT INTO jobs (portal, job_id, title, status) VALUES ('linkedin','123456','T','scored')")
    core.record_application(conn, "linkedin", "123456", "cv.pdf", "", "queued")
    conn.commit()
    li.cmd_approve(browser, conn, "123456", cfg={"daily_apply_limit": 5})
    assert [r[0] for r in conn.execute("SELECT result FROM applications")] == [result]
    assert conn.execute("SELECT status FROM jobs").fetchone()[0] == status


def _queued(conn, *ids):
    for jid in ids:
        conn.execute("INSERT INTO jobs (portal, job_id, title, status) VALUES ('linkedin',?,'T','scored')", (jid,))
        core.record_application(conn, "linkedin", jid, "cv.pdf", "surat.md", "queued")
    conn.commit()


def test_linkedin_checkpoint_after_submit_is_never_resent_and_stops_batch(open_page, browser, tmp_path):
    """Verifikasi keamanan setelah klik Submit: lamaran mungkin sudah terkirim."""
    pages = {"https://www.linkedin.com/checkpoint/": "<h1>Security check</h1>",
             "https://www.linkedin.com/": "<button onclick=\"location.href='/checkpoint/challenge'\">"
                                          "Submit application</button>"}
    first, second = open_page(pages), open_page(pages)
    first.goto("https://www.linkedin.com/jobs/view/111111/")
    second.goto("https://www.linkedin.com/jobs/view/222222/")
    conn = core.connect(tmp_path / "jobs.db")
    _queued(conn, "111111", "222222")
    cfg = {"daily_apply_limit": 5}
    assert li.cmd_approve_many(browser, conn, ["111111", "222222"], cfg=cfg, min_gap=0, max_gap=0) == 1
    assert core.processed_result(conn, "linkedin", "111111") == "submit_unconfirmed"
    assert core.submitted_last_24h(conn) == 1
    assert core.already_processed(conn, "linkedin", "111111", retry_failed=True, retry_review=True)
    assert core.processed_result(conn, "linkedin", "222222") == "queued"
    assert "/jobs/view/222222" in second.url
    assert not first.is_closed()              # pengguna menyelesaikan verifikasinya di sini


def test_linkedin_error_after_click_is_unconfirmed(open_page, browser, tmp_path, monkeypatch):
    page = open_page({"https://www.linkedin.com/": "<button>Submit application</button>"})
    page.goto("https://www.linkedin.com/jobs/view/123456/")
    conn = core.connect(tmp_path / "jobs.db")
    _queued(conn, "123456")

    def boom(*a, **k):
        raise RuntimeError("Target closed")
    monkeypatch.setattr(jsa, "wait_until_sent", boom)
    li.cmd_approve(browser, conn, "123456", cfg={"daily_apply_limit": 5})
    row = conn.execute("SELECT result, cv_path, cover_letter FROM applications").fetchone()
    assert tuple(row) == ("submit_unconfirmed", "cv.pdf", "surat.md")


def test_linkedin_unclickable_submit_goes_back_to_review(open_page, browser, tmp_path):
    page = open_page({"https://www.linkedin.com/": "<button>Submit application</button>"})
    page.goto("https://www.linkedin.com/jobs/view/123456/")
    conn = core.connect(tmp_path / "jobs.db")
    _queued(conn, "123456")
    real = li.find_submit
    li.find_submit = lambda p: None
    try:
        assert li.cmd_approve(browser, conn, "123456", cfg={"daily_apply_limit": 5}) == 1
    finally:
        li.find_submit = real
    assert core.processed_result(conn, "linkedin", "123456") == "needs_review"


REVIEW = "document.body.innerHTML='<button>Submit application</button>'"
UNKNOWN = ("<label for=a>Twitter handle{star}</label><input id=a type=text {req}>"
           "<label for=b>Favourite colour</label><select id=b><option value=''>Pilih</option><option>Biru</option></select>"
           "<fieldset><legend>Preferred office?</legend><label><input type=radio name=r id=r1>A</label>"
           "<label><input type=radio name=r id=r2>B</label></fieldset>")


def test_linkedin_optional_unknown_fields_are_left_blank(open_page):
    page = open_page({})
    page.set_content(UNKNOWN.format(star="", req="") + f"<button onclick=\"{REVIEW}\">Next</button>")
    res = li.prepare(page, "cv-marketing.pdf", SCREEN)
    assert res["result"] == "at_review"
    assert len(res["left_blank"]) == 3       # tetap ditampilkan sebelum pengguna menyetujui


@pytest.mark.parametrize("star,req", [("", "required"), ("", "aria-required=true"), (" *", "")])
def test_linkedin_required_unknown_field_still_stops(open_page, star, req):
    page = open_page({})
    page.set_content(UNKNOWN.format(star=star, req=req) + f"<button onclick=\"{REVIEW}\">Next</button>")
    res = li.prepare(page, "cv-marketing.pdf", SCREEN)
    assert res["result"] == "needs_review" and ["Twitter" in u for u in res["unresolved"]] == [True]


def test_linkedin_unmarked_but_enforced_field_asks_the_user(open_page):
    """Kolom wajib yang tidak ditandai: halaman tidak maju → ditanyakan, bukan gagal teknis."""
    page = open_page({})
    page.set_content(UNKNOWN.format(star="", req="") + "<button>Next</button>")
    res = li.prepare(page, "cv-marketing.pdf", SCREEN)
    assert res["result"] == "needs_review" and any("Twitter" in u for u in res["unresolved"])
