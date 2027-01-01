"""Bot tidak boleh memunculkan jendela Chrome yang sedang di-minimize (Chrome sungguhan, berjendela)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

import pytest

import apply_linkedin as li
import core
import dashboard

sync_api = pytest.importorskip("playwright.sync_api")

FORM = ("data:text/html,<title>form</title><input id=a>"
        "<button onclick=\"document.title='terkirim'\">Kirim</button>")


@pytest.fixture
def chrome(tmp_path):
    exe = "/opt/pw-browsers/chromium" if os.path.exists("/opt/pw-browsers/chromium") else dashboard.chrome_path()
    if exe is None:
        pytest.skip("tidak ada Chrome")
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") and shutil.which("openbox")):
        pytest.skip("butuh layar dan window manager")
    wm = subprocess.Popen(["openbox"], stderr=subprocess.DEVNULL) if sys.platform.startswith("linux") else None
    profile = tmp_path / "profil"
    args = [exe, "--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check",
            f"--user-data-dir={profile}"]
    if sys.platform.startswith("linux"):
        args.append("--no-sandbox")
    proc = subprocess.Popen([*args, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file = profile / "DevToolsActivePort"
        end = time.time() + 30
        while not (port_file.exists() and port_file.read_text().strip()):
            assert time.time() < end, "Chrome tidak terbuka"
            time.sleep(0.2)
        with sync_api.sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port_file.read_text().split()[0]}")
            yield browser
            try:
                browser.new_browser_cdp_session().send("Browser.close")
            except sync_api.Error:
                pass
    finally:
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        if wm:
            wm.terminate()


def _window(page) -> dict:
    return page.context.new_cdp_session(page).send("Browser.getWindowForTarget")


def _state(page) -> str:
    page.wait_for_timeout(700)      # beri waktu window manager
    return _window(page)["bounds"]["windowState"]


def test_bot_works_in_minimized_window(chrome, tmp_path):
    ctx = chrome.contexts[0]
    first = ctx.pages[0] if ctx.pages else ctx.wait_for_event("page")
    first.context.new_cdp_session(first).send("Browser.setWindowBounds", {
        "windowId": _window(first)["windowId"], "bounds": {"windowState": "minimized"}})
    assert _state(first) == "minimized"

    for i in range(3):
        page = core.open_tab(chrome)
        assert _state(page) == "minimized"
        page.goto(FORM)
        page.fill("#a", "x")
        page.click("button", timeout=8000)
        assert page.title() == "terkirim"
        for n in range(2):
            shot = tmp_path / f"{i}-{n}.png"
            core.capture(page, shot)
            assert shot.read_bytes().startswith(b"\x89PNG")
        assert _state(page) == "minimized"

    core.show_tab(page)             # login/captcha: jendela harus muncul
    assert _state(page) == "normal"


def test_open_tab_falls_back_to_new_page():
    class Ctx:
        def new_page(self):
            return "PAGE"

    class Browser:
        contexts = [Ctx()]

        def new_browser_cdp_session(self):
            raise RuntimeError("tidak didukung")

    assert core.open_tab(Browser()) == "PAGE"


def test_linkedin_submit_works_in_minimized_window(chrome, tmp_path, monkeypatch):
    ctx = chrome.contexts[0]
    first = ctx.pages[0] if ctx.pages else ctx.wait_for_event("page")
    first.context.new_cdp_session(first).send("Browser.setWindowBounds", {
        "windowId": _window(first)["windowId"], "bounds": {"windowState": "minimized"}})
    ctx.route("https://www.linkedin.com/**", lambda r: r.fulfill(content_type="text/html", body=(
        "<button onclick=\"document.body.innerHTML='<h2>Application sent</h2>'\">Submit application</button>")))
    monkeypatch.setattr(li, "OUT", tmp_path)
    page = core.open_tab(chrome)
    page.goto("https://www.linkedin.com/jobs/view/123456/")
    conn = core.connect(tmp_path / "jobs.db")
    conn.execute("INSERT INTO jobs (portal, job_id, title, status) VALUES ('linkedin','123456','T','scored')")
    core.record_application(conn, "linkedin", "123456", "cv.pdf", "", "queued")
    conn.commit()
    assert li.cmd_approve(chrome, conn, "123456", cfg={"daily_apply_limit": 5}) == 0
    assert core.processed_result(conn, "linkedin", "123456") == "submitted"
    assert _state(first) == "minimized"


def _front_app() -> str:
    """Aplikasi yang sedang di depan di Mac (lsappinfo tidak butuh izin Accessibility)."""
    def info(*args):
        return subprocess.run(["lsappinfo", *args], capture_output=True, text=True, check=True).stdout

    return info("info", "-only", "name", info("front").strip())


@pytest.mark.skipif(sys.platform != "darwin", reason="khusus Mac")
@pytest.mark.parametrize("state", ["normal", "minimized"])
def test_bot_never_takes_focus_on_mac(chrome, tmp_path, state):
    """Pengguna bekerja di aplikasi lain; bot membuka, mengisi, memotret, dan menutup tab."""
    ctx = chrome.contexts[0]
    first = ctx.pages[0] if ctx.pages else ctx.wait_for_event("page")
    if state == "minimized":
        first.context.new_cdp_session(first).send("Browser.setWindowBounds", {
            "windowId": _window(first)["windowId"], "bounds": {"windowState": "minimized"}})
        first.wait_for_timeout(1500)
    subprocess.run(["open", "-a", "Finder"], check=True)
    first.wait_for_timeout(1500)
    assert "Finder" in _front_app()
    for i in range(3):
        page = core.open_tab(chrome)
        seen = [_front_app()]
        page.goto(FORM)
        page.fill("#a", "x")
        page.click("button", timeout=8000)
        seen.append(_front_app())
        core.capture(page, tmp_path / f"{i}.png")
        page.close()
        first.wait_for_timeout(700)
        seen.append(_front_app())
        assert all("Finder" in s for s in seen), seen
        assert _state(first) == state
