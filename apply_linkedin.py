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
    .venv/bin/python apply_linkedin.py --approve-many ID1,ID2      # kirim beberapa, dengan jeda
"""
from __future__ import annotations

import argparse
import json
import re
import random
import sqlite3
import time
from datetime import datetime, timedelta, timezone

from playwright.sync_api import sync_playwright

import core
import jobstreet_apply as jsa
import matching

HERE = core.HERE
DB = core.DB
OUT = core.OUT
CV_DIR = core.CV_DIR

EASY_APPLY_SELECTORS = (
    "button:has-text('Easy Apply')",
    "button[aria-label*='Easy Apply']",
    ".jobs-apply-button",
    "button[aria-label^='LinkedIn Apply to']",
    "button[aria-label^='Mudah Melamar']",
)
EASY_APPLY_LABELS = ("easy apply", "linkedin apply", "mudah melamar", "lamar mudah", "einfach bewerben")


_SESSION_URLS = ("/login", "authwall", "/checkpoint", "/uas/login")


def session_lost(url: str) -> bool:
    """LinkedIn mengalihkan ke halaman login atau verifikasi keamanan."""
    return any(k in (url or "").lower() for k in _SESSION_URLS)


def _my_email() -> str:
    """Email pelamar dari profile.yaml (dipakai untuk dropdown email LinkedIn)."""
    try:
        return str((core.load_profile().get("email")) or "")
    except Exception:  # noqa: BLE001
        return ""


def _id_sel(tag: str, el_id: str) -> str:
    """Selector CSS aman untuk id yang berasal dari JS/website."""
    esc = str(el_id).replace("\\", "\\\\").replace("'", "\\'")
    return f"{tag}[id='{esc}']"


def url_is_job(url: str, job_id: str) -> bool:
    """True kalau URL adalah halaman lowongan dengan job_id persis (termasuk URL slug)."""
    jid = re.escape(str(job_id))
    return bool(re.search(rf"/jobs/view/(?:[^/?#]*-)?{jid}(?:[/?#]|$)", url or ""))


JS_INFO = """
(() => {
  const clean = (s) => (s || "").replace(/\\s+/g, " ").trim();
  const roots = [];
  const visit = (root) => {
    if (!root) return;
    roots.push(root);
    root.querySelectorAll("*").forEach((el) => { if (el.shadowRoot) visit(el.shadowRoot); });
  };
  visit(document);
  const qsa = (sel) => {
    const out = [];
    roots.forEach((r) => { try { out.push(...r.querySelectorAll(sel)); } catch (e) {} });
    return out;
  };
  const vis = (e) => !!(e && (e.offsetParent !== null || (e.getClientRects && e.getClientRects().length)));
  const isReq = (el) => !!(el && (el.required || el.getAttribute("aria-required") === "true"));
  // sebagian formulir hanya menandai wajib lewat teks label ("Kota *", "Required")
  const marked = (t) => /\\*\\s*$|\\b(required|wajib)\\b/i.test(t || "");
  const bodyText = roots.map((r) => (r.body ? r.body.innerText : (r.textContent || ""))).join(" ");
  const labelFor = (id) => clean((qsa("label").find((x) => x.htmlFor === id) || {}).innerText || "");
  const fieldSel = "input[type=text], input[type=email], input[type=number], input[type=tel], textarea";
  const prog = clean(bodyText).match(/\\d+\\s*\\/\\s*\\d+\\s*pages?/i);
  const radios = qsa("input[type=radio]").filter(vis).map((r) => ({
    id: r.id, name: r.name || "", aria: r.getAttribute("aria-label") || "",
    checked: r.checked, required: isReq(r),
  }));
  const selects = qsa("select").filter(vis).map((s) => ({
    id: s.id, value: s.value, required: isReq(s) || marked(labelFor(s.id)), label: labelFor(s.id),
    options: [...s.options].map((o) => o.text).slice(0, 50),
  }));
  const blanks = qsa(fieldSel)
    .filter((i) => vis(i) && isReq(i) && !(i.value || "").trim())
    .map((i) => `${i.tagName}:${i.getAttribute("aria-label") || i.getAttribute("placeholder") || i.id}`)
    .concat(selects.filter((s) => s.required && !(s.value || "").trim())
      .map((s) => `SELECT:${s.label || s.id}`));
  const reqNames = {};
  radios.forEach((r) => { if (r.required && r.name) reqNames[r.name] = true; });
  Object.keys(reqNames).forEach((n) => {
    const any = radios.filter((r) => r.name === n).some((r) => r.checked);
    if (!any) blanks.push(`RADIO:${n}`);
  });
  qsa("input[type=checkbox]").filter(vis).forEach((c) => {
    if (isReq(c) && !c.checked) blanks.push(`CHECKBOX:${c.getAttribute("aria-label") || c.id || "required"}`);
  });
  const buttons = qsa("button").filter(vis)
    .map((b) => ({ text: clean(b.innerText), aria: b.getAttribute("aria-label") || "", disabled: b.disabled }))
    .filter((b) => b.text || b.aria);
  const texts = qsa(fieldSel).filter(vis).map((i) => ({
    id: i.id, tag: i.tagName, numeric: i.type === "number",
    aria: i.getAttribute("aria-label") || i.getAttribute("placeholder") || labelFor(i.id),
    value: (i.value || ""), required: isReq(i) || marked(labelFor(i.id)) || marked(i.getAttribute("aria-label")),
  }));
  const groups = {}, groupReq = {};
  qsa("input[type=radio]").filter(vis).forEach((r) => {
    const fs = r.closest("fieldset");
    const legend = fs ? clean((fs.querySelector("legend") || {}).innerText || "") : "";
    const lab = r.closest("label");
    const aria = r.getAttribute("aria-label") || "";
    const q = legend || aria || r.name || "?";
    const t = clean((lab ? lab.innerText : "") || aria);
    (groups[q] = groups[q] || []).push({ id: r.id, text: t.slice(0, 80) });
    if (isReq(r) || isReq(fs) || marked(legend)) groupReq[q] = true;
  });
  const headingEl = qsa("h2, h3").find(vis);
  return JSON.stringify({
    progress: prog ? prog[0] : "", radios, selects, blanks, buttons, texts,
    groups: Object.entries(groups).map(([q, opts]) => ({ question: q, options: opts, required: !!groupReq[q] })),
    heading: clean((headingEl || {}).innerText || "").slice(0, 80),
  });
})()
"""


def shot(page, name: str) -> str:
    OUT.mkdir(exist_ok=True)
    p = OUT / f"{name}.png"
    try:
        core.capture(page, p)
    except Exception as exc:  # noqa: BLE001
        print(f"   (screenshot dilewati: {str(exc)[:60]})", flush=True)
        return ""
    core.harden_file(p)
    return str(p)


def click_any(page, selectors, wait: int = 3000, tries: int = 2, accept=None) -> bool:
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
                    if el.is_visible() and el.is_enabled() and (accept is None or accept(el)):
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


def _is_easy_button(el) -> bool:
    """`.jobs-apply-button` juga dipakai tombol "Apply" ke situs perusahaan — cek labelnya."""
    label = core.clean(f"{el.inner_text() or ''} {el.get_attribute('aria-label') or ''}").lower()
    return any(k in label for k in EASY_APPLY_LABELS)


def has_easy_apply(page) -> bool:
    for sel in EASY_APPLY_SELECTORS:
        try:
            loc = page.locator(sel)
            n = loc.count()
            for i in range(min(n, 4)):
                if loc.nth(i).is_visible() and _is_easy_button(loc.nth(i)):
                    return True
        except Exception:  # noqa: BLE001
            continue
    return False


def start_easy_apply(page) -> bool:
    return click_any(page, EASY_APPLY_SELECTORS, wait=4000, accept=_is_easy_button)


def page_info(page) -> dict:
    return json.loads(page.evaluate(JS_INFO))


def _is_review(info: dict) -> bool:
    """Apakah dialog Easy Apply sudah di halaman Review (tombol Submit aktif ada)."""
    for b in info.get("buttons") or []:
        if b.get("disabled"):
            continue
        text = (b.get("text") or "").strip().lower()
        aria = (b.get("aria") or "").strip().lower()
        if "submit application" in text or "submit application" in aria:
            return True
        if text in ("submit", "kirim lamaran", "kirim"):
            return True
        if aria in ("submit", "submit application"):
            return True
    return False


def pick_resume(page, info: dict, cv_key: str) -> str:
    def match_radio(items):
        return next((r for r in items or [] if core.cv_matches(cv_key, r.get("aria") or "")), None)

    hit = match_radio(info.get("radios"))
    if hit:
        try:
            page.locator(_id_sel("input", hit["id"])).check(force=True)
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
                    page.locator(_id_sel("input", hit2["id"])).check(force=True)
                    page.wait_for_timeout(1200)
                    return f"diunggah+dipilih: {hit2['aria']}"
                return f"gagal pilih resume setelah upload: {cv_path.name}"
            except Exception as exc:  # noqa: BLE001
                return f"gagal unggah: {str(exc)[:60]}"
    return "input file tidak ketemu"


SYSTEM_DEFAULTS = {
    "select language": ["english", "bahasa indonesia"],
    "country code": ["indonesia"],
}


class Unanswered(str):
    """Catatan pertanyaan yang belum terjawab, plus data untuk menu Pertanyaan di dashboard."""

    def __new__(cls, text: str, question: str, options=(), answer: str = "", status: str = "unresolved"):
        self = super().__new__(cls, text)
        self.record = {"q": question, "options": [str(o) for o in options][:30],
                       "answer": answer, "status": status}
        return self


def _log_unanswered(job_id: str, notes: list[str]) -> None:
    for n in notes:
        if isinstance(n, Unanswered):
            jsa._append_question_log({"ts": core.now_iso(), "job_id": job_id, "kind": "linkedin", **n.record})


def _optional(field: dict, skipped: list[str] | None, note: str) -> bool:
    """Kolom opsional tanpa jawaban dibiarkan kosong dan dicatat di `skipped`.

    Kolom yang status wajibnya tidak diketahui dianggap wajib.
    """
    if skipped is None or field.get("required", True):
        return False
    skipped.append(note)
    return True


def answer_selects(page, info: dict, screen: dict,
                   skipped: list[str] | None = None) -> tuple[int, list[str]]:
    answered, unresolved = 0, []
    my_email = _my_email()
    for sel in info.get("selects") or []:
        label = sel.get("label") or ""
        low = label.lower()
        required = bool(sel.get("required"))
        if not label or "phone country" in low:
            continue
        if "email" in low.replace("-", "").replace(" ", ""):
            # dropdown "E-Mail-Adresse": pilih email milik pelamar (kalau belum terisi)
            if "@" in (sel.get("value") or ""):
                continue
            opts = sel.get("options") or []
            email_opts = [o for o in opts if "@" in o]
            memilik = next((o for o in email_opts if my_email and o.lower() == my_email.lower()), None)
            if not memilik and len(email_opts) == 1:
                memilik = email_opts[0]
            if memilik:
                try:
                    page.locator(_id_sel("select", sel["id"])).select_option(label=memilik)
                    answered += 1
                except Exception:  # noqa: BLE001
                    unresolved.append("[select] gagal isi email")
            elif required:
                unresolved.append("[select] email pelamar tidak ada di opsi")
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
                        page.locator(_id_sel("select", sel["id"])).select_option(label=opt)
                        answered += 1
                    except Exception:  # noqa: BLE001
                        unresolved.append(f"[select] gagal isi sistem: {label[:60]}")
                elif required:
                    unresolved.append(f"[select] default sistem tidak ada: {label[:60]}")
                break
        else:
            if jsa.is_blocked(label, screen):
                note = Unanswered(f"[blocked] select: {label[:80]}", label, status="blocked")
                if not _optional(sel, skipped, note):
                    unresolved.append(note)
                continue
            want = jsa.match_rule(label, screen)
            if not want:
                note = Unanswered(f"[select] {label[:80]}", label, sel.get("options") or [])
                if not _optional(sel, skipped, note):
                    unresolved.append(note)
                continue
            opt = matching.choose_option(sel.get("options") or [], want)
            if opt:
                try:
                    page.locator(_id_sel("select", sel["id"])).select_option(label=opt)
                    answered += 1
                except Exception:  # noqa: BLE001
                    unresolved.append(f"[select] gagal isi: {label[:60]}")
            else:
                note = Unanswered(f"[select] opsi '{want}' tidak ada: {label[:60]}", label,
                                  sel.get("options") or [], want)
                if not _optional(sel, skipped, note):
                    unresolved.append(note)
    return answered, unresolved


BRIEF_DIR = core.BRIEF_DIR


def company_brief(company: str) -> str:
    """Ringkasan hasil riset perusahaan, disimpan di out/briefs/<slug>.md."""
    slug = "".join(ch if ch.isalnum() else "-" for ch in (company or "").lower()).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    p = BRIEF_DIR / f"{slug}.md"
    try:
        return p.read_text(encoding="utf-8").strip() if slug and p.exists() else ""
    except OSError:
        return ""


def fill_texts(page, info: dict, screen: dict, letter: str, company: str = "",
               skipped: list[str] | None = None) -> tuple[int, list[str]]:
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

        if jsa.is_blocked(aria, screen):
            note = Unanswered(f"[blocked] {aria[:80]}", aria, status="blocked")
            if not _optional(f, skipped, note):
                unresolved.append(note)
            continue

        if f.get("tag") == "TEXTAREA":
            want = jsa.match_rule(aria, screen)
            if want and not any(k in low for k in ("know about us", "about our company", "tentang kami",
                                                   "tentang perusahaan", "know about our", "good fit",
                                                   "why should", "cocok", "kelebihan", "why do you want",
                                                   "why join", "alasan", "tertarik")):
                body = want
            elif any(k in low for k in ("know about us", "about our company", "tentang kami",
                                        "tentang perusahaan", "know about our")):
                body = company_brief(company)
            elif any(k in low for k in ("good fit", "why should", "cocok", "kelebihan")):
                body = fit_text
            elif any(k in low for k in ("why do you want", "why join", "alasan", "tertarik")):
                body = opening or fit_text
            elif want:
                body = want
            else:
                body = ""
            if not body:
                note = Unanswered(f"[esai] {aria[:80]}", aria)
                if not _optional(f, skipped, note):
                    unresolved.append(note)
                continue
            try:
                page.locator(_id_sel("textarea", f["id"])).fill(body)
                answered += 1
            except Exception:  # noqa: BLE001
                unresolved.append(f"[esai] gagal isi: {aria[:60]}")
            continue

        want = jsa.match_rule(aria, screen)
        if not want:
            note = Unanswered(f"[text] {aria[:80]}", aria)
            if not _optional(f, skipped, note):
                unresolved.append(note)
            continue
        # kolom gaji & jumlah tahun hanya menerima angka ("10000000", "2")
        value = matching.text_answer(aria, want, numeric=bool(f.get("numeric")))
        if value is None:
            note = Unanswered(f"[text] jawaban '{want}' tidak cocok untuk: {aria[:70]}", aria, answer=want)
            if not _optional(f, skipped, note):
                unresolved.append(note)
            continue
        try:
            page.locator(_id_sel("input", f["id"])).fill(value)
            answered += 1
        except Exception:  # noqa: BLE001
            unresolved.append(f"[text] gagal isi: {aria[:60]}")
    return answered, unresolved


def answer_groups(page, info: dict, screen: dict,
                  skipped: list[str] | None = None) -> tuple[int, list[str]]:
    """Radio group (English skill, WFO, dsb). Diisi hanya kalau ada aturannya."""
    answered, unresolved = 0, []
    for g in info.get("groups") or []:
        q = g.get("question") or ""
        opts = g.get("options") or []
        labels = [o.get("text") or "" for o in opts]
        if not q or q == "?":
            continue
        # grup pemilihan CV, bukan pertanyaan screening
        if q.lower().endswith((".pdf", ".docx", ".doc")) or q.lower() in ("resume", "cv", "résumé"):
            continue
        if jsa.is_blocked(q, screen):
            note = Unanswered(f"[blocked] radio: {q[:80]}", q, status="blocked")
            if not _optional(g, skipped, note):
                unresolved.append(note)
            continue
        want = jsa.match_rule(q, screen)
        if not want:
            note = Unanswered(f"[radio] {q[:80]}", q, labels)
            if not _optional(g, skipped, note):
                unresolved.append(note)
            continue
        choice = matching.choose_option(labels, want)
        hit = next((o for o in opts if (o.get("text") or "") == choice), None) if choice else None
        if not hit:
            note = Unanswered(f"[radio] opsi '{want}' tidak ada: {q[:60]}", q, labels, want)
            if not _optional(g, skipped, note):
                unresolved.append(note)
            continue
        try:
            ok = False
            loc = None
            if hasattr(page, "locator"):
                try:
                    loc = page.locator(f"[id={json.dumps(str(hit['id']))}]").first
                    if loc.count():
                        loc.click(force=True, timeout=4000)
                        ok = True
                except Exception:  # noqa: BLE001
                    ok = False
            if not ok:
                ok = bool(page.evaluate(
                    "(id) => { const el = document.getElementById(id); if (!el) return false; el.click(); return true; }",
                    hit["id"],
                ))
            page.wait_for_timeout(400)
            if ok and loc is not None:
                try:
                    if loc.count() and not loc.is_checked():
                        ok = False
                except Exception:  # noqa: BLE001
                    pass
            if ok:
                answered += 1
            else:
                unresolved.append(f"[radio] gagal klik: {q[:60]}")
        except Exception:  # noqa: BLE001
            unresolved.append(f"[radio] gagal klik: {q[:60]}")
    return answered, unresolved


def prepare(page, cv_key: str, screen: dict, letter: str = "", company: str = "",
            max_steps: int = 8) -> dict:
    steps = []
    prev_sig = None
    stalls = 0
    skipped: list[str] = []       # kolom opsional yang dikosongkan di halaman terakhir
    left_blank: list[str] = []    # seluruhnya, untuk ditampilkan sebelum disetujui

    def blocked_page(info: dict) -> dict:
        # halaman tidak mau maju padahal ada kolom yang dikosongkan: kemungkinan
        # sebenarnya wajib, jadi tanyakan ke pengguna, bukan dicatat gagal teknis
        if skipped:
            return {"result": "needs_review", "steps": steps, "unresolved": list(skipped), "info": info}
        return {"result": "stuck", "steps": steps, "info": info}

    for _ in range(max_steps):
        info = page_info(page)
        steps.append(info.get("progress") or "?")
        # halaman Review hanya final bila tidak ada field wajib yang kosong
        if _is_review(info) and not info.get("blanks"):
            return {"result": "at_review", "steps": steps, "info": info, "left_blank": left_blank}
        # deteksi halaman yang tidak berubah setelah klik Next/Review (validasi macet)
        sig = (
            info.get("progress") or "", info.get("heading") or "",
            tuple(info.get("blanks") or []), len(info.get("radios") or []),
            len(info.get("selects") or []), len(info.get("texts") or []),
            len(info.get("groups") or []),
        )
        stalls = stalls + 1 if sig == prev_sig else 0
        prev_sig = sig
        if stalls >= 2:
            return blocked_page(info)

        resume_unresolved = ""
        if any((r.get("aria") or "").lower().endswith((".pdf", ".docx", ".doc"))
               for r in info.get("radios") or []):
            rres = pick_resume(page, info, cv_key)
            steps.append(rres)
            if jsa.resume_failed(rres):
                resume_unresolved = f"[resume] {rres}"

        skipped = []
        ans_s, unresolved = answer_selects(page, info, screen, skipped)
        ans_t, unresolved_t = fill_texts(page, info, screen, letter, company, skipped)
        ans_g, unresolved_g = answer_groups(page, info, screen, skipped)
        left_blank += [s for s in skipped if s not in left_blank]
        base_unresolved = ([resume_unresolved] if resume_unresolved else []) + unresolved + unresolved_t + unresolved_g

        # cek ulang setelah pengisian: snapshot `info` sudah usang untuk field kosong
        fresh = page_info(page)
        fresh_blanks = fresh.get("blanks") or []
        old_blanks = info.get("blanks") or []
        if base_unresolved:
            return {"result": "needs_review", "steps": steps,
                    "unresolved": base_unresolved, "info": info}
        if fresh_blanks:
            # field baru muncul setelah radio/select diisi → scan & isi sekali lagi
            if (ans_s + ans_t + ans_g) > 0 and set(fresh_blanks) != set(old_blanks):
                steps.append("ulang-isi")
                continue
            return {"result": "needs_review", "steps": steps,
                    "unresolved": [f"field kosong: {b}" for b in fresh_blanks], "info": fresh}
        if _is_review(fresh):
            return {"result": "at_review", "steps": steps, "info": fresh, "left_blank": left_blank}

        if not click_any(page, ("button:has-text('Review')", "button:has-text('Next')",
                                "button[aria-label*='Continue to next']"), wait=3500):
            return blocked_page(info)
    return {"result": "too_many_steps", "steps": steps}


def cmd_probe(browser, conn: sqlite3.Connection, limit: int, min_score: float) -> int:
    rows = conn.execute(
        "SELECT job_id, title, company FROM jobs WHERE portal='linkedin'"
        " AND status='scored' AND cv_id IS NOT NULL AND score >= ? AND easy_apply IS NULL"
        " ORDER BY score DESC LIMIT ?",
        (min_score, limit),
    ).fetchall()
    print(f"memeriksa {len(rows)} lowongan")
    easy = 0
    for idx, row in enumerate(rows):
        page = None
        try:
            page = core.open_tab(browser)
            open_job(page, row["job_id"])
            url = page.url or ""
            if session_lost(url):
                print("sesi LinkedIn tidak login — login dulu di Chrome bot, probe dibatalkan")
                return 2
            has_easy = has_easy_apply(page)
            conn.execute("UPDATE jobs SET easy_apply=? WHERE portal='linkedin' AND job_id=?",
                         (1 if has_easy else 0, row["job_id"]))
            conn.commit()
            easy += 1 if has_easy else 0
            print(f"  {'EASY' if has_easy else 'ext '} | {(row['title'] or '')[:45]} | {(row['company'] or '')[:24]}")
        except Exception as exc:  # noqa: BLE001
            print(f"  error | {row['job_id']}: {str(exc)[:60]}")
        finally:
            if page is not None:
                try:
                    page.close()
                except Exception:  # noqa: BLE001
                    pass
        if idx + 1 < len(rows):
            time.sleep(random.uniform(3.0, 6.0))
    print(f"\nEasy Apply: {easy}/{len(rows)}")
    return 0


def queue_candidates(conn: sqlite3.Connection, limit: int, min_score: float,
                     retry_failed: bool = False, retry_review: bool = False) -> list:
    """Lowongan Easy Apply berikutnya. Yang masih `needs_review` tanpa perubahan aturan
    tidak ikut, supaya tidak menghalangi lowongan baru setiap hari."""
    rows = conn.execute(
        "SELECT * FROM jobs WHERE portal='linkedin' AND status='scored' AND cv_id IS NOT NULL"
        " AND score >= ? AND easy_apply=1 ORDER BY score DESC",
        (min_score,),
    ).fetchall()
    return [r for r in rows if not core.already_processed(
        conn, "linkedin", r["job_id"], retry_failed=retry_failed, retry_review=retry_review)][:limit]


def cmd_queue(browser, conn: sqlite3.Connection, limit: int, min_score: float,
              screen: dict, cfg: dict | None = None,
              retry_failed: bool = False, retry_review: bool = False) -> int:
    if cfg is None:
        cfg = core.load_config()
    # antrean queued yang tab-nya sudah tidak ada (mis. Chrome ditutup > 48 jam)
    # di-reset ke needs_review supaya tidak memblokir kuota & bisa di-queue ulang
    stale_cutoff = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat(timespec="seconds")
    conn.execute(
        "UPDATE applications SET result='needs_review' WHERE portal='linkedin'"
        " AND result='queued' AND applied_at < ?", (stale_cutoff,),
    )
    conn.commit()
    pending = conn.execute(
        "SELECT COUNT(*) FROM applications WHERE portal='linkedin' AND result='queued'"
    ).fetchone()[0]
    budget = max(0, core.remaining_quota(conn, cfg) - int(pending or 0))
    want = min(limit, budget)
    print(f"kuota tersisa (24 jam, dikurangi {pending} antrean queued): {budget}")
    if want <= 0:
        print("kuota harian habis — tidak ada yang diqueue")
        return 0
    rows = queue_candidates(conn, want, min_score, retry_failed, retry_review)
    profile = core.load_profile()
    print(f"kandidat Easy Apply: {len(rows)}")
    for row in rows:
        title = (row["title"] or "")[:45]
        company = row["company"] or ""
        skip_reason = core.company_blocked(company, profile)
        if skip_reason:
            skip_reason = f"perusahaan diblokir: {skip_reason}"
        elif cfg.get("dedup_cross_portal", True) is not False:
            dup = core.find_cross_portal_duplicate(conn, "linkedin", row["job_id"], company, row["title"] or "")
            if dup:
                skip_reason = f"duplikat lintas portal ({dup['portal']}:{dup['job_id']})"
        if not skip_reason:
            skip_reason = core.company_in_cooldown(conn, company, cfg, "linkedin", row["job_id"])
        if skip_reason:
            print(f"- {title}: skip ({skip_reason})")
            core.record_application(conn, "linkedin", row["job_id"], row["cv_id"], "", "skipped", skip_reason)
            conn.commit()
            continue
        letter_file = core.COVERLETTER_DIR / f"linkedin-{row['job_id']}.md"
        letter = core.letter_body(letter_file.read_text(encoding="utf-8")) if letter_file.exists() else ""
        page = None
        keep_open = False
        try:
            page = core.open_tab(browser)
            open_job(page, row["job_id"])
            if session_lost(page.url):
                print("sesi LinkedIn tidak login — login dulu di Chrome bot, queue dibatalkan")
                return 2
            if not start_easy_apply(page):
                print(f"- {title}: tombol Easy Apply tidak muncul — dipindah ke manual_list.py")
                conn.execute("UPDATE jobs SET easy_apply=0 WHERE portal='linkedin' AND job_id=?",
                             (row["job_id"],))
                core.clear_results(conn, "linkedin", row["job_id"])
                core.record_application(conn, "linkedin", row["job_id"], row["cv_id"], "", "failed", "")
                conn.commit()
                continue
            res = prepare(page, row["cv_id"], screen, letter, row["company"] or "")
            print(f"- {title}: {res['result']} {res.get('steps')}")
            for u in (res.get("unresolved") or [])[:5]:
                print("    ?", u[:100])
            _log_unanswered(row["job_id"], res.get("unresolved") or [])
            for u in res.get("left_blank") or []:
                print("    dikosongkan (opsional):", u[:100])

            evidence = shot(page, f"li-{res['result']}-{row['job_id']}")
            core.clear_results(conn, "linkedin", row["job_id"])
            if res["result"] == "at_review":
                core.record_application(conn, "linkedin", row["job_id"], row["cv_id"],
                                        str(letter_file), "queued", evidence)
                conn.commit()
                keep_open = True
                print(f"    tab dibiarkan terbuka — approve: --approve {row['job_id']}")
            elif res["result"] == "needs_review":
                core.record_application(conn, "linkedin", row["job_id"], row["cv_id"],
                                        str(letter_file), "needs_review", evidence)
                conn.commit()
                # tab dibiarkan terbuka supaya bisa dijawab manual; setelah aturan
                # ditambah, jalankan --queue lagi (needs_review otomatis dicoba ulang)
                keep_open = True
                print("    tab dibiarkan terbuka — jawab manual lalu Submit, atau "
                      "tambah aturan di screening.yaml dan jalankan --queue lagi")
            else:
                core.record_application(conn, "linkedin", row["job_id"], row["cv_id"],
                                        str(letter_file), "failed", evidence)
                conn.commit()
        except Exception as exc:  # noqa: BLE001
            print(f"- {title}: error {str(exc)[:80]}")
            try:
                core.clear_results(conn, "linkedin", row["job_id"])
                core.record_application(conn, "linkedin", row["job_id"], row["cv_id"], "", "failed", "")
                conn.commit()
            except Exception:  # noqa: BLE001
                pass
        finally:
            if page is not None and not keep_open:
                try:
                    page.close()
                except Exception:  # noqa: BLE001
                    pass
    return 0


def cmd_list(conn: sqlite3.Connection) -> int:
    rows = conn.execute(
        "SELECT a.job_id, a.applied_at, a.result, j.title, j.company, j.score FROM applications a"
        " JOIN jobs j ON j.portal=a.portal AND j.job_id=a.job_id"
        " WHERE a.portal='linkedin' AND a.result IN ('queued','needs_review') ORDER BY a.applied_at"
    ).fetchall()
    if not rows:
        print("antrean kosong")
        return 0
    print(f"{len(rows)} lamaran menunggu approve/review:")
    for r in rows:
        skor = f"{r['score']:.0f}" if r["score"] is not None else "-"
        print(f"  {r['job_id']} | {(r['title'] or '')[:45]} | {(r['company'] or '')[:24]}"
              f" | skor {skor} | {r['result']}")
    return 0


def _downgrade_queued(conn: sqlite3.Connection, job_id: str) -> None:
    """Antrean queued yang tabnya hilang/gagal di-approve → needs_review agar bisa di-queue ulang."""
    conn.execute(
        "UPDATE applications SET result='needs_review' WHERE portal='linkedin' AND job_id=?"
        " AND result='queued'",
        (job_id,),
    )
    conn.commit()


SUBMIT_SELECTORS = (
    "button:has-text('Submit application')",
    "button:has-text('Kirim lamaran')",
    "button[aria-label*='Submit application']",
    "button:text-is('Submit')",
    "button:text-is('Kirim')",
)


def find_submit(page):
    """Tombol Submit yang terlihat & aktif di dialog Easy Apply, atau None."""
    for sel in SUBMIT_SELECTORS:
        try:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 4)):
                if loc.nth(i).is_visible() and loc.nth(i).is_enabled():
                    return loc.nth(i)
        except Exception:  # noqa: BLE001
            continue
    return None


def _close(page) -> None:
    try:
        page.close()
    except Exception:  # noqa: BLE001
        pass


def cmd_approve(browser, conn: sqlite3.Connection, job_id: str, cfg: dict | None = None) -> int:
    if core.has_submitted_or_unconfirmed(conn, "linkedin", job_id):
        print(f"STOP: lowongan {job_id} sudah pernah terkirim / belum terkonfirmasi (ada di applications)")
        return 1
    if cfg is None:
        cfg = core.load_config()
    if core.remaining_quota(conn, cfg) <= 0:
        print("STOP: kuota harian habis — naikkan daily_apply_limit kalau memang perlu")
        return 1
    pending_row = conn.execute(
        "SELECT 1 FROM applications WHERE portal='linkedin' AND job_id=?"
        " AND result IN ('queued','needs_review') LIMIT 1", (job_id,),
    ).fetchone()
    if not pending_row:
        print(f"STOP: {job_id} tidak ada di antrean (queued/needs_review) — jalankan --queue dulu")
        return 1

    # bisa ada beberapa tab untuk lowongan yang sama (dari percobaan berulang);
    # pilih tab yang benar-benar sudah di tahap Review.
    candidates = []
    for ctx in browser.contexts:
        for pg in ctx.pages:
            try:
                if url_is_job(pg.url, job_id):
                    candidates.append(pg)
            except Exception:  # noqa: BLE001
                continue

    page = None
    for pg in candidates:
        try:
            info = page_info(pg)
        except Exception:  # noqa: BLE001
            continue
        if _is_review(info):
            page = pg
            break

    if page is None:
        print(f"tidak ada tab {job_id} di tahap Review — antrean di-reset ke needs_review, "
              f"jalankan --queue lagi")
        _downgrade_queued(conn, job_id)
        return 1
    btn = find_submit(page)
    try:
        before, url_before = jsa.sent_messages(jsa.visible_text(page)), page.url or ""
        if btn is None:
            raise RuntimeError("tombol Submit tidak ditemukan")
        btn.click(timeout=8000, trial=True)      # cek bisa diklik, tanpa mengklik
    except Exception as exc:  # noqa: BLE001
        print(f"tombol Submit tidak bisa diklik ({str(exc)[:60]}), antrean di-reset ke needs_review")
        _downgrade_queued(conn, job_id)
        _close(page)
        return 1

    # Mulai dari klik, apa pun yang terjadi tidak boleh kembali ke needs_review:
    # lamaran mungkin sudah terkirim, dan mencoba ulang berarti melamar dua kali.
    sent = False
    try:
        btn.click(timeout=8000)
        # butuh bukti positif ("Application sent"); dialog yang hilang saja belum cukup
        sent = jsa.wait_until_sent(page, before, url_before) and not _is_review(page_info(page))
    except Exception as exc:  # noqa: BLE001
        print(f"error setelah klik Submit: {str(exc)[:100]}")
    result = "submitted" if sent else "submit_unconfirmed"
    # dicatat dulu sebelum screenshot, supaya tetap tercatat kalau Chrome mati
    prev = conn.execute(
        "SELECT cv_path, cover_letter FROM applications WHERE portal='linkedin' AND job_id=?"
        " ORDER BY id DESC LIMIT 1", (job_id,),
    ).fetchone()
    core.clear_results(conn, "linkedin", job_id)
    core.record_application(conn, "linkedin", job_id, prev["cv_path"] if prev else "",
                            prev["cover_letter"] if prev else "", result, "")
    if sent:
        conn.execute("UPDATE jobs SET status='applied' WHERE portal='linkedin' AND job_id=?", (job_id,))
    conn.commit()

    evidence = shot(page, f"li-done-{job_id}")
    if evidence:
        conn.execute("UPDATE applications SET evidence=? WHERE portal='linkedin' AND job_id=? AND result=?",
                     (evidence, job_id, result))
        conn.commit()
    if not sent:
        print(f"setelah klik Submit: {core.clean(jsa.visible_text(page))[:200]}")
        print("cek di LinkedIn > My Jobs > Applied apakah lamaran ini sudah masuk")
    print(f"{result} | bukti: {evidence}")
    if not sent and session_lost(page.url):
        print("LinkedIn meminta login/verifikasi: selesaikan di tab yang dibiarkan terbuka")
        core.show_tab(page)
    else:
        _close(page)
    return 0 if sent else 1


def cmd_approve_many(browser, conn: sqlite3.Connection, job_ids: list[str], cfg: dict | None = None,
                     min_gap: int = 60, max_gap: int = 150) -> int:
    """Kirim beberapa antrean yang sudah disetujui, satu per satu dengan jeda acak.

    Berhenti kalau kuota habis atau ada hasil yang tidak pasti (mungkin captcha):
    melanjutkan saat itu berisiko untuk akun. Return 0 hanya bila semuanya terkirim.
    """
    if cfg is None:
        cfg = core.load_config()
    job_ids = list(dict.fromkeys(job_ids))
    sent = 0
    for i, job_id in enumerate(job_ids, 1):
        if core.remaining_quota(conn, cfg) <= 0:
            print("kuota harian habis, sisanya tetap di antrean")
            break
        if sent:
            gap = random.randint(min_gap, max(min_gap, max_gap))
            print(f"   jeda {gap}s…", flush=True)
            time.sleep(gap)
        # baris ini harus tercetak sebelum submit: dashboard hanya boleh menghentikan
        # proses selama baris terakhirnya "jeda"
        print(f"[{i}/{len(job_ids)}] mengirim {job_id}", flush=True)
        if core.processed_result(conn, "linkedin", job_id) != "queued":
            print("   tidak lagi menunggu persetujuan, dilewati")
            continue
        cmd_approve(browser, conn, job_id, cfg=cfg)
        result = core.processed_result(conn, "linkedin", job_id)
        if result == "submitted":
            sent += 1
        elif result != "needs_review":      # needs_review = tab Review hilang, belum ada yang terkirim
            print(f"STOP: hasil {job_id} tidak pasti ({result}). Cek di Chrome, sisanya tetap di antrean")
            break
    print(f"\n{sent}/{len(job_ids)} lamaran terkirim")
    return 0 if sent == len(job_ids) else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--probe", type=int)
    g.add_argument("--queue", type=int, nargs="?", const=True,
                   help="jumlah yang disiapkan; tanpa angka = linkedin_queue_limit di config.yaml")
    g.add_argument("--approve")
    g.add_argument("--approve-many", help="beberapa JOB_ID dipisah koma")
    g.add_argument("--list", action="store_true")
    ap.add_argument("--min-score", type=float, default=None,
                    help="default: min_apply_score di config.yaml")
    ap.add_argument("--min-gap", type=int, default=60, help="jeda minimal --approve-many (detik)")
    ap.add_argument("--max-gap", type=int, default=150, help="jeda maksimal --approve-many (detik)")
    ap.add_argument("--retry-failed", action="store_true",
                    help="--queue: coba ulang lowongan yang sebelumnya gagal teknis")
    ap.add_argument("--retry-review", action="store_true",
                    help="--queue: coba ulang needs_review walau aturan belum diubah")
    ap.add_argument("--cdp", default="http://127.0.0.1:9222")
    args = ap.parse_args()
    if args.probe is not None and args.probe < 0:
        ap.error("--probe harus >= 0")
    if args.queue is not None and args.queue < 0:
        ap.error("--queue harus >= 0")
    many = [j.strip() for j in (args.approve_many or "").split(",") if j.strip()]
    if args.approve_many is not None and not many:
        ap.error("--approve-many butuh minimal satu JOB_ID")
    if args.min_gap < 0:
        ap.error("--min-gap harus >= 0")

    conn = core.connect()

    if args.list:
        return cmd_list(conn)

    cfg = core.load_config()
    min_score = core.min_score(cfg) if args.min_score is None else args.min_score
    queue = core.linkedin_queue_limit(cfg) if args.queue is True else args.queue
    screen = core.load_screen()
    profile = core.load_profile()
    if (args.queue is not None or args.approve or many) and not core.preflight_ok(profile, screen, cfg):
        return 2

    with sync_playwright() as pw:
        browser = core.connect_chrome(pw, args.cdp)
        if not browser.contexts:
            print("Chrome tidak punya context/tab — buka Chrome bot dulu")
            return 1
        if args.probe is not None:
            return cmd_probe(browser, conn, args.probe, min_score)
        if args.approve:
            return cmd_approve(browser, conn, args.approve, cfg=cfg)
        if many:
            return cmd_approve_many(browser, conn, many, cfg=cfg, min_gap=args.min_gap, max_gap=args.max_gap)
        if args.queue is not None:
            return cmd_queue(browser, conn, queue, min_score, screen, cfg=cfg,
                             retry_failed=args.retry_failed, retry_review=args.retry_review)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
