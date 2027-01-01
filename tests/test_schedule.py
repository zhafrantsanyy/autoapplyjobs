"""Tes jadwal otomatis & menunggu kuota."""
from __future__ import annotations

import sys
import threading
from datetime import datetime, timedelta, timezone

import pytest
from test_dashboard import add_app, add_job, conn, fill_setup, home  # noqa: F401  (fixture bersama)
from test_queue_logic import _batch, _jobs, env  # noqa: F401

import core
import dash_schedule as sch
import dash_settings as settings
import dashboard
from dash_runner import Runner, Step, keep_awake, plan

FRI = datetime(2027, 1, 1, 9, 30)          # Jumat
FORM = {"schedule_enabled": True, "schedule_time": "09:00", "schedule_days": list(sch.DAYS),
        "schedule_action": "search"}


class FakeRunner:
    def __init__(self):
        self.busy, self.runs = False, []

    def start(self, title, steps, done=None):
        self.runs.append((title, [s.id for s in steps]))
        self.done = done
        return True


def make(before=FRI - timedelta(hours=1), prepare=lambda _s: "", **form):
    settings.save_schedule({**FORM, **form})
    s = sch.Scheduler(FakeRunner(), prepare)
    s.arm(before)
    return s


def status(s, now=FRI):
    return s.status(core.load_config(), now)


# ------------------------------------------------------------------ isian
@pytest.mark.parametrize("raw,want", [("9:05", "09:05"), ("23:59", "23:59"), (570, "09:30"),
                                      ("24:00", ""), ("9", ""), (None, ""), (True, "")])
def test_parse_time(raw, want):
    assert sch.parse_time(raw) == want


def test_off_by_default_and_in_old_config(home):  # noqa: F811
    assert sch.options(core.load_config())["enabled"] is False
    assert sch.options({}) == {"enabled": False, "time": "09:00", "days": list(sch.DAYS), "action": "full"}


@pytest.mark.parametrize("bad", [{"schedule_time": "25:00"}, {"schedule_days": []},
                                 {"schedule_days": ["libur"]}, {"schedule_action": "approve"}])
def test_invalid_schedule_rejected(home, bad):  # noqa: F811
    with pytest.raises(settings.SettingsError):
        settings.save_schedule({**FORM, **bad})
    assert sch.options(core.load_config())["enabled"] is False


# ------------------------------------------------------------------ kapan jalan
def test_runs_once_a_day_and_records_result(home):  # noqa: F811
    s = make()
    assert not s.tick(FRI - timedelta(minutes=31))
    assert s.tick(FRI)
    assert status(s)["last"]["note"] == "Sedang berjalan"
    s._runner.done("partial")
    assert status(s)["last"]["ok"] is False and "gagal" in status(s)["last"]["note"]
    assert not s.tick(FRI + timedelta(hours=3))
    assert s.tick(FRI + timedelta(days=1))
    assert len(s._runner.runs) == 2 and s._runner.runs[0][0].startswith("Jadwal: ")


def test_missed_time_runs_later_the_same_day_even_after_restart(home):  # noqa: F811
    make()
    again = sch.Scheduler(FakeRunner(), lambda _s: "")
    assert again.tick(FRI.replace(hour=20))


def test_saving_after_the_time_waits_for_tomorrow(home):  # noqa: F811
    s = make(before=FRI)
    assert not s.tick(FRI + timedelta(hours=1))
    assert status(s)["next"] == "besok pukul 09:00"


def test_moving_the_time_later_runs_again_today(home):  # noqa: F811
    s = make()
    s.tick(FRI)
    settings.save_schedule({**FORM, "schedule_time": "15:00"})
    s.arm(FRI)
    assert status(s)["next"] == "hari ini pukul 15:00"
    assert s.tick(FRI.replace(hour=15))


def test_enabled_by_hand_does_not_fire_immediately(home):  # noqa: F811
    settings.save_schedule(FORM)
    s = sch.Scheduler(FakeRunner(), lambda _s: "")
    assert not s.tick(FRI) and not s.tick(FRI)
    assert s.tick(FRI + timedelta(days=1))


def test_only_on_chosen_days(home):  # noqa: F811
    s = make(schedule_days=["senin"])
    assert not s.tick(FRI)
    assert status(s)["next"] == "Senin pukul 09:00"
    assert s.tick(FRI + timedelta(days=3))


def test_waits_for_running_process(home):  # noqa: F811
    s = make()
    s._runner.busy = True
    assert not s.tick(FRI)
    s._runner.busy = False
    assert s.tick(FRI)


def test_disabled_never_runs(home):  # noqa: F811
    s = make(schedule_enabled=False)
    assert not s.tick(FRI) and status(s)["next"] == ""


def test_failed_preparation_is_reported_and_not_repeated(home):  # noqa: F811
    s = make(prepare=lambda _s: "Chrome bot tidak bisa dibuka")
    assert not s.tick(FRI)
    assert status(s)["last"] == {"at": "2027-01-01 09:30", "ok": False,
                                 "note": "Tidak dijalankan. Chrome bot tidak bisa dibuka"}
    assert not s.tick(FRI) and s._runner.runs == []


def test_closing_while_preparing_starts_nothing(home):  # noqa: F811
    s = make(prepare=lambda _s: s.close() or "")
    assert not s.tick(FRI)
    assert s._runner.runs == []


def test_interrupted_run_is_visible(home):  # noqa: F811
    s = make()
    s.tick(FRI)
    assert status(sch.Scheduler(FakeRunner(), None))["last"]["note"] == "Terputus sebelum selesai"


# ------------------------------------------------------------------ menyiapkan & menjalankan
def test_prepare_needs_complete_setup_and_chrome(home, monkeypatch):  # noqa: F811
    _, steps = plan("full", core.load_config(), unattended=True)
    assert dashboard.prepare_unattended(steps) == "Pengaturan belum lengkap"
    fill_setup()
    opened = []
    monkeypatch.setattr(dashboard.time, "sleep", lambda _s: None)
    monkeypatch.setattr(dashboard, "chrome_ready", lambda: bool(opened))
    monkeypatch.setattr(dashboard, "open_chrome", lambda: opened.append(1))
    assert dashboard.prepare_unattended(steps) == "" and opened == [1]
    opened.clear()
    monkeypatch.setattr(dashboard, "open_chrome", lambda: None)
    assert dashboard.prepare_unattended(steps) == "Chrome bot tidak bisa dibuka"


def test_only_unattended_full_run_waits_for_quota():
    args = lambda **k: next(s.args for s in plan("full", {}, **k)[1] if s.id == "batch_apply")  # noqa: E731
    assert "--wait-quota" in args(unattended=True) and "--wait-quota" not in args()
    assert not any("--wait-quota" in s.args for s in plan("search", {}, unattended=True)[1])


def test_runner_calls_done_with_result(home):  # noqa: F811
    (home / "a.py").write_text("print('halo')", encoding="utf-8")
    got, event = [], threading.Event()
    r = Runner()
    assert r.start("tes", [Step("a", "A", ("a.py",))], done=lambda x: (got.append(x), event.set()))
    assert event.wait(20) and got == ["ok"] and not r.busy


def test_keep_awake_is_harmless():
    with keep_awake():
        pass


# ------------------------------------------------------------------ menunggu kuota
def sent_ago(conn, n, **delta):  # noqa: F811
    at = datetime.now(timezone.utc) - timedelta(**delta)
    for i in range(n):
        core.record_application(conn, "linkedin", f"lama{at}{i}", "cv.pdf", "", "submitted", "")
        conn.execute("UPDATE applications SET applied_at=? WHERE id=(SELECT MAX(id) FROM applications)",
                     (at.isoformat(timespec="seconds"),))
    conn.commit()


@pytest.fixture
def yesterday(env, monkeypatch):  # noqa: F811
    """Kuota 2, habis oleh lamaran kemarin; 'tidur' memajukan waktu lamaran lama."""
    monkeypatch.setattr(core, "daily_cap", lambda _cfg: 2)
    naps = []

    def nap(secs):
        naps.append(secs)
        for r in env.conn.execute("SELECT id, applied_at FROM applications").fetchall():
            at = datetime.fromisoformat(r["applied_at"]) - timedelta(seconds=secs)
            env.conn.execute("UPDATE applications SET applied_at=? WHERE id=?",
                             (at.isoformat(timespec="seconds"), r["id"]))
        env.conn.commit()

    monkeypatch.setattr(sys.modules["batch_apply"].time, "sleep", nap)
    _jobs(env.conn, "jobstreet", 5)
    env.naps = naps
    return env


def test_scheduled_run_waits_then_uses_full_quota(yesterday, monkeypatch, capsys):
    sent_ago(yesterday.conn, 1, hours=23, minutes=30)
    sent_ago(yesterday.conn, 1, hours=23, minutes=20)
    rc, seen = _batch(monkeypatch, "submitted", "--wait-quota", "90")
    assert rc == 0 and len(seen) == 2              # tidak pernah lebih dari kuota
    assert 1795 <= yesterday.naps[0] <= 1805
    lines = capsys.readouterr().out.splitlines()
    i = next(i for i, x in enumerate(lines) if "menunggu kuota 24 jam" in x)
    assert lines[i].startswith("jeda ") and lines[i - 1].startswith("progres 0/2, ")


def test_no_wait_when_quota_frees_too_late(yesterday, monkeypatch):
    sent_ago(yesterday.conn, 2, hours=20)
    assert _batch(monkeypatch, "submitted", "--wait-quota", "90") == (0, [])
    assert yesterday.naps == []


def test_manual_run_never_waits(yesterday, monkeypatch):
    sent_ago(yesterday.conn, 2, hours=23, minutes=59)
    assert _batch(monkeypatch, "submitted") == (0, [])
    assert yesterday.naps == []


def test_waiting_run_keeps_attempts_within_daily_cap(yesterday, monkeypatch):
    _, seen = _batch(monkeypatch, "needs_review", "--wait-quota", "90")
    assert len(seen) == 2
