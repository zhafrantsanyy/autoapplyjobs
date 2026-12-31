#!/usr/bin/env python3
"""Apply JobStreet lewat Chrome user (CDP) dengan aturan screening + gerbang submit.

Alur nyata JobStreet (terverifikasi dari DOM):
  1. Choose documents          → pilih/upload Resumé + cover letter
  2. Answer employer questions → pertanyaan screening (select/radio/checkbox/teks)
  3. Update Jobstreet Profile  → biasanya tinggal Continue
  4. Review and submit         → tombol submit terakhir

Aturan:
  - Hanya lowongan dengan cv_id (match salah satu CV) yang diproses.
  - Pertanyaan yang tidak cocok dengan screening.yaml → STOP, tidak ditebak.
  - Topik di blocked_topics → SELALU STOP (tidak pernah di-fallback).
  - Submit hanya kalau dipanggil dengan --submit.

Pakai:
    .venv/bin/python jobstreet_apply.py --prepare jobstreet:96204509
    .venv/bin/python jobstreet_apply.py --submit  jobstreet:96204509
"""
from __future__ import annotations

import argparse
import json
import re
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

import core
import matching

HERE = core.HERE
DB = core.DB
OUT = core.OUT
CV_DIR = core.CV_DIR
CDP = "http://127.0.0.1:9222"

JS_QUESTIONS = r"""
(() => {
  const vis = (e) => !!(e && e.offsetParent !== null);
  const clean = (s) => (s || "").replace(/[\s\u2060\u200b\u00a0]+/g, " ").trim();
  const out = [];
  // penanda per elemen: id/legend di halaman tidak selalu ada atau unik
  const tag = (e) => {
    if (!e.dataset.aaQ) e.dataset.aaQ = Math.random().toString(36).slice(2, 12);
    return e.dataset.aaQ;
  };
  const required = (e) => e.required || e.getAttribute("aria-required") === "true";
  const labelOf = (e) => {
    if (e.labels && e.labels.length) return clean(e.labels[0].innerText);
    const by = (e.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean)
      .map((id) => document.getElementById(id)).filter(Boolean).map((x) => x.innerText).join(" ");
    const fs = e.closest("fieldset");
    return clean(by || e.getAttribute("aria-label")
      || ((fs && fs.querySelector("legend")) || {}).innerText || e.getAttribute("placeholder"));
  };
  const optionText = (r) => {
    if (r.labels && r.labels.length) return clean(r.labels[0].innerText);
    const sib = r.nextElementSibling;
    if (sib && clean(sib.innerText)) return clean(sib.innerText);
    const par = r.closest("label") || r.parentElement;
    return clean(par ? par.innerText : "");
  };

  // select: pertanyaan employer berpola id "question..."; select lain hanya kalau wajib & kosong
  document.querySelectorAll("select").forEach((s) => {
    if (!vis(s)) return;
    if (!/^question/.test(s.id) && !(required(s) && !s.value)) return;
    out.push({ kind: "select", id: s.id, tag: tag(s), question: labelOf(s),
               options: [...s.options].map((o) => o.text) });
  });

  // radio: pertanyaan ada di <legend> dalam fieldset[role=radiogroup]
  document.querySelectorAll("fieldset[role='radiogroup']").forEach((fs) => {
    if (!vis(fs)) return;
    const legend = fs.querySelector("legend");
    out.push({ kind: "radio", id: fs.id || "", tag: tag(fs), question: clean(legend ? legend.innerText : ""),
               options: [...fs.querySelectorAll("input[type=radio]")].map(optionText) });
  });

  // checkbox group (mis. "Produk Microsoft Office apa saja yang bisa kamu gunakan?")
  // tidak dibungkus fieldset; id opsinya berpola ID_Q_<q>_V_<v>_A_<a>
  const boxes = [...document.querySelectorAll("input[type=checkbox]")].filter((b) => b.offsetParent && /^ID_Q_/.test(b.id));
  const groups = {};
  boxes.forEach((b) => {
    const m = b.id.match(/^(ID_Q_\d+_V_\d+)_A_\d+$/);
    if (!m) return;
    (groups[m[1]] = groups[m[1]] || []).push(b);
  });
  Object.entries(groups).forEach(([gid, arr]) => {
    let anc = arr[0].parentElement;
    while (anc && !arr.every((b) => anc.contains(b))) anc = anc.parentElement;
    const full = clean(anc ? anc.innerText : "");
    const firstLab = clean((arr[0].labels && arr[0].labels[0] ? arr[0].labels[0].innerText : "") || "");
    const qtext = firstLab ? full.split(firstLab)[0] : full.slice(0, 120);
    out.push({ kind: "checkbox", id: gid, tag: "", question: clean(qtext), options: arr.map(optionText) });
  });

  // kolom teks kosong: hanya yang wajib atau yang memang pertanyaan
  // (bukan surat lamaran, kolom cari di header, atau field profil opsional)
  document.querySelectorAll("textarea, input[type=text], input[type=number], input[type=tel], input:not([type])").forEach((i) => {
    if (!vis(i) || i.disabled || i.readOnly || (i.value || "").trim()) return;
    if (i.closest("header, nav, [role=search]") || /cover/i.test(i.id + " " + i.name)) return;
    const q = labelOf(i);
    const isQuestion = /^question/i.test(i.id) || /^question/i.test(i.name || "") || /\?\s*\*?$/.test(q);
    if (!required(i) && !isQuestion) return;
    out.push({ kind: "text", id: i.id, tag: tag(i), question: q, options: [],
               numeric: i.type === "number", long: i.tagName === "TEXTAREA" });
  });

  return JSON.stringify(out.slice(0, 100));
})()
"""

# klik satu radio berdasarkan urutan opsi; teksnya dicek ulang supaya tidak salah klik
JS_CLICK_RADIO = r"""
([tag, question, text]) => {
  const clean = (s) => (s || "").replace(/[\s\u2060\u200b\u00a0]+/g, " ").trim().toLowerCase();
  const all = [...document.querySelectorAll("fieldset[role='radiogroup']")];
  const legend = (f) => clean((f.querySelector("legend") || {}).innerText);
  const fs = all.find((f) => tag && f.dataset.aaQ === tag) || all.find((f) => legend(f) === clean(question));
  if (!fs) return "no-fieldset";
  const own = (r) => {
    if (r.labels && r.labels.length) return clean(r.labels[0].innerText);
    const sib = r.nextElementSibling;
    if (sib && clean(sib.innerText)) return clean(sib.innerText);
    const par = r.closest("label") || r.parentElement;
    return clean(par ? par.innerText : "");
  };
  const hit = [...fs.querySelectorAll("input[type=radio]")].find((r) => own(r) === clean(text));
  if (!hit) return "no-match";
  hit.click();
  return "clicked";
}
"""

# centang tepat opsi yang diminta, lepas sisanya
JS_SET_CHECKBOXES = r"""
([gid, wanted]) => {
  const clean = (s) => (s || "").replace(/[\s\u2060\u200b\u00a0]+/g, " ").trim().toLowerCase();
  const want = new Set(wanted.map(clean));
  const boxes = [...document.querySelectorAll("input[type=checkbox]")].filter((b) => b.id.startsWith(gid + "_A_"));
  const label = (cb) => {
    const lab = (cb.labels && cb.labels[0]) || cb.closest("label") || cb.nextElementSibling;
    return clean(lab ? lab.innerText : "");
  };
  if (!boxes.some((cb) => want.has(label(cb)))) return "no-option";
  for (const cb of boxes) if (cb.checked !== want.has(label(cb))) cb.click();
  return "clicked";
}
"""

# seluruh teks yang terlihat, termasuk di dalam shadow DOM (dialog LinkedIn)
JS_VISIBLE_TEXT = r"""
(() => {
  const out = [document.body ? document.body.innerText : ""];
  const visit = (root) => root.querySelectorAll("*").forEach((el) => {
    if (!el.shadowRoot) return;
    [...el.shadowRoot.children].forEach((c) => { if (c.innerText) out.push(c.innerText); });
    visit(el.shadowRoot);
  });
  visit(document);
  return out.join("\n");
})()
"""


def log(*a) -> None:
    print(*a, flush=True)


def shot(page, name: str) -> str:
    core.OUT.mkdir(exist_ok=True)
    p = OUT / f"{name}.png"
    try:
        # timeout pendek: screenshot hanya bukti, jangan sampai menggagalkan lamaran
        page.screenshot(path=str(p), timeout=8000, animations="disabled")
    except Exception as exc:  # noqa: BLE001
        print(f"   (screenshot dilewati: {str(exc)[:60]})", flush=True)
        return ""
    core.harden_file(p)
    return str(p)


def _visible_enabled(loc):
    try:
        return loc.count() and loc.first.is_visible() and loc.first.is_enabled()
    except Exception:  # noqa: BLE001
        return False


def click_text(page, text: str, wait: int = 2500) -> bool:
    """Klik elemen pertama yang terlihat DAN aktif.

    Catatan: tombol JobStreet sering diberi karakter tak terlihat (U+2060) dan
    dirender ganda (desktop/mobile), jadi .first bisa kena elemen tersembunyi.
    """
    for sel in (f"button:has-text('{text}')", f"[role=button]:has-text('{text}')",
                f"a:has-text('{text}')"):
        loc = page.locator(sel)
        try:
            n = loc.count()
        except Exception:  # noqa: BLE001
            continue
        for i in range(min(n, 6)):
            el = loc.nth(i)
            try:
                if not el.is_visible() or not el.is_enabled():
                    continue
                try:
                    el.scroll_into_view_if_needed(timeout=3000)
                except Exception:  # noqa: BLE001
                    pass
                el.click(timeout=8000)
                page.wait_for_timeout(wait)
                return True
            except Exception:  # noqa: BLE001
                continue
    return False


def click_continue(page, tries: int = 3, wait: int = 5000) -> bool:
    """Continue kadang belum muncul tepat setelah upload CV — tunggu dan ulangi."""
    for _ in range(tries):
        loc = page.locator("[data-testid='continue-button']")
        try:
            if loc.count() and loc.first.is_visible() and loc.first.is_enabled():
                loc.first.click(timeout=8000)
                page.wait_for_timeout(wait)
                return True
        except Exception:  # noqa: BLE001
            pass
        if click_text(page, "Continue", wait):
            return True
        page.wait_for_timeout(3000)
        try:
            page.mouse.wheel(0, 600)
        except Exception:  # noqa: BLE001
            pass
    return False


SUBMIT_SELECTORS = (
    "[data-testid='review-submit-application']",
    "button:has-text('Submit application')",
    "button:has-text('Kirim lamaran')",
    "button:text-is('Submit')",
    "button:text-is('Kirim')",
    "[role=button]:text-is('Submit')",
)


def find_submit_button(page):
    """Return locator tombol submit yang terlihat & aktif, atau None.

    Hati-hati: tombol konfirmasi "Submitted"/"Terkirim" tidak boleh ikut match.
    """
    for sel in SUBMIT_SELECTORS:
        loc = page.locator(sel)
        try:
            n = loc.count()
        except Exception:  # noqa: BLE001
            continue
        for i in range(min(n, 4)):
            el = loc.nth(i)
            try:
                if not (el.is_visible() and el.is_enabled()):
                    continue
                label = ""
                try:
                    label = ((el.inner_text() or "") + " " + (el.get_attribute("aria-label") or "")).lower()
                except Exception:  # noqa: BLE001
                    pass
                if "submitted" in label or "terkirim" in label:
                    continue
                return el
            except Exception:  # noqa: BLE001
                continue
    return None


def pick_or_upload_resume(page, cv_key: str) -> str:
    # 1) pilih radio CV yang nama filenya sama persis
    try:
        texts = page.evaluate(
            """() => [...document.querySelectorAll("input[type=radio]")].map((r) => {
              if (r.offsetParent === null) return "";
              if (r.labels && r.labels.length && r.labels[0].innerText) return r.labels[0].innerText;
              const p = r.closest("label") || (r.parentElement && r.parentElement.parentElement);
              return p ? p.innerText : "";
            })"""
        )
        idx = next((i for i, t in enumerate(texts or []) if core.cv_matches(cv_key, t)), None)
        if idx is not None:
            page.evaluate("(i) => document.querySelectorAll('input[type=radio]')[i].click()", idx)
            page.wait_for_timeout(1200)
            return f"dipilih: {core.clean(texts[idx])[:60]}"
    except Exception:  # noqa: BLE001
        pass

    # 2) sebagian tampilan memakai label tanpa radio yang terlihat
    try:
        labels = page.locator("label")
        for i in range(min(labels.count(), 60)):
            el = labels.nth(i)
            if el.is_visible() and core.cv_matches(cv_key, el.inner_text()):
                el.click()
                page.wait_for_timeout(1200)
                return f"dipilih: {cv_key}"
    except Exception:  # noqa: BLE001
        pass

    cv_path = CV_DIR / cv_key
    if not cv_path.exists():
        return f"CV {cv_key} tidak ditemukan"

    def _resume_input():
        """Halaman JobStreet punya beberapa input file; yang pertama khusus foto (jpg/png)."""
        n = page.locator("input[type=file]").count()
        for i in range(n):
            inp = page.locator("input[type=file]").nth(i)
            accept = (inp.get_attribute("accept") or "").lower()
            if "pdf" in accept or "doc" in accept:
                return inp
        return None

    try:
        inp = _resume_input()
        if inp is not None:
            inp.set_input_files(str(cv_path))
            page.wait_for_timeout(7000)
            return f"diunggah via input: {cv_key}"
    except Exception:  # noqa: BLE001
        pass

    btns = page.locator("button:has-text('Upload')")
    for i in range(min(btns.count(), 4)):
        try:
            btn = btns.nth(i)
            if not btn.is_visible():
                continue
            with page.expect_file_chooser(timeout=8000) as fc:
                btn.click()
            fc.value.set_files(str(cv_path))
            page.wait_for_timeout(7000)
            return f"diunggah via tombol Upload: {cv_key}"
        except Exception:  # noqa: BLE001
            continue
    return "GAGAL unggah/pilih resume"


def resume_failed(resume: str) -> bool:
    r = (resume or "").lower()
    return r.startswith("gagal") or "tidak ditemukan" in r or "tidak ada" in r or "tidak ketemu" in r


def write_cover_letter(page, letter: str) -> str:
    if not letter:
        return "surat kosong"

    # JobStreet menampilkan "Write a cover letter" sebagai opsi radio/label, bukan textarea.
    opened = False
    for sel in ("label:has-text('Write a cover letter')", "text=Write a cover letter",
                "label:has-text('Tulis surat lamaran')"):
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.click()
                page.wait_for_timeout(1800)
                opened = True
                break
        except Exception:  # noqa: BLE001
            continue

    try:
        ta = page.locator("textarea[id*='coverLetter']").first
        if not (ta.count() and ta.is_visible()):
            ta = page.locator("textarea").first
        if ta.count() and ta.is_visible():
            ta.click()
            ta.fill(letter)
            page.wait_for_timeout(700)
            return f"surat diisi ({len(letter)} char)"
    except Exception:  # noqa: BLE001
        pass
    return "textarea surat tidak ketemu" if opened else "opsi 'Write a cover letter' tidak ketemu"


def answer_candidates(want: str) -> list[str]:
    return matching.answer_candidates(want)


def resolve_value(rule_value: str, screen: dict) -> str:
    if rule_value == "salary":
        return str(screen.get("expected_salary_text", "") or "")
    if rule_value == "experience":
        return str(screen.get("years_experience_text", "") or "")
    if rule_value == "qualification":
        return str(screen.get("qualification_text", "") or "")
    if rule_value == "current_salary":
        return str(screen.get("current_salary_text", "") or "")
    if rule_value == "bachelor":
        # "Yes" hanya kalau pendidikan yang kamu isi memang S1 ke atas
        qual = str(screen.get("qualification_text", "") or "")
        ok = re.search(r"\b(s-?[123]|d-?4|bachelor|sarjana|master|magister|doctor|phd)\b", qual, re.I)
        return "Yes" if ok else ""
    if isinstance(rule_value, str) and rule_value.startswith("skill:"):
        # klaim skill hanya kalau skill-nya memang tercantum di profile.yaml
        skill = rule_value[len("skill:"):].strip()
        return "Yes" if any(matching.mentions_known_term(t, [skill])
                            for t in screen.get("known_terms") or []) else ""
    return str(rule_value or "")


def is_blocked(question: str, screen: dict) -> bool:
    """Topik terblokir (regex, case-insensitive) → tidak boleh dijawab otomatis."""
    q = question or ""
    for pat in screen.get("blocked_topics") or []:
        try:
            if re.search(str(pat), q, re.I):
                return True
        except re.error:
            if str(pat).lower() in q.lower():
                return True
    return False


def match_rule(question: str, screen: dict) -> str | None:
    """Jawaban dari aturan pertama yang cocok; None/'' = tidak ada jawaban (berhenti)."""
    q = question or ""
    if is_blocked(q, screen):
        return None
    for rule in screen.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        pat = rule.get("match")
        if not isinstance(pat, str):
            continue
        try:
            if re.search(pat, q, re.I):
                if rule.get("value") == "experience":
                    return matching.experience_answer(q, screen)
                if rule.get("value") == "skill":
                    return "Yes" if matching.skill_claim(q, screen.get("known_terms")) else ""
                value = resolve_value(rule.get("value", ""), screen)
                return "" if core.is_placeholder(value) else value      # belum diisi = berhenti
        except re.error:
            continue
    return None


def positive_fallback_enabled(screen: dict) -> bool:
    return bool(screen.get("positive_fallback", False))


POSITIVE_WORDS = (
    "yes", "ya", "bersedia", "siap", "bachelor", "sarjana", "s1", "master", "advanced",
    "fluent", "expert", "mahir", "immediately", "segera", "all", "semua", "full",
    "word", "excel", "powerpoint", "outlook", "profesional", "professional",
)
NEGATIVE_WORDS = (
    "no", "tidak", "none", "belum", "not available", "tidak bersedia", "diploma 1",
    "diploma 2", "diploma 3", "beginner", "pemula", "basic", "dasar", "kurang",
)


def positive_pick(options: list[str]) -> str | None:
    """Pilih opsi paling menguntungkan: 'Ya/Bersedia/Bachelor/Expert' menang atas
    'Tidak/None/Diploma 1'. Dipakai saat tidak ada aturan yang cocok."""
    best, best_score = None, float("-inf")
    for o in options:
        t = (o or "").strip().lower()
        if not t:
            continue
        score = 0.0
        for k in POSITIVE_WORDS:
            if core.phrase_in(k, t):
                score += 2
        for k in NEGATIVE_WORDS:
            if core.phrase_in(k, t):
                score -= 3
        score += min(len(t), 40) / 100  # tie-break: opsi yang lebih spesifik
        if score > best_score:
            best, best_score = o, score
    return best


def pick_option(options: list[str], want: str) -> str | None:
    return matching.pick_option(options, want)


def click_radio(page, q: dict, text: str) -> bool:
    """Klik radio berlabel persis `text` di pertanyaan `q`."""
    return str(page.evaluate(JS_CLICK_RADIO, [q.get("tag", ""), q.get("question", ""), text])).startswith("clicked")


def _append_question_log(entry: dict) -> None:
    try:
        core.ensure_out_dirs()
        p = OUT / "questions.jsonl"
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        core.harden_file(p)
    except OSError:
        pass


def _qkey(q: dict) -> str:
    return f"{q.get('kind', '')}|{q.get('id', '')}|{q.get('question', '')}"


def answer_questions(page, screen: dict, job_id: str = "",
                     _processed: set[str] | None = None, _depth: int = 0) -> tuple[int, list[str]]:
    try:
        qs = json.loads(page.evaluate(JS_QUESTIONS))
    except Exception as exc:  # noqa: BLE001
        return 0, [f"gagal baca pertanyaan: {exc}"]

    answered, unresolved = 0, []
    fallback_on = positive_fallback_enabled(screen)
    processed = _processed if _processed is not None else set()

    def logq(question: str, kind: str, answer, status: str) -> None:
        _append_question_log({
            "ts": core.now_iso(), "job_id": job_id, "q": question, "kind": kind,
            "answer": answer, "status": status, "options": (q.get("options") or [])[:30],
        })

    for q in qs:
        key = _qkey(q)
        if key in processed:
            continue
        processed.add(key)
        question = q.get("question", "")
        kind = q.get("kind", "")
        try:
            # 1) Topik terblokir SELALU berhenti — tidak pernah di-fallback.
            if is_blocked(question, screen):
                unresolved.append(f"[blocked] {question[:110]}")
                logq(question, kind, None, "blocked")
                continue

            want = match_rule(question, screen)
            status = "answered"

            # 2) arahan user: pertanyaan yang belum punya aturan dijawab positif
            #    HANYA jika positive_fallback: true (default false).
            if not want:
                if fallback_on and kind in ("radio", "checkbox"):
                    want = "Yes"
                    status = "fallback"
                else:
                    unresolved.append(f"[{kind}] {question[:110]}")
                    logq(question, kind, None, "unresolved")
                    continue

            options = q.get("options") or []
            if kind == "select":
                opt = matching.choose_option(options, want)
                if not opt and fallback_on:
                    opt, status = positive_pick(options), "fallback"
                if opt:
                    sel = f"select[data-aa-q='{q['tag']}']" if q.get("tag") else f"select[id='{q['id']}']"
                    page.locator(sel).first.select_option(label=opt)
                picked = opt

            elif kind == "checkbox":
                picks = matching.choose_checkboxes(options, want, screen.get("known_terms") or [])
                if not picks and fallback_on and want == "Yes":
                    picks = [o for o in options if o and not matching.is_negative(o)]
                    status = "fallback"
                if picks and not str(page.evaluate(JS_SET_CHECKBOXES, [q["id"], picks])).startswith("clicked"):
                    picks = []
                picked = ", ".join(picks)

            elif kind == "text":
                picked = matching.text_answer(question, want, numeric=bool(q.get("numeric")))
                if picked:
                    page.locator(f"[data-aa-q='{q['tag']}']").first.fill(picked)

            else:
                opt = matching.choose_option(options, want)
                if not opt and fallback_on:
                    opt, status = positive_pick(options), "fallback"
                picked = opt if opt and click_radio(page, q, opt) else None

            if picked:
                answered += 1
                logq(question, kind, picked, status)
            else:
                unresolved.append(f"[{kind}] jawaban '{want}' tidak cocok untuk: {question[:70]}"
                                  + (f" (opsi: {', '.join(options)[:80]})" if options else ""))
                logq(question, kind, want, "unresolved")
            page.wait_for_timeout(600)
        except Exception as exc:  # noqa: BLE001
            unresolved.append(f"error saat menjawab '{question[:60]}': {str(exc)[:70]}")
            logq(question, kind, None, "error")

    # pertanyaan kondisional bisa muncul setelah pertanyaan sebelumnya dijawab:
    # scan ulang maksimal 2x selama ada kemajuan dan tidak ada unresolved
    if answered and not unresolved and _depth < 2:
        try:
            again = json.loads(page.evaluate(JS_QUESTIONS))
        except Exception:  # noqa: BLE001
            again = []
        if any(_qkey(q) not in processed for q in again):
            more_answered, more_unresolved = answer_questions(
                page, screen, job_id=job_id, _processed=processed, _depth=_depth + 1,
            )
            answered += more_answered
            unresolved.extend(more_unresolved)
    return answered, unresolved


# ------------------------------------------------------------------ status halaman
_LOGIN_PATH = re.compile(r"/(login|signin|sign-in|auth|oauth)\b", re.I)
_CHALLENGE = re.compile(r"just a moment|tunggu sebentar|verify you are human|attention required", re.I)


def _host_is(host: str, *domains: str) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def classify_url(url: str) -> str:
    """'jobstreet' | 'login' | 'external', ditentukan dari HOST (bukan teks di query string)."""
    u = urlparse(url or "")
    host = (u.hostname or "").lower()
    if _host_is(host, "seek.com", "seek.com.au"):
        return "login"            # halaman akun SEEK = sesi JobStreet habis
    if _host_is(host, "jobstreet.com", "jobstreet.co.id"):
        return "login" if host.startswith(("login.", "accounts.")) or _LOGIN_PATH.search(u.path) else "jobstreet"
    return "external"


def is_challenge(page) -> bool:
    """Halaman verifikasi Cloudflare/captcha, bukan formulir lamaran."""
    try:
        return bool(_CHALLENGE.search(page.title() or ""))
    except Exception:  # noqa: BLE001
        return False


def page_problem(page) -> dict | None:
    """Hasil akhir kalau halaman bukan lagi formulir JobStreet; None = aman lanjut."""
    url = page.url or ""
    kind = classify_url(url)
    if kind != "jobstreet":
        return {"result": "login_required" if kind == "login" else "external_site", "url": url}
    if is_challenge(page):
        return {"result": "challenge", "url": url}
    return None


# hasil yang berarti seluruh batch harus berhenti (lowongannya sendiri tidak bermasalah)
SESSION_RESULTS = ("login_required", "challenge")


# ------------------------------------------------------------------ konfirmasi terkirim
_SENT = re.compile(
    r"\b(application|lamaran|lamaranmu)\b[^\n]{0,60}\b(sent|submitted|received|terkirim|dikirim|dikirimkan|diterima)\b|"
    r"\b(successfully|berhasil)\s+(applied|submitted|sent|melamar|mengirim|terkirim|dikirim)|"
    r"\byou(?:'ve| have)\s+(?:successfully\s+)?applied\b|\b(?:kamu|anda) (?:telah|sudah|berhasil) melamar\b", re.I)
_NOT_SENT = re.compile(
    r"\b(not|cannot|unable|error|failed|fail|will|would|once|when|before|after|if|until|"
    r"gagal|belum|tidak|akan|setelah|sebelum|jika|kalau)\b|n't\b", re.I)
_SENT_URL = re.compile(r"/(success|submitted|confirmation|completed?)(?:[/?#]|$)", re.I)


def sent_messages(text: str) -> set[str]:
    """Kalimat di halaman yang menyatakan lamaran SUDAH terkirim (bukan 'gagal'/'akan')."""
    parts = re.split(r"[.!?\n]+", (text or "").replace("’", "'"))
    return {core.clean(p).lower() for p in parts if _SENT.search(p) and not _NOT_SENT.search(p)}


def visible_text(page) -> str:
    try:
        return str(page.evaluate(JS_VISIBLE_TEXT) or "")
    except Exception:  # noqa: BLE001
        return ""


def wait_until_sent(page, before: set[str], url_before: str, tries: int = 8) -> bool:
    """Tunggu bukti POSITIF bahwa lamaran terkirim.

    Tombol Submit yang hilang/nonaktif bukan bukti: itu juga terjadi saat server
    menolak, captcha muncul, atau halaman error. Kalimat yang sudah ada sebelum
    klik (`before`) tidak dihitung.
    """
    for _ in range(tries):
        page.wait_for_timeout(1500)
        url = page.url or ""
        if url != url_before and _SENT_URL.search(url):
            return True
        if sent_messages(visible_text(page)) - before:
            return True
    return False


def run_flow(page, job_id: str, row, letter: str, screen: dict, submit: bool) -> dict:
    """Satu alur lamaran JobStreet. Return dict hasil, tidak pernah menebak jawaban."""
    page.goto(f"https://id.jobstreet.com/job/{job_id}/apply",
              wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(4000)
    for _ in range(6):                      # interstitial Cloudflare sering hilang sendiri
        if not is_challenge(page):
            break
        page.wait_for_timeout(5000)

    # sebagian employer mengalihkan lamaran ke situs karir mereka sendiri;
    # redirect ke halaman login = sesi kedaluwarsa, bukan lowongan eksternal.
    # URL modern bisa /id/job/<id>/apply maupun /job/<id>/apply.
    problem = page_problem(page)
    if problem:
        return problem
    if "/apply" not in urlparse(page.url or "").path.lower():
        return {"result": "external_site", "url": page.url}

    resume = pick_or_upload_resume(page, row["cv_id"])
    if resume_failed(resume):
        return {"result": "needs_review", "resume": resume,
                "unresolved": [f"resume: {resume}"], "shot": shot(page, f"apply2-{job_id}")}

    surat = write_cover_letter(page, letter)
    info = {"resume": resume, "surat": surat, "answered": 0, "unresolved": []}

    if not click_continue(page):
        return {**info, "result": "no_continue"}

    # langkah setelah dokumen bervariasi (pertanyaan employer, role-requirements,
    # update profil, review): jawab, lalu Continue sampai tombol Submit muncul.
    q_state: set[str] = set()
    for step in range(5):
        problem = page_problem(page)
        if problem:
            return {**info, **problem}
        answered, unresolved = answer_questions(page, screen, job_id=job_id, _processed=q_state)
        info["answered"] += answered
        if unresolved:
            return {**info, "unresolved": unresolved, "result": "needs_review",
                    "shot": shot(page, f"apply2-{job_id}")}
        if step == 4 or find_submit_button(page) is not None or not click_continue(page, tries=2):
            break
    info["shot"] = shot(page, f"apply3-{job_id}")

    problem = page_problem(page)            # jangan pernah klik Submit di situs lain
    if problem:
        return {**info, **problem}
    btn = find_submit_button(page)
    if not submit:
        info["result"] = "ready" if btn is not None else "submit_button_not_found"
        return info
    if btn is None:
        info["result"] = "submit_button_not_found"
        return info
    try:
        btn.scroll_into_view_if_needed(timeout=3000)
    except Exception:  # noqa: BLE001
        pass

    before, url_before = sent_messages(visible_text(page)), page.url or ""
    # Mulai dari klik, apa pun yang terjadi tidak boleh dicatat sebagai gagal biasa:
    # lamaran mungkin sudah terkirim, dan mencoba ulang berarti melamar dua kali.
    try:
        btn.click(timeout=8000)
        sent = wait_until_sent(page, before, url_before) and find_submit_button(page) is None
    except Exception as exc:  # noqa: BLE001
        sent = False
        info["error"] = str(exc)[:120]
    info["result"] = "submitted" if sent else "submit_unconfirmed"
    if not sent:
        info["after"] = f"{page.url} | {core.clean(visible_text(page))[:200]}"
    info["shot"] = shot(page, f"apply-done-{job_id}")
    return info


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--prepare", help="portal:job_id — isi formulir, jangan submit")
    g.add_argument("--submit", help="portal:job_id — isi formulir lalu submit")
    ap.add_argument("--cdp", default=CDP)
    args = ap.parse_args()

    target = args.prepare or args.submit
    portal, sep, job_id = target.partition(":")
    if not sep or not job_id or portal != "jobstreet":
        log("target harus berbentuk jobstreet:<job_id>")
        return 2

    conn = core.connect()
    row = conn.execute("SELECT * FROM jobs WHERE portal=? AND job_id=?", (portal, job_id)).fetchone()
    if not row:
        log(f"{target} tidak ada di DB")
        return 1
    if not row["cv_id"]:
        log("STOP: lowongan tidak match dengan CV mana pun")
        return 1
    if args.submit and core.has_submitted_or_unconfirmed(conn, portal, job_id):
        log("STOP: lowongan ini sudah pernah terkirim / belum terkonfirmasi (ada di applications)")
        return 1

    profile = core.load_profile()
    screen = core.load_screen()
    cfg = core.load_config()
    if not core.preflight_ok(profile, screen, cfg):
        return 2
    letter_file = core.COVERLETTER_DIR / f"{portal}-{job_id}.md"
    letter = core.letter_body(letter_file.read_text(encoding="utf-8")) if letter_file.exists() else ""

    log(f"lowongan : {row['title']} — {row['company']}")
    log(f"CV       : {row['cv_id']}")
    log(f"surat    : {letter_file.name if letter_file.exists() else 'belum ada'}")

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(args.cdp, timeout=20000)
        if not browser.contexts:
            log("Chrome tidak punya context/tab — buka Chrome bot dulu")
            return 1
        page = browser.contexts[0].new_page()
        try:
            info = run_flow(page, job_id, row, letter, screen, submit=bool(args.submit))
        except Exception as exc:  # noqa: BLE001
            info = {"result": "error", "error": str(exc)[:150]}
        if info.get("result") not in SESSION_RESULTS:   # login/captcha: biarkan tab terbuka
            try:
                page.close()
            except Exception:  # noqa: BLE001
                pass

    log(f"hasil    : {info.get('result')}")
    log(f"resume   : {info.get('resume', '')}")
    log(f"surat    : {info.get('surat', '')}")
    log(f"terjawab : {info.get('answered', 0)} | belum: {len(info.get('unresolved') or [])}")
    for u in info.get("unresolved") or []:
        log(f"  ? {u}")
    if info.get("after"):
        log(f"setelah klik Submit: {info['after']}")
    if info.get("result") in SESSION_RESULTS:
        log("STOP: login ulang / selesaikan captcha di tab yang terbuka, lalu jalankan lagi.")
        return 2

    if not args.submit:
        if info.get("result") == "needs_review":
            log("\nSTOP: ada pertanyaan yang tidak bisa dijawab dari aturan. Tidak dilanjutkan.")
            log(f"screenshot: {info.get('shot', '')}")
            return 2
        if info.get("result") == "ready":
            log("\nsiap submit. jalankan dengan --submit untuk mengirim.")
            return 0
        log(f"\nbelum siap submit: {info.get('result')}")
        return 1

    core.record_application(conn, portal, job_id, row["cv_id"], str(letter_file),
                            info.get("result", "unknown"), info.get("shot", ""))
    if info.get("result") == "submitted":
        conn.execute("UPDATE jobs SET status='applied' WHERE portal=? AND job_id=?", (portal, job_id))
    conn.commit()
    log(f"\n{info.get('result')} | bukti: {info.get('shot', '')}")
    if info.get("result") == "needs_review":
        return 2
    return 0 if info.get("result") == "submitted" else 1


if __name__ == "__main__":
    raise SystemExit(main())
