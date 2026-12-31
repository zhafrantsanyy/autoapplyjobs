"""Tes pass-4: quickstart, tailor, followup, notify, housekeeping, tracker, preflight."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

import yaml

import core
import followup
import housekeeping
import jobstreet_apply as jsa
import notify
import quickstart
import tailor
import tracker

NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)


def _quick_answers() -> dict:
    return {
        "nama": "Budi Santoso",
        "email": "budi@example.id",
        "telepon": "+628123456789",
        "tahun_pengalaman": 3,
        "level": "mid",
        "target_roles": ["SEO Specialist", "Digital Marketing"],
        "skills": ["SEO", "Python", "SQL"],
        "lokasi_diterima": ["Jakarta", "Remote"],
        "salary_min_idr": 7000000,
        "cover_letter_language": "en",
        "headline": "SEO Specialist & Digital Marketer",
        "summary": "SEO specialist dengan pengalaman 3 tahun di agency dan e-commerce.",
        "relevant_experience": "Meningkatkan trafik organik 120% dalam 6 bulan.",
        "university": "Universitas Indonesia",
        "current_company": "PT Maju Jaya",
        "current_title": "SEO Specialist",
        "current_location": "Bandung, Indonesia",
        "qualification": "Bachelor Degree (S1)",
        "salary_text": "Rp 12 million",
        "current_salary": "Rp 9 million",
        "major": "Manajemen",
        "linkedin_url": "https://www.linkedin.com/in/budi",
        "github_url": "",
        "portfolio_url": "",
        "notice_period": "1 month", "nationality": "Indonesian citizen", "work_permit": "Yes",
        "english_level": "Advanced", "indonesian_level": "Native",
        "willing_relocate": "No", "willing_onsite": "Yes", "willing_overtime": "Yes", "willing_travel": "Yes",
    }


PROFILE_FIXTURE = """# PROFIL PELAMAR
nama: "Nama Lengkap Kamu"
email: "emailkamu@gmail.com"
telepon: "+62 8xx xxxx xxxx"
cv_dir: "cv"
# Posisi yang kamu incar
target_roles:
  - ai automation
  - seo specialist
tahun_pengalaman: 2
level: "mid"
skills:
  - python
  - sql
lokasi_diterima:
  - jakarta
  - remote
gaji_minimum: 0
dealbreaker:
  - "intern"
"""

SCREEN_FIXTURE = """default_action: stop
positive_fallback: false
expected_salary_text: "Rp 10 million"
years_experience_text: "2 years"
qualification_text: "Bachelor Degree (S1)"
rules:
  - match: "^headline$|linkedin headline"
    value: "GANTI: headline LinkedIn kamu (mis. Digital Marketing & AI Operations)"
  - match: "^summary$|profile summary"
    value: "GANTI: ringkasan profil 2-3 kalimat — pengalaman, keahlian utama, domisili, dan ketersediaan kerja."
  - match: "linkedin url"
    value: "https://www.linkedin.com/in/USERNAME"
  - match: "github url"
    value: "https://github.com/USERNAME"
  - match: "portfolio url"
    value: "https://example.com"
  - match: "describe your relevant experience"
    value: "GANTI: satu kalimat tentang pengalaman paling relevan kamu."
  - match: "^school"
    value: "NAMA UNIVERSITASMU"
  - match: "current company"
    value: "NAMA PERUSAHAAN SEKARANG"
  - match: "current title"
    value: "JABATAN SEKARANG"
  - match: "current location"
    value: "Jakarta, Indonesia"
  - match: "current salary"
    value: "IDR 10000000 per month"
"""


def test_quickstart_apply_answers_clears_all_placeholders():
    profile_text = (core.TEMPLATE_DIR / "profile.yaml").read_text(encoding="utf-8")
    screen_text = (core.TEMPLATE_DIR / "screening.yaml").read_text(encoding="utf-8")
    new_p, new_s = quickstart.apply_answers(profile_text, screen_text, _quick_answers())

    p = yaml.safe_load(new_p)
    s = yaml.safe_load(new_s)
    assert p["nama"] == "Budi Santoso"
    assert p["email"] == "budi@example.id"
    assert p["tahun_pengalaman"] == 3
    assert p["cover_letter_language"] == "en"
    assert p["target_roles"] == ["SEO Specialist", "Digital Marketing"]
    assert p["skills"] == ["SEO", "Python", "SQL"]
    assert p["lokasi_diterima"] == ["Jakarta", "Remote"]
    assert p["gaji_minimum"] == 7000000
    # komentar lain di profile tetap ada
    assert "PROFIL PELAMAR" in new_p
    assert "Posisi yang kamu incar" in new_p

    assert s["expected_salary_text"] == "Rp 12.000.000"
    assert s["years_experience_text"] == "3 years"
    assert "GANTI:" not in new_s
    assert "NAMA UNIVERSITASMU" not in new_s
    assert "USERNAME" not in new_s
    assert "NAMA PERUSAHAAN SEKARANG" not in new_s
    values = [str(r.get("value")) for r in s["rules"]]
    assert "Manajemen" in values and "Bandung, Indonesia" in values
    assert jsa.match_rule("What is your desired salary?", s) == "Rp 12.000.000"
    assert jsa.match_rule("Berapa gaji kamu saat ini?", s) == "Rp 9.000.000"
    assert "Universitas Indonesia" in values
    assert "PT Maju Jaya" in values
    assert "budi@example.id" not in new_s  # email pribadi tidak bocor ke screening
    problems = core.validate_setup(p, s, core.load_config())
    assert problems == []


def test_quickstart_scalar_and_list_helpers():
    text = "# komentar\nfoo: \"lama\"  # inline\ndaftar:\n  - a\n  - b\nbar: 1\n"
    out = quickstart._replace_scalar(text, "foo", "baru")
    assert 'foo: "baru"' in out and "# komentar" in out and "bar: 1" in out
    out2 = quickstart._replace_scalar(out, "key_baru", 42)
    assert "key_baru: 42" in out2
    out3 = quickstart._replace_list(out2, "daftar", ["x", "y z"])
    parsed = yaml.safe_load(out3)
    assert parsed["daftar"] == ["x", "y z"]
    assert parsed["bar"] == 1
    # list dengan komentar di dalam blok & flow list
    src = "daftar:\n  - a\n  # komentar\n  - b\nbar: 1\n"
    out4 = quickstart._replace_list(src, "daftar", ["c"])
    assert yaml.safe_load(out4)["daftar"] == ["c"]
    src2 = "daftar: [a, b]  # flow\nbar: 1\n"
    out5 = quickstart._replace_list(src2, "daftar", ["d", "e"])
    assert yaml.safe_load(out5)["daftar"] == ["d", "e"]
    # nilai dengan # (mis. C#) tidak boleh menghasilkan duplikat key
    out6 = quickstart._replace_scalar("skill: \"lama\"\n", "skill", "C#")
    assert yaml.safe_load(out6) == {"skill": "C#"}
    # angka format Indonesia untuk gaji minimum
    p2 = quickstart.fill_profile_text("gaji_minimum: 0\n", {"salary_min_idr": "7.000.000"})
    assert yaml.safe_load(p2)["gaji_minimum"] == 7000000


def test_tailor_analyze_matched_gaps_and_report():
    job = ("We need JavaScript, SEO, Docker and Python for our marketing analytics team. "
           "Experience with Tableau is a plus.")
    cv = "Skills: JS, SEO, Python, Google Analytics. Built dashboards with JS and SEO."
    res = tailor.analyze(job, cv)
    assert "javascript" in res["matched"]          # alias JS <-> JavaScript
    assert "seo" in res["matched"] and "python" in res["matched"]
    assert "docker" in res["not_evidenced"]
    assert "tableau" in res["not_evidenced"]
    assert "javascript" not in res["not_evidenced"]
    assert any("docker" in q.lower() for q in res["questions"])
    report = tailor.render_report("SEO Specialist", "PT A", res)
    assert "## Sudah ada di CV" in report
    assert "## Belum terlihat di CV" in report
    assert "docker" in report and "Saran saja" in report


def test_followup_due_and_templates():
    rows = [
        ("jobstreet", "1", (NOW - timedelta(days=10)).isoformat(), "SEO Specialist", "PT A", "u1"),
        ("linkedin", "2", (NOW - timedelta(days=2)).isoformat(), "Dev", "PT B", "u2"),
        ("linkedin", "3", "bukan-tanggal", "X", "Y", "u3"),
    ]
    due = followup.due_followups(rows, days=7, now=NOW)
    assert len(due) == 1
    assert due[0]["job_id"] == "1"
    assert due[0]["days_since_applied"] == 10

    idt = followup.template(due[0], "id")
    assert "Perihal: Follow-up lamaran — SEO Specialist" in idt
    assert "Tim Rekrutmen PT A" in idt
    assert "Hormat saya" in idt
    ent = followup.template(due[0], "en")
    assert "Dear PT A Hiring Team," in ent
    assert "Kind regards" in ent
    assert "Hormat" not in ent
    assert followup.due_followups([], days=7, now=NOW) == []


def test_notify_message_and_send(monkeypatch):
    rep = {
        "quota": {"used_24h": 2, "cap": 20, "remaining": 18},
        "linkedin_waiting": 1, "cvs": 2,
        "jobs_by_portal_status": {"linkedin:scored": 3},
        "applications_by_result": {"linkedin:submitted": 2},
        "top_jobs": [{"score": 88, "title": "SEO Specialist", "company": "PT A", "portal": "linkedin"}],
    }
    msg = notify.build_message(rep, [("unresolved", "Unknown question?", 2)])
    assert "2/20" in msg
    assert "SEO Specialist" in msg
    assert "Unknown question?" in msg
    assert "Antrean LinkedIn: 1" in msg
    long_msg = notify.build_message(rep, [("unresolved", "x" * 200, 1)] * 50)
    assert len(long_msg) <= notify.MAX_LEN

    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert notify.send_telegram("hi") is False

    captured = {}

    class Resp:
        status_code = 200

        def json(self):
            return {"ok": True}

    def fake_post(url, json=None, timeout=10):
        captured["url"] = url
        captured["json"] = json
        return Resp()

    monkeypatch.setattr(notify.requests, "post", fake_post)
    assert notify.send_telegram("hi", token="T123", chat_id="C9") is True
    assert "botT123/sendMessage" in captured["url"]
    assert captured["json"]["chat_id"] == "C9"
    assert captured["json"]["text"] == "hi"


def test_notify_send_handles_exception(monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("network down")

    monkeypatch.setattr(notify.requests, "post", boom)
    assert notify.send_telegram("hi", token="T", chat_id="C") is False


def test_housekeeping_archive_and_prune(tmp_path):
    conn = core.connect(tmp_path / "jobs.db")
    old = (NOW - timedelta(days=40)).isoformat(timespec="seconds")
    recent = (NOW - timedelta(days=2)).isoformat(timespec="seconds")
    conn.execute("INSERT INTO jobs (portal, job_id, title, status, last_seen)"
                 " VALUES ('linkedin','old','A','scored',?)", (old,))
    conn.execute("INSERT INTO jobs (portal, job_id, title, status, last_seen)"
                 " VALUES ('linkedin','new','B','scored',?)", (recent,))
    conn.execute("INSERT INTO jobs (portal, job_id, title, status, last_seen)"
                 " VALUES ('linkedin','applied','C','scored',?)", (old,))
    conn.commit()
    core.record_application(conn, "linkedin", "applied", "cv.pdf", "", "submitted", "")
    conn.commit()

    n = housekeeping.archive_stale(conn, days=30, now=NOW)
    assert n == 1
    statuses = dict(conn.execute("SELECT job_id, status FROM jobs").fetchall())
    assert statuses == {"old": "archived", "new": "scored", "applied": "scored"}

    out = tmp_path / "out"
    out.mkdir()
    old_png = out / "a.png"
    old_png.write_bytes(b"x")
    os.utime(old_png, (NOW.timestamp() - 20 * 86400, NOW.timestamp() - 20 * 86400))
    new_png = out / "b.png"
    new_png.write_bytes(b"x")
    os.utime(new_png, (NOW.timestamp() - 2 * 86400, NOW.timestamp() - 2 * 86400))

    removed_dry = housekeeping.prune_screenshots(out, days=14, now=NOW, dry_run=True)
    assert removed_dry == ["a.png"] and old_png.exists()
    removed = housekeeping.prune_screenshots(out, days=14, now=NOW)
    assert removed == ["a.png"] and not old_png.exists() and new_png.exists()


def test_tracker_safety_and_maps():
    assert tracker.safe_text(" \t=SUM(A1)") == "' \t=SUM(A1)"
    assert tracker.safe_text("\x00+1") == "'+1"
    assert tracker.safe_text("-hello") == "'-hello"
    assert tracker.safe_text("normal") == "normal"
    assert tracker.safe_text(None) == ""
    assert tracker.safe_url("javascript:alert(1)") == ""
    assert tracker.safe_url("https://x/1") == "https://x/1"
    assert tracker.hyperlink_formula("javascript:alert(1)") == ""
    assert tracker.hyperlink_formula("https://x/1") == '=HYPERLINK("https://x/1","Buka")'
    for r in tracker.TRACKED_RESULTS:
        assert r in tracker.TAMPIL and r in tracker.TAHAP


def test_preflight_handles_yaml_error(monkeypatch, capsys):
    import preflight

    def boom():
        raise ValueError("YAML rusak")

    monkeypatch.setattr(core, "load_profile", boom)
    monkeypatch.setattr(sys, "argv", ["preflight.py"])
    assert preflight.main() == 1
    assert "GAGAL membaca" in capsys.readouterr().err


def test_preflight_check_db_uses_core_columns(tmp_path, monkeypatch, capsys):
    import preflight

    db = tmp_path / "jobs.db"
    monkeypatch.setattr(core, "DB", db)
    monkeypatch.setattr(core, "load_profile", lambda: {"nama": "A", "email": "a@b.id", "telepon": "1"})
    monkeypatch.setattr(core, "load_screen", lambda: {
        "expected_salary_text": "Rp 10 million", "years_experience_text": "2 years",
        "qualification_text": "S1", "rules": [], "blocked_topics": []})
    monkeypatch.setattr(core, "load_config", lambda: {"portals": ["linkedin"]})
    monkeypatch.setattr(sys, "argv", ["preflight.py", "--check-db"])
    assert preflight.main() == 0
    out = capsys.readouterr().out
    assert "DB OK" in out and "preflight OK" in out
