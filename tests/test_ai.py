"""Tes bantuan AI dengan server API tiruan di localhost (tanpa key, internet, atau biaya)."""
from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import ai
import ai_review
import apply_linkedin as li
import core
import coverletter
import dash_data as data
import dash_settings as settings
import jobstreet_apply as jsa
import score
from dash_runner import plan

anthropic = pytest.importorskip("anthropic")

PROFILE = {"nama": "Budi Santoso", "email": "budi@mail.id", "telepon": "+62 812 3456 7890",
           "target_roles": ["seo specialist"], "skills": ["seo"], "tahun_pengalaman": 3, "level": "mid"}
CV = ("BUDI SANTOSO\nbudi@mail.id | 0812-3456-7890 | linkedin.com/in/budi\n"
      "SEO Executive, PT Maju Jaya\n- Menaikkan trafik organik 120% dalam 6 bulan dengan riset kata kunci\n"
      "- Mengelola tim konten berisi 4 orang\n")
GOOD = ["Saya melamar posisi SEO Specialist di PT Baru. Di PT Maju Jaya saya menaikkan trafik organik 120% dalam "
        "6 bulan lewat riset kata kunci, pekerjaan yang juga menjadi inti posisi ini.",
        "Saya juga mengelola tim konten berisi 4 orang, jadi terbiasa menerjemahkan data pencarian menjadi rencana "
        "konten yang bisa dikerjakan bersama."]
PROOF = ["Menaikkan trafik organik 120% dalam 6 bulan", "Mengelola tim konten berisi 4 orang"]
KEY = "sk-ant-api03-" + "a" * 30


@pytest.fixture
def api(tmp_path, monkeypatch):
    """Server tiruan: isi `replies` dengan (status, data JSON jawaban, stop_reason)."""
    class Api:
        replies: list = []
        calls: list = []

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, status, body):
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            Api.calls.append((self.path, dict(self.headers), None))
            if self.headers["Authorization"] != f"Bearer {KEY}":
                return self._reply(401, {"type": "error", "error": {"type": "authentication_error", "message": "x"}})
            self._reply(200, {"id": "claude-opus-5-6", "type": "model", "display_name": "O",
                              "created_at": "2026-01-01T00:00:00Z"})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            Api.calls.append((self.path, dict(self.headers), body))
            status, answer, stop = Api.replies.pop(0)
            if status != 200:
                return self._reply(status, {"type": "error", "error": {"type": "x", "message": answer}})
            text = answer if isinstance(answer, str) else json.dumps(answer)
            self._reply(200, {"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"],
                              "content": [{"type": "thinking", "thinking": "", "signature": "s"},
                                          {"type": "text", "text": text}],
                              "stop_reason": stop, "stop_sequence": None,
                              "usage": {"input_tokens": 1000, "output_tokens": 500,
                                        "cache_creation_input_tokens": 0, "cache_read_input_tokens": 2000}})

        def log_message(self, *a):
            pass

    Api.replies, Api.calls = [], []
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    http = anthropic.DefaultHttpxClient(trust_env=False)
    monkeypatch.setattr(ai, "client", lambda key="": anthropic.Anthropic(
        api_key=key or ai.saved_key() or KEY, base_url=url, max_retries=0, http_client=http))
    monkeypatch.setattr(core, "DB", tmp_path / "jobs.db")
    for mod in (core, jsa):
        monkeypatch.setattr(mod, "OUT", tmp_path / "out")
    monkeypatch.setattr(coverletter, "OUT", tmp_path / "cl")
    monkeypatch.setattr(core, "load_profile", lambda: dict(PROFILE))
    yield Api
    server.shutdown()
    server.server_close()


@pytest.fixture
def conn(api):
    c = core.connect()
    c.execute("INSERT INTO cvs (cv_key, path, label, roles, skills, text) VALUES ('cv.pdf','x','SEO',"
              "'[\"seo specialist\"]','[\"seo\"]',?)", (CV,))
    c.commit()
    yield c
    c.close()


def add_job(conn, jid="1", **kw):
    row = {"portal": "jobstreet", "job_id": jid, "title": "SEO Specialist", "company": "PT Baru",
           "location": "Jakarta", "description": "Riset kata kunci dan SEO teknis. Minimal 2 tahun.",
           "status": "scored", "score": 60, "cv_id": "cv.pdf", **kw}
    conn.execute(f"INSERT INTO jobs ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
    conn.commit()


def use(monkeypatch, **cfg):
    monkeypatch.setattr(core, "load_config", lambda: cfg)


# ------------------------------------------------------------------ permintaan
def test_request_shape_and_no_identity_sent(api, conn):
    add_job(conn)
    api.replies = [(200, {"skor": 82, "alasan": "Cocok.", "kurang": ["Ahrefs"]}, "end_turn")]
    job = dict(conn.execute("SELECT * FROM jobs").fetchone())
    res = ai.review(conn, "claude-opus-5-6", PROFILE, CV, job)
    assert res == {"score": 82, "reason": "Cocok. Belum terlihat di CV: Ahrefs."}
    path, headers, body = api.calls[0]
    assert path.startswith("/v1/messages") and headers["anthropic-beta"] == "server-side-fallback-2026-07-01"
    assert body["fallbacks"] == "default" and body["output_config"]["effort"] == "low"
    assert body["output_config"]["format"]["schema"]["additionalProperties"] is False
    assert body["system"][-1]["cache_control"] == {"type": "ephemeral"}
    assert not {"temperature", "thinking", "tool_choice"} & set(body)
    sent = json.dumps(body, ensure_ascii=False).lower()
    assert "120%" in sent
    for private in ("budi", "santoso", "0812", "3456"):
        assert private not in sent, private


def test_haiku_has_no_fallback(api, conn):
    api.replies = [(200, {"skor": 1, "alasan": "x", "kurang": []}, "end_turn")]
    ai.review(conn, "claude-haiku-5-5", PROFILE, CV, {"title": "x"})
    assert "fallbacks" not in api.calls[0][2]


def test_usage_and_cost_recorded(api, conn):
    api.replies = [(200, {"skor": 1, "alasan": "x", "kurang": []}, "end_turn")]
    ai.review(conn, "claude-opus-5-6", PROFILE, CV, {"title": "x"})
    day = ai.usage_summary(conn)["day"]
    assert day["calls"] == 1 and day["cost"] == pytest.approx((1000 * 4 + 500 * 20 + 2000 * 0.2) / 1e6)
    assert ai.remaining(conn, "review", 5) == 4 and ai.remaining(conn, "letter", 5) == 5


@pytest.mark.parametrize("reply,fatal,text", [
    ((401, "bad", ""), True, "ditolak"),
    ((400, "Your credit balance is too low", ""), True, "credit balance"),
    ((429, "slow", ""), True, "Batas pemakaian"),
    ((529, "overloaded", ""), False, "overloaded"),
    ((200, {}, "refusal"), False, "refusal"),
    ((200, "", "schema_enforcement_failed"), False, "schema_enforcement_failed"),
    ((200, '{"skor": 8', "max_tokens"), False, "max_tokens"),
    ((200, {"skor": 80}, "end_turn"), False, "tidak lengkap"),
])
def test_errors_become_clear_messages(api, conn, reply, fatal, text):
    api.replies = [reply]
    with pytest.raises(ai.AiError, match=text) as err:
        ai.review(conn, "claude-opus-5-6", PROFILE, CV, {"title": "x"})
    assert err.value.fatal is fatal


# ------------------------------------------------------------------ penilaian
def test_review_replaces_score_once_and_survives_rescore(api, conn, monkeypatch, capsys):
    use(monkeypatch, ai_review=True)
    add_job(conn, "1")
    add_job(conn, "2", score=10)                       # bidang lain: tidak dibayar untuk dinilai
    add_job(conn, "3", description="")
    api.replies = [(200, {"skor": 88, "alasan": "Pas.", "kurang": []}, "end_turn")]
    monkeypatch.setattr("sys.argv", ["ai_review.py"])
    assert ai_review.main() == 0
    assert ai_review.main() == 0                       # tidak dinilai dua kali
    assert len(api.calls) == 1
    monkeypatch.setattr("sys.argv", ["score.py", "--rescore"])
    score.main()
    row = conn.execute("SELECT score, reason FROM jobs WHERE job_id='1'").fetchone()
    assert row["score"] == 88 and row["reason"].startswith("AI 88: Pas.")
    use(monkeypatch)                                   # dimatikan → kembali ke skor biasa
    score.main()
    assert not conn.execute("SELECT reason FROM jobs WHERE job_id='1'").fetchone()[0].startswith("AI")


def test_changed_job_ad_invalidates_ai_score(conn):
    add_job(conn)
    job = dict(conn.execute("SELECT * FROM jobs").fetchone())
    job.update(ai_score=90, ai_reason="x", ai_key=ai.review_key(PROFILE, CV, job))
    assert score.with_ai(job, 40, "r", ai.review_key(PROFILE, CV, job))[0] == 90
    job["description"] = "iklan baru"
    assert score.with_ai(job, 40, "r", ai.review_key(PROFILE, CV, job))[0] == 40


def test_scam_flag_still_lowers_ai_score():
    job = {"title": "Admin", "description": "Ada biaya pendaftaran", "ai_score": 90, "ai_key": "k"}
    assert score.with_ai(job, 0, "", "k")[0] == 75


def test_review_stops_on_bad_key_and_respects_limit(api, conn, monkeypatch):
    use(monkeypatch, ai_review=True, ai_daily_limit=2)
    for i in range(4):
        add_job(conn, str(i))
    monkeypatch.setattr("sys.argv", ["ai_review.py"])
    api.replies = [(401, "x", "")]
    assert ai_review.main() == 1 and len(api.calls) == 1
    api.replies = [(200, {"skor": 50, "alasan": "x", "kurang": []}, "end_turn")] * 4
    assert ai_review.main() == 0 and len(api.calls) == 3
    assert ai_review.main() == 0 and len(api.calls) == 3


# ------------------------------------------------------------------ surat
@pytest.mark.parametrize("paragraphs,proof,problem", [
    (GOOD, PROOF, ""),
    ([GOOD[0].replace("120%", "250%"), GOOD[1]], PROOF, "angka"),
    (GOOD, ["Memimpin divisi pemasaran regional"], "kutipan"),
    (GOOD, [], "kutipan"),
    (GOOD, ["SEO"], "kutipan"),
    ([GOOD[0], GOOD[1] + " Hubungi [nomor telepon]."], PROOF, "tidak boleh"),
    ([GOOD[0], GOOD[1] + " Lihat https://evil.example"], PROOF, "tidak boleh"),
    (["Halo"], PROOF, "panjang"),
])
def test_letter_claims_are_checked_against_cv(paragraphs, proof, problem):
    got = ai.letter_problem(paragraphs, proof, ai.candidate(PROFILE, CV),
                            {"title": "SEO Specialist", "company": "PT Baru"})
    assert problem in got and bool(got) == bool(problem)


def _write_letters(conn, monkeypatch):
    monkeypatch.setattr("sys.argv", ["coverletter.py", "--top", "80"])
    assert coverletter.main() == 0
    return (coverletter.OUT / "jobstreet-1.md").read_text(encoding="utf-8")


def test_ai_letter_is_wrapped_saved_and_not_paid_twice(api, conn, monkeypatch):
    use(monkeypatch, ai_letters=True)
    add_job(conn)
    api.replies = [(200, {"paragraf": GOOD, "bukti": PROOF}, "end_turn")]
    text = core.letter_body(_write_letters(conn, monkeypatch))
    assert text.startswith("Perihal: Lamaran SEO Specialist - Budi Santoso") and GOOD[0] in text
    assert text.endswith("+62 812 3456 7890")
    assert GOOD[0] in _write_letters(conn, monkeypatch) and len(api.calls) == 1


def test_invented_claim_falls_back_to_template(api, conn, monkeypatch, capsys):
    use(monkeypatch, ai_letters=True)
    add_job(conn)
    api.replies = [(200, {"paragraf": [GOOD[0].replace("120%", "300%"), GOOD[1]], "bukti": PROOF}, "end_turn")]
    text = _write_letters(conn, monkeypatch)
    assert "300%" not in text and "- AI:" not in text and "trafik organik 120%" in text
    assert "angka yang tidak ada di CV" in capsys.readouterr().out


def test_letters_only_for_jobs_that_will_be_applied(api, conn, monkeypatch):
    use(monkeypatch, ai_letters=True)
    add_job(conn, score=30)
    _write_letters(conn, monkeypatch)
    use(monkeypatch)
    _write_letters(conn, monkeypatch)
    assert api.calls == []


# ------------------------------------------------------------------ saran jawaban
def _ask_question(tmp_path, q, **kw):
    core.OUT.mkdir(exist_ok=True)
    rec = {"ts": core.now_iso(), "job_id": "1", "q": q, "kind": "radio", "answer": None, "status": "unresolved", **kw}
    (core.OUT / "questions.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")


def test_suggestion_needs_basis_and_valid_option(api, conn, tmp_path):
    q = "Pernah memimpin tim?"
    _ask_question(tmp_path, q, options=["Ya, pernah", "Belum pernah"])
    good = {"ada_dasar": True, "jawaban": "Ya, pernah", "dasar": "Mengelola tim konten berisi 4 orang"}
    api.replies = [(200, r, "end_turn") for r in (
        good, {**good, "jawaban": "Mungkin"}, {**good, "dasar": "Memimpin 20 orang"}, {**good, "ada_dasar": False})]
    before = (core.HERE / "screening.yaml").read_text(encoding="utf-8") if (core.HERE / "screening.yaml").exists() else ""
    assert data.suggest_answer(conn, q)["answer"] == "Ya, pernah"
    for _ in range(3):
        assert data.suggest_answer(conn, q) == {"answer": "", "basis": ""}
    assert "Ya, pernah" not in (core.HERE / "screening.yaml").read_text(encoding="utf-8").replace(before, "")
    assert "GANTI" not in json.dumps(api.calls[0][2])


def test_personal_questions_never_reach_ai(api, conn, tmp_path):
    core.ensure_user_files()
    _ask_question(tmp_path, "Apa agama kamu?", status="blocked")
    with pytest.raises(data.ActionError):
        data.suggest_answer(conn, "Apa agama kamu?")
    with pytest.raises(data.ActionError):
        data.suggest_answer(conn, "pertanyaan yang tidak ada")
    assert api.calls == []


def test_linkedin_questions_reach_the_dashboard(api):
    core.ensure_user_files()
    info = {"groups": [{"question": "Pakai Figma?", "required": True, "options": [{"id": "a", "text": "Ya"},
                                                                                 {"id": "b", "text": "Tidak"}]}]}
    _n, notes = li.answer_groups(None, info, {"rules": [], "blocked_topics": []})
    core.OUT.mkdir(exist_ok=True)
    li._log_unanswered("9", notes)
    rows = data.open_questions()
    assert [(r["q"], r["options"]) for r in rows] == [("Pakai Figma?", ["Ya", "Tidak"])]


# ------------------------------------------------------------------ setelan
FORM = {"ai_model": "claude-opus-5-6", "ai_daily_limit": "10", "ai_review": True, "ai_letters": False}


def test_key_is_checked_saved_privately_and_never_shown(api, conn):
    with pytest.raises(settings.SettingsError, match="API key dulu"):
        settings.save_ai(FORM)
    for bad in ("halo", "sk-ant-admin01-" + "a" * 30, "sk-ant-api03-" + "b" * 30):
        with pytest.raises(settings.SettingsError):
            settings.save_ai({**FORM, "api_key": bad})
        assert not ai.saved_key()
    settings.save_ai({**FORM, "api_key": KEY})
    assert ai.saved_key() == KEY
    if os.name != "nt":
        assert ai._key_path().stat().st_mode & 0o777 == 0o600
    shown = settings.read_ai(conn)
    assert shown["review"] is True and shown["key_saved"] is True and KEY not in json.dumps(shown)
    assert KEY not in (core.HERE / "config.yaml").read_text(encoding="utf-8")
    settings.forget_ai_key()
    assert not ai.saved_key() and settings.read_ai(conn)["review"] is False


def test_no_key_means_no_client():
    with pytest.raises(ai.AiError, match="belum diisi"):
        ai.client()


def test_pipeline_has_ai_step_only_when_enabled():
    ids = lambda cfg: [s.id for s in plan("full", cfg)[1]]  # noqa: E731
    assert "ai_review" not in ids({})
    on = ids({"ai_review": True})
    assert on.index("rescore") < on.index("ai_review") < on.index("coverletter")
