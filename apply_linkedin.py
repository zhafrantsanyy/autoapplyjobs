#!/usr/bin/env python3
"""LinkedIn Easy Apply — mode queue: siapkan sampai Review, submit hanya setelah approve.

Alur terverifikasi (Lalamove, 6 halaman):
  1/6 Contact info  → sudah terisi dari profil
  2/6 Resume        → pilih CV; kalau yang match belum ada, upload PDF-nya
  3..5/6 Pertanyaan → dijawab dari screening.yaml; tak dikenal = STOP (tab dibiarkan terbuka)
  6/6 Review        → berhenti di sini, menunggu --approve

Pakai:
    .venv/bin/python apply_linkedin.py --probe 10 --min-score 50   # tandai yang Easy Apply
    .venv/bin/python apply_linkedin.py --queue 3 --min-score 50    # siapkan sampai Review
    .venv/bin/python apply_linkedin.py --list                      # antrean menunggu approve
    .venv/bin/python apply_linkedin.py --approve 4494604893        # kirim
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
from pathlib import Path

import yaml
from playwright.sync_api import sync_playwright

import jobstreet_apply as jsa

HERE = Path(__file__).resolve().parent


def _my_email() -> str:
    """Email pelamar dari profile.yaml (dipakai untuk dropdown email LinkedIn)."""
    try:
        return str((yaml.safe_load((HERE / "profile.yaml").read_text()) or {}).get("email") or "")
    except Exception:  # noqa: BLE001
        return ""
DB = HERE / "data" / "jobs.db"
OUT = HERE / "out"
CV_DIR = HERE / "cv"

CV_TOKENS = {
    "cv-ai-automation.pdf": ["AI_Automation", "AI-Automation", "Automation"],
    "cv-ai-engineer.pdf": ["AI_Engineer", "AI-Engineer"],
    "cv-seo.pdf": ["SEO"],
    "cv-ai-marketing.pdf": ["AI_Marketing", "AI-Marketing", "Marketing"],
}

JS_INFO = """
(() => {
  const clean = (s) => (s || "").replace(/\\s+/g, " ").trim();
  const prog = clean(document.body.innerText).match(/\\d+\\s*\\/\\s*\\d+\\s*pages?/i);
  const radios = [...document.querySelectorAll("input[type=radio]")]
    .filter((r) => r.offsetParent !== null)
    .map((r) => ({ id: r.id, aria: r.getAttribute("aria-label") || "", checked: r.checked }));
  const selects = [...document.querySelectorAll("select")]
    .filter((s) => s.offsetParent !== null)
    .map((s) => ({
      id: s.id, value: s.value,
      label: clean((document.querySelector(`label[for='${s.id}']`) || {}).innerText || ""),
      options: [...s.options].map((o) => o.text).slice(0, 30),
    }));
  const blanks = [...document.querySelectorAll("input[type=text], input[type=tel], textarea")]
    .filter((i) => i.offsetParent !== null && i.required && !(i.value || "").trim())
    .map((i) => `${i.tagName}:${i.getAttribute("aria-label") || i.getAttribute("placeholder") || i.id}`);
  const buttons = [...document.querySelectorAll("button")]
    .filter((b) => b.offsetParent !== null)
    .map((b) => ({ text: clean(b.innerText), aria: b.getAttribute("aria-label") || "", disabled: b.disabled }))
    .filter((b) => b.text || b.aria);
  const texts = [...document.querySelectorAll("input[type=text], textarea")]
    .filter((i) => i.offsetParent !== null)
    .map((i) => ({ id: i.id, tag: i.tagName, aria: i.getAttribute("aria-label") || "",
                   value: (i.value || ""), required: !!i.required }));
  const groups = {};
  [...document.querySelectorAll("input[type=radio]")].filter((r) => r.offsetParent !== null).forEach((r) => {
    const q = r.getAttribute("aria-label") || r.name || "?";
    let p = r.parentElement, t = "";
    for (let i = 0; i < 3 && p; i++) {
      t = clean(p.innerText || "");
      if (t) break;
      p = p.parentElement;
    }
    (groups[q] = groups[q] || []).push({ id: r.id, text: t.slice(0, 40) });
  });
  return JSON.stringify({
    progress: prog ? prog[0] : "", radios, selects, blanks, buttons, texts,
    groups: Object.entries(groups).map(([q, opts]) => ({ question: q, options: opts })),
    heading: clean((document.querySelector("h2, h3") || {}).innerText || "").slice(0, 80),
  });
})()
"""


def shot(page, name: str) -> str:
    OUT.mkdir(exist_ok=True)
    p = OUT / f"{name}.png"
    try:
        page.screenshot(path=str(p), timeout=8000, animations="disabled")
    except Exception as exc:  # noqa: BLE001
        print(f"   (screenshot dilewati: {str(exc)[:60]})", flush=True)
    return str(p)


def click_any(page, selectors, wait: int = 3000, tries: int = 2) -> bool:
    for _ in range(tries):
        for sel in selectors:
            loc = page.locator(sel)
            try:
                n = loc.count()
            except Exception:  # noqa: BLE001
                continue
            for i in range(min(n, 4)):
                el = loc.nth(i)
                try:
                    if el.is_visible() and el.is_enabled():
                        el.click(timeout=8000)
                        page.wait_for_timeout(wait)
                        return True
                except Exception:  # noqa: BLE001
                    continue
        page.wait_for_timeout(1500)
    return False


def open_job(page, job_id: str) -> None:
    page.goto(f"https://www.linkedin.com/jobs/view/{job_id}/",
              wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(4000)


def start_easy_apply(page) -> bool:
    return click_any(page, ("button:has-text('Easy Apply')", "button[aria-label*='Easy Apply']"), wait=4000)


def page_info(page) -> dict:
    return json.loads(page.evaluate(JS_INFO))


def pick_resume(page, info: dict, cv_key: str) -> str:
    tokens = [t.lower() for t in CV_TOKENS.get(cv_key, [cv_key])]

    def match_radio(items):
        for r in items or []:
            aria = (r.get("aria") or "").lower()
            if any(t in aria for t in tokens):
                return r
        return None

    hit = match_radio(info.get("radios"))
    if hit:
        try:
            page.locator(f"input[id='{hit['id']}']").check(force=True)
            page.wait_for_timeout(1200)
            return f"dipilih: {hit['aria']}"
        except Exception:  # noqa: BLE001
            pass

    cv_path = CV_DIR / cv_key
    if not cv_path.exists():
        return f"CV {cv_key} tidak ada"

    click_any(page, ("button:has-text('Upload resume')", "label:has-text('Upload resume')"), wait=2500)
    for i in range(page.locator("input[type=file]").count()):
        inp = page.locator("input[type=file]").nth(i)
        accept = (inp.get_attribute("accept") or "").lower()
        if "pdf" in accept or "doc" in accept or not accept:
            try:
                inp.set_input_files(str(cv_path))
                page.wait_for_timeout(9000)
                info2 = page_info(page)
                hit2 = match_radio(info2.get("radios"))
                if hit2:
                    page.locator(f"input[id='{hit2['id']}']").check(force=True)
                    page.wait_for_timeout(1200)
                    return f"diunggah+dipilih: {hit2['aria']}"
                return f"diunggah: {cv_path.name}"
            except Exception as exc:  # noqa: BLE001
                return f"gagal unggah: {str(exc)[:60]}"
    return "input file tidak ketemu"


SYSTEM_DEFAULTS = {
    "select language": ["english", "bahasa indonesia"],
    "country code": ["indonesia"],
}


def answer_selects(page, info: dict, screen: dict) -> tuple[int, list[str]]:
    answered, unresolved = 0, []
    for sel in info.get("selects") or []:
        label = sel.get("label") or ""
        low = label.lower()
        if not label or "phone country" in low:
            continue
        if "email" in low.replace("-", "").replace(" ", ""):
            # dropdown "E-Mail-Adresse": pilih email milik pelamar (kalau belum terisi)
            if "@" in (sel.get("value") or ""):
                continue
            opts = sel.get("options") or []
            memilik = next((o for o in opts if "@" in o and _my_email() and o.lower() == _my_email().lower()), None) \
                or next((o for o in opts if "@" in o), None)
            if memilik:
                try:
                    page.locator(f"select[id='{sel['id']}']").select_option(label=memilik)
                    answered += 1
                except Exception:  # noqa: BLE001
                    unresolved.append("[select] gagal isi email")
            continue

        # field sistem (bukan pertanyaan employer)
        for key, cands in SYSTEM_DEFAULTS.items():
            if key in low:
                # jangan utak-atik kalau sudah terisi (mis. Select language = en_US)
                if (sel.get("value") or "").strip():
                    break
                opt = None
                for cand in cands:
                    opt = jsa.pick_option(sel.get("options") or [], cand)
                    if opt:
                        break
                if opt:
                    try:
                        page.locator(f"select[id='{sel['id']}']").select_option(label=opt)
                        answered += 1
                    except Exception:  # noqa: BLE001
                        unresolved.append(f"[select] gagal isi sistem: {label[:60]}")
                else:
                    unresolved.append(f"[select] default sistem tidak ada: {label[:60]}")
                break
        else:
            want = jsa.match_rule(label, screen)
            if not want:
                unresolved.append(f"[select] {label[:80]}")
                continue
            opt = None
            for cand in jsa.answer_candidates(want):
                opt = jsa.pick_option(sel.get("options") or [], cand)
                if opt:
                    break
            if opt:
                try:
                    page.locator(f"select[id='{sel['id']}']").select_option(label=opt)
                    answered += 1
                except Exception:  # noqa: BLE001
                    unresolved.append(f"[select] gagal isi: {label[:60]}")
            else:
                unresolved.append(f"[select] opsi '{want}' tidak ada: {label[:60]}")
    return answered, unresolved


BRIEF_DIR = OUT / "briefs"


def company_brief(company: str) -> str:
    """Ringkasan hasil riset perusahaan, disimpan di out/briefs/<slug>.md."""
    slug = "".join(ch if ch.isalnum() else "-" for ch in (company or "").lower()).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    p = BRIEF_DIR / f"{slug}.md"
    return p.read_text().strip() if p.exists() else ""


def fill_texts(page, info: dict, screen: dict, letter: str, company: str = "") -> tuple[int, list[str]]:
    """Isi input teks pendek dari aturan; textarea esai dari surat lamaran lowongan ini."""
    answered, unresolved = 0, []
    paras = [p.strip() for p in (letter or "").split("\n") if p.strip()]
    opening = next((p for p in paras if len(p) > 60 and not p.startswith(("-", "#"))), "")
    bullets = " ".join(p.lstrip("-• ").strip() for p in paras if p.startswith(("-", "•")))
    fit_text = (bullets or opening)[:900]

    for f in info.get("texts") or []:
        aria = (f.get("aria") or "").strip()
        if not aria or (f.get("value") or "").strip():
            continue
        low = aria.lower()

        if f.get("tag") == "TEXTAREA":
            if any(k in low for k in ("know about us", "about our company", "tentang kami",
                                      "tentang perusahaan", "know about our")):
                body = company_brief(company)
            elif any(k in low for k in ("good fit", "why should", "cocok", "kelebihan")):
                body = fit_text
            elif any(k in low for k in ("why do you want", "why join", "alasan", "tertarik")):
                body = opening or fit_text
            else:
                # esai profil (mis. LinkedIn "Summary"): pakai jawaban aturan kalau ada
                body = jsa.match_rule(aria, screen) or ""
            if not body:
                unresolved.append(f"[esai] {aria[:80]}")
                continue
            try:
                page.locator(f"textarea[id='{f['id']}']").fill(body)
                answered += 1
            except Exception:  # noqa: BLE001
                unresolved.append(f"[esai] gagal isi: {aria[:60]}")
            continue

        want = jsa.match_rule(aria, screen)
        if not want:
            unresolved.append(f"[text] {aria[:80]}")
            continue
        # kolom gaji LinkedIn minta angka mentah ("10000000"), bukan "Rp 10 million"
        if any(k in low for k in ("salary", "gaji", "idr", "rp")) and not want.strip().isdigit():
            digits = re.sub(r"[^\d]", "", want.split(",")[0])
            if digits and len(digits) <= 4:
                digits = str(int(digits) * 1_000_000)
            if digits:
                want = digits
        try:
            page.locator(f"input[id='{f['id']}']").fill(want)
            answered += 1
        except Exception:  # noqa: BLE001
            unresolved.append(f"[text] gagal isi: {aria[:60]}")
    return answered, unresolved


def answer_groups(page, info: dict, screen: dict) -> tuple[int, list[str]]:
    """Radio group (English skill, WFO, dsb). Diisi hanya kalau ada aturannya."""
    answered, unresolved = 0, []
    for g in info.get("groups") or []:
        q = g.get("question") or ""
        opts = g.get("options") or []
        if not q or q == "?":
            continue
        # grup pemilihan CV, bukan pertanyaan screening
        if q.lower().endswith((".pdf", ".docx", ".doc")) or q.lower() in ("resume", "cv", "résumé"):
            continue
        want = jsa.match_rule(q, screen)
        if not want:
            unresolved.append(f"[radio] {q[:80]}")
            continue
        hit = None
        for cand in jsa.answer_candidates(want):
            for o in opts:
                if cand.lower() in (o.get("text") or "").lower():
                    hit = o
                    break
            if hit:
                break
        if not hit:
            unresolved.append(f"[radio] opsi '{want}' tidak ada: {q[:60]}")
            continue
        try:
            page.evaluate("(id) => { const el = document.getElementById(id); if (el) { el.click(); } }", hit["id"])
            page.wait_for_timeout(400)
            answered += 1
        except Exception:  # noqa: BLE001
            unresolved.append(f"[radio] gagal klik: {q[:60]}")
    return answered, unresolved


def prepare(page, cv_key: str, screen: dict, letter: str = "", company: str = "",
            max_steps: int = 8) -> dict:
    steps = []
    for _ in range(max_steps):
        info = page_info(page)
        steps.append(info.get("progress") or "?")
        labels = [(b.get("text") or "").lower() for b in info.get("buttons") or []]
        aris = [(b.get("aria") or "").lower() for b in info.get("buttons") or []]

        if any("submit application" in t for t in labels + aris):
            return {"result": "at_review", "steps": steps, "info": info}

        if any((r.get("aria") or "").lower().endswith(".pdf") for r in info.get("radios") or []):
            steps.append(pick_resume(page, info, cv_key))

        _, unresolved = answer_selects(page, info, screen)
        _, unresolved_t = fill_texts(page, info, screen, letter, company)
        _, unresolved_g = answer_groups(page, info, screen)
        all_unresolved = unresolved + unresolved_t + unresolved_g

        # cek ulang setelah pengisian: snapshot `info` sudah usang untuk field kosong
        fresh = page_info(page)
        if fresh.get("blanks"):
            all_unresolved += [f"field kosong: {b}" for b in fresh["blanks"]]

        if all_unresolved:
            return {"result": "needs_review", "steps": steps,
                    "unresolved": all_unresolved, "info": info}

        if not click_any(page, ("button:has-text('Review')", "button:has-text('Next')",
                                "button[aria-label*='Continue to next']"), wait=3500):
            return {"result": "stuck", "steps": steps, "info": info}
    return {"result": "too_many_steps", "steps": steps}


def find_tab(browser, job_id: str):
    for ctx in browser.contexts:
        for pg in ctx.pages:
            if f"/jobs/view/{job_id}" in (pg.url or ""):
                return pg
    return None


def _has_col(conn: sqlite3.Connection) -> bool:
    return "easy_apply" in [r[1] for r in conn.execute("PRAGMA table_info(jobs)")]


def cmd_probe(browser, conn: sqlite3.Connection, limit: int, min_score: float) -> int:
    if not _has_col(conn):
        conn.execute("ALTER TABLE jobs ADD COLUMN easy_apply INTEGER")
        conn.commit()
    rows = conn.execute(
        "SELECT job_id, title, company FROM jobs WHERE portal='linkedin'"
        " AND status='scored' AND cv_id IS NOT NULL AND score >= ? AND easy_apply IS NULL"
        " ORDER BY score DESC LIMIT ?",
        (min_score, limit),
    ).fetchall()
    print(f"memeriksa {len(rows)} lowongan")
    easy = 0
    for row in rows:
        page = browser.contexts[0].new_page()
        try:
            open_job(page, row["job_id"])
            has_easy = page.locator("button:has-text('Easy Apply')").count() > 0
            conn.execute("UPDATE jobs SET easy_apply=? WHERE portal='linkedin' AND job_id=?",
                         (1 if has_easy else 0, row["job_id"]))
            conn.commit()
            easy += 1 if has_easy else 0
            print(f"  {'EASY' if has_easy else 'ext '} | {row['title'][:45]} | {row['company'][:24]}")
        except Exception as exc:  # noqa: BLE001
            print(f"  error | {row['job_id']}: {str(exc)[:60]}")
        finally:
            page.close()
    print(f"\nEasy Apply: {easy}/{len(rows)}")
    return 0


def cmd_queue(browser, conn: sqlite3.Connection, limit: int, min_score: float, screen: dict) -> int:
    rows = conn.execute(
        "SELECT * FROM jobs WHERE portal='linkedin' AND status='scored' AND cv_id IS NOT NULL"
        " AND score >= ? AND easy_apply=1 AND job_id NOT IN (SELECT job_id FROM applications"
        " WHERE portal='linkedin' AND result IN ('submitted','queued','failed')) ORDER BY score DESC LIMIT ?",
        (min_score, limit),
    ).fetchall()
    print(f"kandidat Easy Apply: {len(rows)}")
    for row in rows:
        letter_file = OUT / "coverletters" / f"linkedin-{row['job_id']}.md"
        letter = letter_file.read_text().split("---", 1)[-1].strip() if letter_file.exists() else ""
        page = browser.contexts[0].new_page()
        open_job(page, row["job_id"])
        if not start_easy_apply(page):
            print(f"- {row['title'][:40]}: tombol Easy Apply tidak muncul")
            conn.execute(
                "INSERT INTO applications (portal, job_id, applied_at, cv_path, cover_letter, result, evidence)"
                " VALUES ('linkedin',?,?,?,?, 'failed', '')",
                (row["job_id"], time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()), row["cv_id"], ""),
            )
            conn.commit()
            page.close()
            continue
        res = prepare(page, row["cv_id"], screen, letter, row["company"] or "")
        print(f"- {row['title'][:40]}: {res['result']} {res.get('steps')}")
        for u in (res.get("unresolved") or [])[:5]:
            print("    ?", u[:100])

        evidence = shot(page, f"li-{res['result']}-{row['job_id']}")
        if res["result"] in ("at_review", "needs_review"):
            conn.execute(
                "DELETE FROM applications WHERE portal='linkedin' AND job_id=?"
                " AND result IN ('queued','needs_review')",
                (row["job_id"],),
            )
            conn.execute(
                "INSERT INTO applications (portal, job_id, applied_at, cv_path, cover_letter, result, evidence)"
                " VALUES ('linkedin',?,?,?,?, 'queued', ?)",
                (row["job_id"], time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
                 row["cv_id"], str(letter_file), evidence),
            )
            conn.commit()
            print(f"    tab dibiarkan terbuka — approve: --approve {row['job_id']}")
        else:
            # gagal permanen (mis. loop di halaman 3/4): tandai supaya tidak diambil berulang
            conn.execute(
                "INSERT INTO applications (portal, job_id, applied_at, cv_path, cover_letter, result, evidence)"
                " VALUES ('linkedin',?,?,?,?, 'failed', ?)",
                (row["job_id"], time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
                 row["cv_id"], str(letter_file), evidence),
            )
            conn.commit()
            page.close()
    return 0


def cmd_list(conn: sqlite3.Connection) -> int:
    rows = conn.execute(
        "SELECT a.job_id, a.applied_at, j.title, j.company, j.score FROM applications a"
        " JOIN jobs j ON j.portal=a.portal AND j.job_id=a.job_id"
        " WHERE a.portal='linkedin' AND a.result IN ('queued','needs_review') ORDER BY a.applied_at"
    ).fetchall()
    if not rows:
        print("antrean kosong")
        return 0
    print(f"{len(rows)} lamaran menunggu approve:")
    for r in rows:
        print(f"  {r['job_id']} | {r['title'][:45]} | {r['company'][:24]} | skor {r['score']:.0f}")
    return 0


def cmd_approve(browser, conn: sqlite3.Connection, job_id: str) -> int:
    # bisa ada beberapa tab untuk lowongan yang sama (dari percobaan berulang);
    # pilih tab yang benar-benar sudah di tahap Review.
    candidates = []
    for ctx in browser.contexts:
        for pg in ctx.pages:
            if f"/jobs/view/{job_id}" in (pg.url or ""):
                candidates.append(pg)

    page = None
    for pg in candidates:
        try:
            info = page_info(pg)
        except Exception:  # noqa: BLE001
            continue
        labels = [(b.get("text") or "").lower() for b in info.get("buttons") or []]
        if any("submit application" in t for t in labels):
            page = pg
            break

    if page is None:
        print(f"tidak ada tab {job_id} di tahap Review — jalankan --queue lagi")
        return 1
    page.bring_to_front()
    info = page_info(page)
    labels = [(b.get("text") or "").lower() for b in info.get("buttons") or []]
    if not any("submit application" in t for t in labels):
        print(f"tab tidak di tahap Review (progress {info.get('progress')})")
        return 1
    if not click_any(page, ("button:has-text('Submit application')",), wait=6000):
        print("tombol Submit tidak bisa diklik")
        return 1
    evidence = shot(page, f"li-done-{job_id}")
    conn.execute(
        "UPDATE applications SET result='submitted', applied_at=?, evidence=?"
        " WHERE portal='linkedin' AND job_id=? AND result IN ('queued','needs_review')",
        (time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()), evidence, job_id),
    )
    conn.execute("UPDATE jobs SET status='applied' WHERE portal='linkedin' AND job_id=?", (job_id,))
    conn.commit()
    print(f"submitted | bukti: {evidence}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", type=int)
    ap.add_argument("--queue", type=int)
    ap.add_argument("--approve")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--min-score", type=float, default=50)
    ap.add_argument("--cdp", default="http://127.0.0.1:9222")
    args = ap.parse_args()

    conn = sqlite3.connect(DB, timeout=60)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=60000")
    screen = yaml.safe_load((HERE / "screening.yaml").read_text()) or {}

    if args.list:
        return cmd_list(conn)

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(args.cdp, timeout=20000)
        if args.probe:
            return cmd_probe(browser, conn, args.probe, args.min_score)
        if args.approve:
            return cmd_approve(browser, conn, args.approve)
        if args.queue:
            return cmd_queue(browser, conn, args.queue, args.min_score, screen)
    ap.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
