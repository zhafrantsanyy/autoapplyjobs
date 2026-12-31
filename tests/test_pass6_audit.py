"""Tes pass-6: edge audit (validasi core, notifikasi, housekeeping, followup, report)."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

import core
import discover as disc
import followup
import housekeeping
import notify
import report


def _clean_profile():
    return {"nama": "Budi", "email": "budi@example.id", "telepon": "+628123456"}


def _clean_screen():
    return {
        "expected_salary_text": "Rp 10 million",
        "years_experience_text": "2 years",
        "qualification_text": "Bachelor Degree (S1)",
        "rules": [{"match": "gaji", "value": "10000000"}],
        "blocked_topics": ["driver'?s license"],
    }


def test_core_validation_missing_is_config_not_placeholder(monkeypatch, capsys):
    details = core.validate_setup_details({"nama": "", "email": "budi@example.id", "telepon": "1"},
                                          _clean_screen(), {"portals": ["linkedin"]})
    assert any(k == "config" and "nama" in msg for k, msg in details)
    monkeypatch.setenv("AUTOAPPLY_ALLOW_PLACEHOLDERS", "1")
    # placeholder boleh dilewati, tapi field kosong (config) tetap menggagalkan
    assert core.preflight_ok({"nama": "", "email": "budi@example.id", "telepon": "1"},
                             _clean_screen(), {"portals": ["linkedin"]}) is False
    capsys.readouterr()

    # placeholder murni tetap boleh dilewati
    assert core.preflight_ok({"nama": "Nama Lengkap Kamu", "email": "budi@example.id", "telepon": "1"},
                             _clean_screen(), {"portals": ["linkedin"]}) is True
    capsys.readouterr()


def test_core_validation_blocked_topics_and_empty_match():
    p = _clean_profile()
    bad1 = dict(_clean_screen(), blocked_topics="abc")
    assert any("harus berupa list" in m for _, m in core.validate_setup_details(p, bad1))

    bad2 = dict(_clean_screen(), blocked_topics=[""])
    assert any("kosong" in m for _, m in core.validate_setup_details(p, bad2))

    bad3 = dict(_clean_screen(), rules=[{"match": "  ", "value": "x"}])
    assert any("'match' kosong" in m for _, m in core.validate_setup_details(p, bad3))


def test_core_salary_more_cases():
    assert core.salary_digits("Rp 8M") == "8000000"
    assert core.parse_salary_idr("EUR 4000 per month") is None
    assert core.parse_salary_idr("GBP 3000") is None
    assert core.parse_salary_idr("Rp 8 juta per year") == (8_000_000 // 12, 8_000_000 // 12)
    assert core.parse_salary_idr("2024-2025") is None
    assert core.parse_salary_idr("Gaji Rp 5.000.000 + bonus 500.000") == (5_000_000, 5_000_000)
    # "annual leave" bukan penanda gaji tahunan
    assert core.parse_salary_idr("Rp 10 juta/bulan, annual leave 12 hari") == (10_000_000, 10_000_000)


def test_core_phrase_variants_symmetric():
    assert core.phrase_any_in("internship", "Marketing Intern") is True
    assert core.phrase_any_in("parttime", "Part Time Admin") is True
    assert core.phrase_any_in("freelancer", "Freelance Designer") is True


def test_discover_must_include_variants():
    cfg = {"exclude_title": [], "must_include_title": ["internship"]}
    assert disc.excluded("Marketing Intern", cfg) is False
    assert disc.excluded("Marketing Internship", cfg) is False
    assert disc.excluded("Graphic Designer", cfg) is True


def test_followup_naive_now_does_not_crash():
    now_naive = datetime(2026, 12, 31, 12, 0, 0)
    rows = [{"portal": "linkedin", "job_id": "1", "applied_at": "2026-12-20T00:00:00+00:00",
             "title": "SEO", "company": "PT A"}]
    due = followup.due_followups(rows, days=7, now=now_naive)
    assert len(due) == 1 and due[0]["job_id"] == "1"
    en = followup.template({"days_since_applied": 5}, "en")
    assert "the position I applied for" in en and "your company" in en
    assert "posisi yang saya lamar" not in en


def test_notify_requires_both_env_and_checks_ok(monkeypatch):
    class Resp:
        def __init__(self, payload, code=200):
            self.status_code = code
            self._payload = payload

        def json(self):
            return self._payload

    calls = []

    def fake_post(url, json=None, timeout=10):
        calls.append(json)
        return Resp({"ok": False})

    monkeypatch.setattr(notify.requests, "post", fake_post)
    assert notify.send_telegram("hi", token=" T ", chat_id=" C ") is False  # ok False
    # token ada tapi chat id kosong → tidak mengirim
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "T")
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert notify.send_telegram("hi") is False
    assert len(calls) == 1

    monkeypatch.setattr(notify.requests, "post", lambda *a, **k: Resp({"ok": True}))
    assert notify.send_telegram("hi", token="T", chat_id="C") is True


def test_housekeeping_dry_run_is_read_only(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(core, "DB", tmp_path / "tidak_ada.db")
    monkeypatch.setattr(core, "OUT", tmp_path / "out")
    monkeypatch.setattr(sys, "argv", ["housekeeping.py", "--archive-stale-days", "30", "--dry-run"])
    assert housekeeping.main() == 0
    assert not (tmp_path / "tidak_ada.db").exists()   # tidak membuat/migrasi DB
    assert "akan diarsipkan: 0" in capsys.readouterr().out


def test_housekeeping_prune_safety(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    target = out / "a.png"
    target.write_bytes(b"x")
    os.utime(target, (0, 0))
    # symlink tidak boleh dihapus/diikuti
    link = out / "link.png"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        link = None
    try:
        housekeeping.prune_screenshots(out, days=-1)
        raise AssertionError("seharusnya error")
    except ValueError:
        pass
    removed = housekeeping.prune_screenshots(out, days=1, now=datetime.now(timezone.utc))
    assert "a.png" in removed and not target.exists()
    if link is not None:
        assert "link.png" not in removed


def test_report_handles_null_keys_and_directory_questions(tmp_path):
    conn = core.connect(tmp_path / "jobs.db")
    conn.execute("INSERT INTO jobs (portal, job_id, title, status) VALUES ('linkedin', '1', 'X', NULL)")
    conn.execute("INSERT INTO applications (portal, job_id, result, applied_at)"
                 " VALUES (NULL, '1', NULL, '2026-12-31T00:00:00+00:00')")
    conn.commit()
    rep = report.db_report(conn, {"daily_apply_limit": 5})
    assert rep["jobs_by_portal_status"].get("linkedin:") == 1
    assert rep["applications_by_result"].get(":") == 1
    d = tmp_path / "questions.jsonl"
    d.mkdir()
    assert report.question_stats(d) == []


def test_export_roundtrip_includes_skipped_and_new_results(tmp_path, monkeypatch):
    import export_tracker

    db = tmp_path / "jobs.db"
    monkeypatch.setattr(core, "DB", db)
    monkeypatch.setattr(export_tracker, "DB", db)
    conn = core.connect(db)
    conn.execute("INSERT INTO jobs (portal, job_id, title, company, url, status, score)"
                 " VALUES ('linkedin','1','=HYPERLINK(\"x\")','PT A','javascript:alert(1)','scored', 80)")
    core.record_application(conn, "linkedin", "1", "cv.pdf", "", "skipped", "dealbreaker")
    conn.commit()
    out = tmp_path / "tracker.xlsx"
    monkeypatch.setattr(export_tracker, "OUT", out)
    export_tracker.main()
    assert out.exists()
    from openpyxl import load_workbook

    wb = load_workbook(out)
    ws = wb["Applications"]
    titles = [ws.cell(row=r, column=5).value for r in range(2, ws.max_row + 1)]
    assert any(isinstance(t, str) and t.startswith("'=") for t in titles)  # formula dinetralkan
    links = [ws.cell(row=r, column=11).value for r in range(2, ws.max_row + 1)]
    assert all(not (str(v or "").startswith("javascript")) for v in links)
