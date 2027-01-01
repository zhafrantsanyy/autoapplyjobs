"""Tes dashboard: penyuntingan YAML, runner, aksi data, dan keamanan HTTP."""
from __future__ import annotations

import http.client
import io
import json
import os
import re
import shutil
import subprocess
import threading
import time
import venv
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

import apply_linkedin as li
import core
import cv_index
import dash_data as data
import dash_runner
import dash_settings as settings
import dashboard
from dash_runner import PIPELINE, Runner, Step, plan

REPO = Path(__file__).resolve().parent.parent
PNG = b"\x89PNG\r\n\x1a\n"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Folder AutoApply sementara: tes tidak menyentuh YAML/DB/CV asli."""
    for name in ("profile.yaml", "screening.yaml", "config.yaml"):
        shutil.copy(core.TEMPLATE_DIR / name, tmp_path / name)
    monkeypatch.setattr(core, "HERE", tmp_path)
    monkeypatch.setattr(core, "DB", tmp_path / "data" / "jobs.db")
    monkeypatch.setattr(core, "OUT", tmp_path / "out")
    monkeypatch.setattr(core, "COVERLETTER_DIR", tmp_path / "out" / "coverletters")
    monkeypatch.setattr(core, "CV_DIR", tmp_path / "cv")
    monkeypatch.setattr(cv_index, "CV_DIR", tmp_path / "cv")
    monkeypatch.delenv("AUTOAPPLY_ALLOW_PLACEHOLDERS", raising=False)
    (tmp_path / "out").mkdir()
    return tmp_path


@pytest.fixture
def conn(home):
    c = core.connect()
    yield c
    c.close()


def add_job(conn, job_id, portal="jobstreet", status="scored", score=70, **kw):
    row = {"portal": portal, "job_id": job_id, "title": "SEO Specialist", "company": "PT Maju Jaya",
           "status": status, "score": score, "cv_id": "cv.pdf", "url": f"https://example.org/{job_id}", **kw}
    conn.execute(f"INSERT INTO jobs ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
    conn.commit()


def add_app(conn, job_id, result, portal="jobstreet", evidence=""):
    core.record_application(conn, portal, job_id, "cv.pdf", "", result, evidence)
    conn.commit()


def fill_setup():
    settings.save_profile({"nama": "Budi Santoso", "email": "budi@mail.id", "telepon": "+62 812 0000 0000",
                           "target_roles": ["perawat"], "skills": ["pemasangan infus"],
                           "tahun_pengalaman": "3", "level": "mid"})
    settings.save_screening({**{k: "Isi asli" for k in settings.RULE_FIELDS},
                             "expected_salary": "6000000", "qualification_text": "Diploma (D3)"})


def questions(home, *recs):
    (home / "out" / "questions.jsonl").write_text("\n".join(json.dumps(r) for r in recs), encoding="utf-8")


# ------------------------------------------------------------------ YAML
def test_form_clears_all_placeholders_and_keeps_comments(home):
    before = (home / "screening.yaml").read_text(encoding="utf-8")
    assert data.problems()
    fill_setup()
    assert data.problems() == []
    after = (home / "screening.yaml").read_text(encoding="utf-8")
    assert after.count("#") == before.count("#")
    assert len(yaml.safe_load(after)["rules"]) == len(yaml.safe_load(before)["rules"])
    assert list(home.glob("screening.yaml.bak-dash-*"))


def test_lists_and_scalars_roundtrip_with_tricky_text(home):
    tricky = ["C# developer", 'kata "kutip"', "a: b", "- strip", "yes"]
    settings.save_profile({"skills": tricky, "dealbreaker": [], "tahun_pengalaman": "4"})
    p = core.load_profile()
    assert p["skills"] == tricky and p["dealbreaker"] == [] and p["tahun_pengalaman"] == 4
    settings.save_profile({"dealbreaker": ["magang"]})
    assert core.load_profile()["dealbreaker"] == ["magang"]
    assert core.load_profile()["skills"] == tricky


def test_config_keeps_commented_portals(home):
    settings.save_config({"portals": ["linkedin", "dealls"], "daily_apply_limit": "5"})
    text = (home / "config.yaml").read_text(encoding="utf-8")
    assert core.load_config()["portals"] == ["linkedin", "dealls"]
    assert core.load_config()["daily_apply_limit"] == 5
    assert "# - kalibrr" in text


def test_salary_fields(home):
    settings.save_screening({"expected_salary": "12000000", "current_salary": "9000000"})
    form = settings.read_screening()["form"]
    assert (form["expected_salary"], form["current_salary"]) == ("12000000", "9000000")
    settings.save_screening({"expected_salary": "", "current_salary": ""})
    s = core.load_screen()
    assert s["expected_salary_text"] == "Rp 12.000.000"      # wajib: kosong tidak menghapus
    assert s["current_salary_text"] == ""                    # opsional: boleh dikosongkan


def test_salary_updates_numbers_in_old_rules():
    old = 'expected_salary_text: "Rp 10 million"\nrules:\n' \
          '  - match: "desired salary"\n    value: "10000000"\n' \
          '  - match: "last salary received"\n    value: "IDR 10000000 per month"\n'
    data_ = yaml.safe_load(settings.fill_screening(old, {"expected_salary": "7000000", "current_salary": "5000000"})[0])
    assert [r["value"] for r in data_["rules"]] == ["7000000", "IDR 5000000 per month"]


def test_years_follow_profile_unless_edited(home):
    settings.save_profile({"tahun_pengalaman": "1"})
    assert core.load_screen()["years_experience_text"] == "1 year"
    settings._apply_keys("screening.yaml", {"years_experience_text": "18 months"})
    settings.save_profile({"tahun_pengalaman": "1", "level": "mid"})
    assert core.load_screen()["years_experience_text"] == "18 months"


def test_user_files_created_once_and_never_overwritten(home):
    (home / "profile.yaml").unlink()
    core.load_profile()
    settings.save_profile({"nama": "Sari"})
    core.ensure_user_files()
    assert core.load_profile()["nama"] == "Sari"


def test_problems_use_form_names(home):
    p = data.problems()
    assert "Profil: posisi yang dicari" in p and "Jawaban lamaran: kota domisili" in p
    assert not any("GANTI" in x or "yaml" in x for x in p)


def test_every_form_field_exists_in_template(home):
    assert None not in settings.read_screening()["form"].values()


def test_profile_writes_salary_key_that_scoring_uses(home):
    path = home / "profile.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "salary_min_idr: 5000000\n", encoding="utf-8")
    settings.save_profile({"gaji_minimum": "8000000"})
    assert core.load_profile()["salary_min_idr"] == 8000000


@pytest.mark.parametrize("fn,form", [
    (settings.save_profile, {"email": "bukan-email"}),
    (settings.save_profile, {"nama": " "}),
    (settings.save_profile, {"skills": []}),
    (settings.save_config, {"daily_apply_limit": "-1"}),
    (settings.save_config, {"linkedin_request_delay": "1"}),
    (settings.save_config, {"portals": ["tidak-ada"]}),
])
def test_invalid_input_never_touches_files(home, fn, form):
    before = {p.name: p.read_bytes() for p in home.glob("*.yaml")}
    with pytest.raises(settings.SettingsError):
        fn(form)
    assert {p.name: p.read_bytes() for p in home.glob("*.yaml")} == before


def test_broken_yaml_is_reported_not_overwritten(home):
    (home / "profile.yaml").write_text("nama: [rusak", encoding="utf-8")
    with pytest.raises(settings.SettingsError):
        settings.save_profile({"nama": "Budi"})
    assert (home / "profile.yaml").read_text(encoding="utf-8") == "nama: [rusak"
    assert data.problems()


def test_add_rule_answers_question_first(home):
    import jobstreet_apply as jsa
    q = "Berapa tahun pengalaman memakai Tensorflow (Python)?"
    settings.add_rule(q, "No")
    assert jsa.match_rule(q, core.load_screen()) == "No"


@pytest.mark.parametrize("q,value,pattern", [
    ("Apa agama kamu?", "X", ""),            # blocked_topics
    ("Punya Tensorflow?", "Yes", ".*"),      # terlalu umum
    ("Punya Tensorflow?", "Yes", "docker"),  # tidak cocok
    ("Punya Tensorflow?", "Yes", "(rusak"),
    ("Punya Tensorflow?", "", ""),
])
def test_add_rule_rejects(home, q, value, pattern):
    with pytest.raises(settings.SettingsError):
        settings.add_rule(q, value, pattern)


def test_update_rule_detects_stale_page(home):
    rule = settings.read_screening()["rules"][3]
    settings.update_rule(3, rule["match"], "Baru")
    assert core.load_screen()["rules"][3]["value"] == "Baru"
    with pytest.raises(settings.SettingsError):
        settings.update_rule(4, rule["match"], "Salah baris")


# ------------------------------------------------------------------ runner
def test_pipeline_matches_jalan_bat():
    bat = (REPO / "jalan.bat").read_text(encoding="utf-8")
    cmds = [tuple(m.split()) for m in re.findall(r'^\s*"%PY%" (.+?)\s*(?:\|\| .*)?$', bat, re.M)]
    assert cmds == [s.args for s in PIPELINE]


@pytest.mark.skipif(os.name != "nt", reason="jalan.bat hanya untuk Windows")
@pytest.mark.parametrize("fail,skipped,code", [
    ({}, set(), 0),
    ({"jobstreet_cdp.py": 2}, {"jobstreet_detail.py", "batch_apply.py"}, 1),
    ({"batch_apply.py": 2}, set(), 1),
    ({"enrich.py": 1}, {"apply_linkedin.py --probe", "apply_linkedin.py --queue"}, 1),
    ({"apply_linkedin.py --probe": 2}, {"apply_linkedin.py --queue"}, 1),
])
def test_jalan_bat_only_skips_the_failed_portal(tmp_path, fail, skipped, code):
    venv.create(tmp_path / ".venv", with_pip=False)
    (tmp_path / "jalan.bat").write_bytes((REPO / "jalan.bat").read_bytes())
    stub = ("import sys, pathlib\nkey = pathlib.Path(sys.argv[0]).name\n"
            "if key == 'apply_linkedin.py': key += ' ' + sys.argv[1]\n"
            "open('log.txt', 'a').write(key + '\\n')\n"
            f"sys.exit({fail!r}.get(key, 0))\n")
    for s in PIPELINE:
        (tmp_path / s.args[0]).write_text(stub, encoding="utf-8")
    done = subprocess.run(["cmd", "/c", "jalan.bat"], cwd=tmp_path, capture_output=True, timeout=120,
                          env={**os.environ, "AUTOAPPLY_NO_PAUSE": "1"})
    want = [" ".join(s.args[:2]) if s.args[0] == "apply_linkedin.py" else s.args[0] for s in PIPELINE]
    assert (tmp_path / "log.txt").read_text().splitlines() == [w for w in want if w not in skipped]
    assert done.returncode == code


def test_plan_search_never_applies_and_follows_portals():
    _, steps = plan("search", {"portals": ["linkedin", "dealls"]})
    assert not any(s.args[0] in ("batch_apply.py", "apply_linkedin.py") for s in steps)
    assert next(s.args for s in steps if s.id == "discover") == ("discover.py", "-p", "linkedin", "-p", "dealls")
    assert "--dry-run" in plan("dry_run", {})[1][0].args
    with pytest.raises(KeyError):
        plan("rm -rf", {})


def script(home, name, code):
    (home / name).write_text(code, encoding="utf-8")
    return (name,)


def wait_for(cond, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("timeout")


def test_runner_stops_pipeline_on_failure(home):
    ok = Step("a", "A", script(home, "a.py", "print('halo')"))
    bad = Step("b", "B", script(home, "b.py", "import sys; print('rusak'); sys.exit(2)"))
    r = Runner()
    assert r.start("tes", [ok, bad, ok])
    assert not r.start("tes", [ok])
    r.join(20)
    st = r.state()
    assert st["result"] == "failed" and not st["running"]
    assert [s["status"] for s in st["steps"]] == ["ok", "failed", "skipped"]
    assert {"halo", "rusak"} <= set(r.log()["lines"])


def test_runner_skips_only_the_failed_portal(home):
    ok = script(home, "a.py", "print('halo')")
    bad = script(home, "b.py", "import sys; sys.exit(2)")
    r = Runner()
    r.start("tes", [Step("a", "Cari JS", bad, portal="jobstreet"), Step("b", "Cari LI", ok, portal="linkedin"),
                    Step("c", "Nilai", ok), Step("d", "Lamar JS", ok, portal="jobstreet"),
                    Step("e", "Siapkan LI", ok, portal="linkedin")])
    r.join(30)
    st = r.state()
    assert [s["status"] for s in st["steps"]] == ["failed", "ok", "ok", "skipped", "ok"]
    assert st["result"] == "partial"
    r.start("tes", [Step("a", "Cari JS", bad, portal="jobstreet")])
    r.join(20)
    assert r.state()["result"] == "failed"


def test_portal_steps_keep_portal_with_custom_portals():
    _, steps = plan("full", {"portals": ["dealls", "linkedin"]})
    assert {s.id for s in steps if not s.portal} == {"score", "rescore", "coverletter", "linkedin_list", "notify"}


def test_search_filters_saved_even_when_missing_from_old_config(home):
    cfg = home / "config.yaml"
    cfg.write_text("portals:\n  - linkedin\n", encoding="utf-8")
    now = settings.read_config()
    assert (now["search_max_age_days"], now["linkedin_easy_apply_only"]) == (7, True)
    settings.save_config({"search_max_age_days": "14", "linkedin_easy_apply_only": False})
    assert core.load_config() == {"portals": ["linkedin"], "search_max_age_days": 14,
                                  "linkedin_easy_apply_only": False}
    with pytest.raises(settings.SettingsError):
        settings.save_config({"search_max_age_days": "99"})


def test_runner_exposes_progress_of_running_step(home):
    import enrich
    code = (f"import time, pathlib\nprint({enrich.progress(12, 40, 880, 20)!r})\n"
            "while not pathlib.Path('lanjut').exists(): time.sleep(0.02)")
    r = Runner()
    r.start("tes", [Step("a", "A", script(home, "p.py", code)), Step("b", "B", script(home, "q.py", ""))])
    wait_for(lambda: "progress" in r.state()["steps"][0])
    first, second = r.state()["steps"]
    (home / "lanjut").touch()
    r.join(20)
    assert (first["progress"], first["eta"]) == ("12/40", "sisa sekitar 35 menit")
    assert "progress" not in second


def test_stop_waits_for_gap_between_applications(home):
    """Stop saat formulir sedang dikirim tidak boleh memutus proses sebelum tercatat."""
    code = ("import time, pathlib\nprint('[1/2] mengisi')\n"
            "while not pathlib.Path('lanjut').exists(): time.sleep(0.02)\n"
            "pathlib.Path('tercatat').touch()\nprint('   jeda 90s')\ntime.sleep(60)\n"
            "pathlib.Path('lamaran2').touch()")
    r = Runner()
    r.start("tes", [Step("batch_apply", "Lamar", script(home, "c.py", code), stop="gap")])
    wait_for(lambda: "[1/2] mengisi" in r.log()["lines"])
    r.stop()
    time.sleep(0.3)
    assert r.busy
    (home / "lanjut").touch()
    r.join(10)
    assert r.state()["result"] == "stopped"
    assert (home / "tercatat").exists() and not (home / "lamaran2").exists()


# ------------------------------------------------------------------ data
def test_overview_counts(conn):
    add_job(conn, "1")
    add_job(conn, "2")
    add_job(conn, "3", score=20)
    add_app(conn, "1", "draft")
    add_app(conn, "2", "submitted")
    o = data.overview(conn)
    assert (o["ready"], o["submitted"], o["jobs_total"], o["quota"]["used"]) == (1, 1, 3, 1)
    assert sum(d["n"] for d in o["daily"]) == 1 and len(o["daily"]) == 14


def test_daily_uses_wib(conn):
    add_app(conn, "1", "submitted")
    conn.execute("UPDATE applications SET applied_at='2026-01-01T20:00:00+00:00'")
    days = data.daily_submitted(conn, now=datetime(2026, 1, 2, 3, tzinfo=timezone.utc))
    assert days[-1] == {"day": "2026-01-02", "n": 1}


def test_actions_use_latest_result_and_hide_archived(conn):
    for i in ("1", "2", "3"):
        add_job(conn, i)
    add_app(conn, "1", "needs_review")
    add_app(conn, "2", "needs_review")
    add_app(conn, "2", "submitted")
    add_app(conn, "3", "external_site")
    data.job_action(conn, "jobstreet", "3", "archive")
    assert [a["job_id"] for a in data.actions(conn)] == ["1"]


def test_requeue_puts_job_back_in_batch_queue(conn):
    add_job(conn, "1")
    add_app(conn, "1", "draft")
    add_app(conn, "1", "needs_review")
    assert core.already_processed(conn, "jobstreet", "1", retry_failed=True)
    data.job_action(conn, "jobstreet", "1", "requeue")
    assert not core.already_processed(conn, "jobstreet", "1")
    assert core.has_result(conn, "jobstreet", "1", ("draft",))


def test_requeue_refuses_possibly_sent_application(conn):
    add_job(conn, "1")
    add_app(conn, "1", "submit_unconfirmed")
    with pytest.raises(data.ActionError):
        data.job_action(conn, "jobstreet", "1", "requeue")


@pytest.mark.parametrize("result", ["queued", "needs_review"])
def test_requeue_linkedin_after_review_tab_is_gone(conn, result):
    add_job(conn, "1", portal="linkedin", easy_apply=1)
    add_app(conn, "1", result, portal="linkedin")
    assert li.queue_candidates(conn, 3, 45) == []
    assert [a["can_requeue"] for a in data.actions(conn)] == [True]
    data.job_action(conn, "linkedin", "1", "requeue")
    assert [r["job_id"] for r in li.queue_candidates(conn, 3, 45)] == ["1"]
    assert data.actions(conn) == []


def test_requeue_linkedin_refuses_possibly_sent_application(conn):
    add_job(conn, "1", portal="linkedin", easy_apply=1)
    add_app(conn, "1", "submit_unconfirmed", portal="linkedin")
    assert [a["can_requeue"] for a in data.actions(conn)] == [False]
    with pytest.raises(data.ActionError):
        data.job_action(conn, "linkedin", "1", "requeue")


def test_mark_applied_and_restore(conn):
    add_job(conn, "1")
    add_app(conn, "1", "needs_review")
    data.job_action(conn, "jobstreet", "1", "applied")
    assert core.processed_result(conn, "jobstreet", "1") == "submitted"
    assert data.actions(conn) == []
    with pytest.raises(data.ActionError):
        data.job_action(conn, "jobstreet", "1", "archive")
    add_job(conn, "2")
    data.job_action(conn, "jobstreet", "2", "archive")
    data.job_action(conn, "jobstreet", "2", "restore")
    assert data.job_detail(conn, "jobstreet", "2")["status"] == "new"


def test_jobs_search_escapes_wildcards_and_drops_unsafe_url(conn):
    add_job(conn, "1", title="Growth 100%", url="javascript:alert(1)")
    add_job(conn, "2", title="Growth 1000")
    r = data.jobs(conn, q="100%")
    assert [j["job_id"] for j in r["rows"]] == ["1"]
    assert r["rows"][0]["url"] == ""


def test_open_questions_hide_answered(home):
    q = "Punya pengalaman Tensorflow?"
    questions(home, {"q": q, "status": "unresolved", "answer": None},
              {"q": q, "status": "unresolved", "answer": None},
              {"q": "Apa agama kamu?", "status": "blocked", "answer": None},
              {"q": "Lama?", "status": "unresolved"}, {"q": "Lama?", "status": "answered", "answer": "1"})
    rows = data.open_questions()
    assert [(r["q"], r["n"], r["blocked"]) for r in rows] == [(q, 2, False), ("Apa agama kamu?", 1, True)]
    settings.add_rule(q, "No")
    assert [r["blocked"] for r in data.open_questions()] == [True]


@pytest.mark.parametrize("name", ["", "a.exe", ".pdf", "a?.pdf", "README.txt"])
def test_cv_rejects_bad_names(home, name):
    with pytest.raises(data.ActionError):
        data.save_cv(name, b"x")


def test_cv_upload_stays_in_folder(home):
    assert data.save_cv("..\\../evil.pdf", b"x") == "evil.pdf"
    assert (home / "cv" / "evil.pdf").read_bytes() == b"x"
    with pytest.raises(data.ActionError):
        data.save_cv("evil.pdf", b"y")
    data.save_cv("evil.pdf", b"y", overwrite=True)
    assert (home / "cv" / "evil.pdf").read_bytes() == b"y"


# ------------------------------------------------------------------ HTTP
@pytest.fixture
def server(home, monkeypatch):
    monkeypatch.setattr(dashboard, "chrome_ready", lambda: True)
    srv = dashboard.Server(0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def req(srv, method, path, body=None, **headers):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=10)
    c.request(method, path, None if body is None else json.dumps(body), headers)
    r = c.getresponse()
    raw = r.read()
    c.close()
    return r.status, (json.loads(raw) if "json" in r.getheader("Content-Type", "") else raw)


def post(srv, path, body):
    return req(srv, "POST", path, body, **{"X-Dash-Token": srv.token})


def test_http_binds_localhost_and_blocks_foreign_requests(server):
    assert server.server_address[0] == "127.0.0.1"
    assert req(server, "GET", "/api/overview")[0] == 200
    assert req(server, "GET", "/api/overview", Host="evil.example")[0] == 403
    assert req(server, "POST", "/api/run", {"action": "full"})[0] == 403
    assert req(server, "GET", "/../core.py")[0] == 404
    assert server.token.encode() in req(server, "GET", "/")[1]


def test_http_full_run_needs_setup_and_chrome(server, monkeypatch):
    started = []
    monkeypatch.setattr(server.runner, "start", lambda *a: started.append(a) or True)
    assert post(server, "/api/run", {"action": "full"})[0] == 409
    fill_setup()
    monkeypatch.setattr(dashboard, "chrome_ready", lambda: False)
    assert post(server, "/api/run", {"action": "full"})[0] == 409
    assert not started
    monkeypatch.setattr(dashboard, "chrome_ready", lambda: True)
    assert post(server, "/api/run", {"action": "full"})[0] == 200
    assert len(started) == 1


def test_http_approve_only_queued_linkedin_jobs(server, conn, monkeypatch):
    started = []
    monkeypatch.setattr(server.runner, "start", lambda *a: started.append(a) or True)
    fill_setup()
    add_job(conn, "9", portal="linkedin")
    add_app(conn, "9", "needs_review", portal="linkedin")
    assert post(server, "/api/run", {"action": "approve", "job_id": "9"})[0] == 409
    add_app(conn, "9", "queued", portal="linkedin")
    assert post(server, "/api/run", {"action": "approve", "job_id": "9"})[0] == 200
    assert started[0][1][0].args == ("apply_linkedin.py", "--approve=9")


def test_http_job_actions_wait_for_running_batch(server, conn, monkeypatch):
    add_job(conn, "1")
    monkeypatch.setattr(server.runner, "current_step", lambda: "batch_apply")
    assert post(server, "/api/job", {"portal": "jobstreet", "job_id": "1", "action": "archive"})[0] == 409


def test_http_shot_only_serves_png_inside_out(server, conn, home):
    (home / "out" / "bukti.png").write_bytes(PNG)
    (home / "rahasia.png").write_bytes(PNG)
    add_app(conn, "1", "submitted", evidence=str(home / "out" / "bukti.png"))
    add_app(conn, "2", "submitted", evidence=str(home / "out" / ".." / "rahasia.png"))
    ids = {r["job_id"]: r["id"] for r in conn.execute("SELECT id, job_id FROM applications")}
    assert req(server, "GET", f"/api/shot?id={ids['1']}") == (200, PNG)
    assert req(server, "GET", f"/api/shot?id={ids['2']}")[0] == 404


# ------------------------------------------------------------------ kirim semua (LinkedIn)
@pytest.fixture
def approve_many(conn, monkeypatch):
    """Jalankan cmd_approve_many dengan hasil submit palsu; return (kode, terkirim, jeda)."""
    def run(outcomes, limit=20):
        calls, gaps = [], []
        for j in outcomes:
            add_job(conn, j, portal="linkedin")
            add_app(conn, j, "queued", portal="linkedin")

        def fake(_browser, c, job_id, cfg=None):
            calls.append(job_id)
            core.clear_results(c, "linkedin", job_id)
            add_app(c, job_id, outcomes[job_id], portal="linkedin")

        monkeypatch.setattr(li, "cmd_approve", fake)
        monkeypatch.setattr(li.time, "sleep", gaps.append)
        code = li.cmd_approve_many(None, conn, list(outcomes), cfg={"daily_apply_limit": limit})
        return code, calls, gaps
    return run


def test_approve_many_sends_all_with_gaps(approve_many):
    code, calls, gaps = approve_many({"1": "submitted", "2": "submitted", "3": "submitted"})
    assert (code, calls) == (0, ["1", "2", "3"])
    assert len(gaps) == 2 and all(60 <= g <= 150 for g in gaps)


def test_approve_many_respects_quota(approve_many, conn):
    code, calls, _ = approve_many({"1": "submitted", "2": "submitted"}, limit=1)
    assert (code, calls) == (1, ["1"])
    assert data.is_queued(conn, "2")


def test_approve_many_stops_on_uncertain_but_skips_lost_tab(approve_many):
    code, calls, _ = approve_many({"1": "needs_review", "2": "submit_unconfirmed", "3": "submitted"})
    assert (code, calls) == (1, ["1", "2"])


def test_approve_many_never_resends(conn, monkeypatch):
    add_app(conn, "1", "submitted", portal="linkedin")
    monkeypatch.setattr(li, "cmd_approve", lambda *a, **k: pytest.fail("tidak boleh dikirim"))
    assert li.cmd_approve_many(None, conn, ["1"], cfg={}) == 1


def test_approve_many_announces_send_after_gap(approve_many, capsys):
    """Baris terakhir sebelum submit tidak boleh "jeda", supaya Hentikan tidak memutus submit."""
    approve_many({"1": "submitted", "2": "submitted"})
    lines = [ln.strip() for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    i = next(n for n, ln in enumerate(lines) if ln.startswith("jeda "))
    assert lines[i + 1] == "[2/2] mengirim 2"


def test_http_approve_many_requires_every_job_queued(server, conn, monkeypatch):
    started = []
    monkeypatch.setattr(server.runner, "start", lambda *a: started.append(a) or True)
    fill_setup()
    for j, result in (("1", "queued"), ("2", "queued"), ("3", "needs_review")):
        add_job(conn, j, portal="linkedin")
        add_app(conn, j, result, portal="linkedin")
    for bad in (None, [], ["1", "3"], ["1,2"]):
        assert post(server, "/api/run", {"action": "approve_many", "job_ids": bad})[0] in (400, 409)
    assert not started
    assert post(server, "/api/run", {"action": "approve_many", "job_ids": ["1", "2", "1"]})[0] == 200
    step = started[0][1][0]
    assert step.args == ("apply_linkedin.py", "--approve-many=1,2")
    assert step.id in dash_runner.APPLYING and step.stop == "gap"


# ------------------------------------------------------------------ aplikasi terpasang
def test_frozen_app_runs_steps_through_itself(monkeypatch):
    assert dash_runner.command("score.py")[1:] == ["score.py"]
    monkeypatch.setattr(core, "FROZEN", True)
    assert dash_runner.command("score.py")[1:] == ["--run", "score.py"]


def test_app_run_mode_only_accepts_known_scripts(monkeypatch, capsys):
    import autoapply_app
    monkeypatch.setattr(autoapply_app.importlib, "import_module", lambda _n: pytest.fail("tidak boleh dijalankan"))
    assert autoapply_app.run_script("os.py", []) == 2


def test_every_pipeline_script_has_main():
    for name in dash_runner.SCRIPTS:
        assert "\ndef main()" in (REPO / name).read_text(encoding="utf-8")


def test_open_chrome_without_chrome_explains(monkeypatch):
    monkeypatch.setattr(dashboard, "chrome_ready", lambda: False)
    monkeypatch.setattr(dashboard, "chrome_path", lambda: None)
    with pytest.raises(dashboard.ApiError, match="Chrome tidak ditemukan"):
        dashboard.open_chrome()


def test_http_quit_stops_server(home):
    srv = dashboard.Server(0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    assert req(srv, "POST", "/api/quit", {})[0] == 403
    assert t.is_alive()
    assert post(srv, "/api/quit", {})[0] == 200
    t.join(5)
    srv.server_close()
    assert not t.is_alive()


def test_mac_app_opens_running_dashboard_instead_of_second_server(monkeypatch):
    import autoapply_app
    opened = []
    monkeypatch.setattr(dashboard, "running_url", lambda: "http://127.0.0.1:8766")
    monkeypatch.setattr(autoapply_app.subprocess, "Popen", lambda *a, **k: pytest.fail("server kedua"))
    monkeypatch.setattr(autoapply_app.webbrowser, "open", opened.append)
    assert autoapply_app.launch_in_background() == 0
    assert opened == ["http://127.0.0.1:8766"]


# ------------------------------------------------------------------ Chrome bot
@pytest.mark.parametrize("targets,ready", [
    ([{"type": "page"}, {"type": "service_worker"}], True),
    ([{"type": "service_worker"}], False),          # Mac: Chrome hidup, semua jendela ditutup
    ([], False), ({"bukan": "daftar"}, False),
])
def test_chrome_without_window_is_not_ready(monkeypatch, targets, ready):
    class Fake:
        def open(self, url, timeout):
            return io.BytesIO(json.dumps(targets).encode())

    monkeypatch.setattr(dashboard, "_LOCAL", Fake())
    assert dashboard.chrome_ready() is ready


def test_open_chrome_starts_it_again_when_window_is_closed(monkeypatch):
    started = []
    monkeypatch.setattr(dashboard, "chrome_path", lambda: "chrome")
    monkeypatch.setattr(dashboard.subprocess, "Popen", lambda cmd, **_k: started.append(cmd))
    monkeypatch.setattr(dashboard, "chrome_ready", lambda: False)
    dashboard.open_chrome()
    monkeypatch.setattr(dashboard, "chrome_ready", lambda: True)
    assert "sudah terbuka" in dashboard.open_chrome()
    assert len(started) == 1 and any("chrome-jobapply" in a for a in started[0])


def test_connect_failure_is_explained_without_traceback():
    class Chromium:
        def connect_over_cdp(self, *_a, **_k):
            raise RuntimeError("Browser context management is not supported.\nCall log:")

    pw = type("Pw", (), {"chromium": Chromium()})
    with pytest.raises(SystemExit) as exc:
        core.connect_chrome(pw, "http://127.0.0.1:9")
    text = str(exc.value)
    assert "Buka Chrome bot" in text and "Call log" not in text
    assert "Yang menjawab di http://127.0.0.1:9: tidak ada" in text
