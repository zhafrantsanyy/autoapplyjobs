#!/usr/bin/env python3
"""Apply JobStreet lewat Chrome user (CDP) dengan aturan screening + gerbang submit.

Alur nyata JobStreet (terverifikasi dari DOM):
  1. Choose documents          → pilih/upload Resumé + cover letter
  2. Answer employer questions → pertanyaan screening (select/radio/textarea)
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
import sqlite3
from pathlib import Path

from playwright.sync_api import sync_playwright

import core

HERE = Path(__file__).resolve().parent
DB = core.DB
OUT = core.OUT
CV_DIR = core.CV_DIR
CDP = "http://127.0.0.1:9222"

JS_QUESTIONS = """
(() => {
  const vis = (e) => !!(e && e.offsetParent !== null);
  const clean = (s) => (s || "").replace(/\\s+/g, " ").trim();
  const out = [];

  // select: pertanyaan ada di <label for="<id>">
  document.querySelectorAll("select[id^='question-'], select[id^='questionnaire']").forEach((s) => {
    if (!vis(s)) return;
    const lab = document.querySelector(`label[for='${s.id}']`);
    out.push({
      kind: "select", id: s.id,
      question: clean(lab ? lab.innerText : ""),
      options: [...s.options].map((o) => o.text),
    });
  });

  // radio: pertanyaan ada di <legend> dalam fieldset[role=radiogroup]
  document.querySelectorAll("fieldset[role='radiogroup']").forEach((fs) => {
    if (!vis(fs)) return;
    const legend = fs.querySelector("legend");
    out.push({ kind: "radio", id: fs.id || "", question: clean(legend ? legend.innerText : ""), options: [] });
  });

  // checkbox group (mis. "Produk Microsoft Office apa saja yang bisa kamu gunakan?")
  // tidak dibungkus fieldset; id opsinya berpola ID_Q_<q>_V_<v>_A_<a>
  const boxes = [...document.querySelectorAll("input[type=checkbox]")].filter((b) => b.offsetParent && /^ID_Q_/.test(b.id));
  const groups = {};
  boxes.forEach((b) => {
    const m = b.id.match(/^(ID_Q_\\d+_V_\\d+)_A_\\d+$/);
    if (!m) return;
    (groups[m[1]] = groups[m[1]] || []).push(b);
  });
  Object.entries(groups).forEach(([gid, arr]) => {
    let anc = arr[0].parentElement;
    while (anc && !arr.every((b) => anc.contains(b))) anc = anc.parentElement;
    const full = clean(anc ? anc.innerText : "");
    const firstLab = clean((arr[0].labels && arr[0].labels[0] ? arr[0].labels[0].innerText : "") || "");
    const qtext = firstLab ? full.split(firstLab)[0] : full.slice(0, 120);
    out.push({ kind: "checkbox", id: gid, question: clean(qtext), options: [] });
  });

  return JSON.stringify(out.slice(0, 100));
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


def pick_or_upload_resume(page, cv_key: str, conn: sqlite3.Connection | None = None) -> str:
    tokens = core.cv_tokens(conn, cv_key) or ([cv_key] if cv_key else [])

    # 1) klik radio CV lewat JS (paling andal: label/div pembungkus tidak konsisten)
    for tok in tokens:
        try:
            hit = page.evaluate(
                """(tok) => {
                  const t = tok.toLowerCase();
                  const rs = [...document.querySelectorAll("input[type=radio]")].filter((r) => r.offsetParent !== null);
                  for (const r of rs) {
                    let txt = "";
                    if (r.labels && r.labels.length) txt = r.labels[0].innerText || "";
                    if (!txt) { const p = r.closest("label") || (r.parentElement && r.parentElement.parentElement); txt = p ? p.innerText : ""; }
                    if ((txt || "").toLowerCase().includes(t)) { r.click(); return txt.replace(/\\s+/g, " ").trim().slice(0, 60); }
                  }
                  return "";
                }""",
                tok,
            )
            if hit:
                page.wait_for_timeout(1200)
                return f"dipilih: {hit}"
        except Exception:  # noqa: BLE001
            continue

    for tok in tokens:
        try:
            label = page.locator("label").filter(has_text=tok).first
            if label.count() and label.is_visible():
                label.click()
                page.wait_for_timeout(1200)
                return f"dipilih: {tok}"
        except Exception:  # noqa: BLE001
            continue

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


ANSWER_ALIASES = {
    "yes": ["ya", "yes", "bersedia", "saya bersedia", "true"],
    "no": ["tidak", "no", "tidak bersedia", "false"],
    "1 month": ["1 month", "1 bulan", "satu bulan", "one month", "30 hari"],
    "bachelor degree (s1)": ["bachelor degree", "bachelor's degree", "bachelor", "s1", "sarjana",
                            "s1 / bachelor degree", "diploma 4 / s1"],
    "advanced": ["advanced", "fluent", "professional working", "full professional", "native", "mahir", "lanjutan"],
    "native": ["native", "fluent", "fasih", "mother tongue", "bahasa ibu", "native or bilingual"],
    "immediately": ["segera", "immediately", "asap", "dapat segera",
                    "none, i'm ready to go now", "less than 1 month", "kurang dari 1 bulan"],
    "indonesian citizen": ["wni", "warga negara indonesia", "indonesian citizen"],
}


def answer_candidates(want: str) -> list[str]:
    w = want.strip().lower()
    return [want] + [a for a in ANSWER_ALIASES.get(w, []) if a.lower() != w]


def resolve_value(rule_value: str, screen: dict) -> str:
    if rule_value == "salary":
        return str(screen.get("expected_salary_text", "") or "")
    if rule_value == "experience":
        return str(screen.get("years_experience_text", "") or "")
    if rule_value == "qualification":
        return str(screen.get("qualification_text", "") or "")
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
                return resolve_value(rule.get("value", ""), screen)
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
    """Cocokkan jawaban ke opsi: exact dulu, lalu substring, lalu angka."""
    w = (want or "").strip().lower()
    if not w:
        return None
    for o in options:
        if (o or "").strip().lower() == w:
            return o
    for o in options:
        if w in (o or "").strip().lower():
            return o
    nums_w = re.findall(r"\d+", (want or "").replace(".", "").replace(",", ""))
    # angka hanya dipakai kalau jawabannya memang singkat & numerik ("4 years", "Rp 10 million").
    # Tanpa penjagaan ini, "Bachelor Degree (S1)" cocok ke "Diploma 1" karena angka 1.
    if nums_w and re.fullmatch(r"[^\d]{0,14}\d+[^\d]{0,14}", (want or "").strip()):
        target = nums_w[0]
        for o in options:
            if target in re.findall(r"\d+", (o or "").replace(".", "").replace(",", "")):
                return o
    return None


def click_radio_by_text(page, question: str, text: str) -> bool:
    """Klik radio di fieldset pertanyaan tertentu yang labelnya persis `text`."""
    res = page.evaluate(
        """([question, target]) => {
          const clean = (s) => (s || "").replace(/[\\u2060\\u00a0]/g, " ").replace(/\\s+/g, " ").trim().toLowerCase();
          const fs = [...document.querySelectorAll("fieldset[role='radiogroup']")]
            .find((f) => clean((f.querySelector("legend") || {}).innerText || "").includes(clean(question).slice(0, 60)));
          if (!fs) return "no-fieldset";
          const own = (r) => {
            if (r.labels && r.labels.length) return clean(r.labels[0].innerText);
            const sib = r.nextElementSibling;
            if (sib && clean(sib.innerText)) return clean(sib.innerText);
            const par = r.closest("label") || r.parentElement;
            return clean(par ? par.innerText : "");
          };
          const hit = [...fs.querySelectorAll("input[type=radio]")].find((r) => own(r) === clean(target));
          if (!hit) return "no-match";
          hit.click();
          return "clicked";
        }""",
        [question, text],
    )
    return str(res) == "clicked"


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
    return f"{q.get('kind', '')}|{q.get('id') or q.get('question', '')}"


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
            "answer": answer, "status": status,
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

            if kind == "select":
                sel = page.locator(f"select[id='{q['id']}']").first
                opt = None
                for cand in answer_candidates(want):
                    opt = pick_option(q.get("options", []), cand)
                    if opt:
                        break
                if opt:
                    sel.select_option(label=opt)
                    answered += 1
                    question = f"{question}  [pick: {opt}]" if status == "fallback" else question
                elif fallback_on:
                    best = positive_pick(q.get("options", []))
                    if best:
                        sel.select_option(label=best)
                        opt = best
                        answered += 1
                        status = "fallback"
                        question += f"  [positif: {best}]"
                    else:
                        unresolved.append(f"opsi '{want}' tidak ada di: {question[:80]}")
                        logq(question, kind, want, "unresolved")
                        continue
                else:
                    unresolved.append(f"opsi '{want}' tidak ada di: {question[:80]}")
                    logq(question, kind, want, "unresolved")
                    continue
                logq(question, kind, want, status)

            elif kind == "checkbox":
                # grup centang (mis. "Produk Microsoft Office apa saja yang bisa kamu gunakan?")
                question_l = question.lower()
                if any(k in question_l for k in ("menilai", "rate your", "level of", "proficiency", "tingkat kemampuan")):
                    mode = "single"   # pilihan tunggal: level kemampuan
                elif any(k in question_l for k in ("bahasa apa saja", "which languages", "languages you")):
                    mode = "language"
                elif any(k in question_l for k in ("industri mana", "which industries", "industry")):
                    mode = "industry"
                else:
                    mode = "all"
                res = page.evaluate(
                    """([gid, question, mode, wantLow]) => {
                      const clean = (s) => (s || "").replace(/[\\u2060\\u00a0]/g, " ").replace(/\\s+/g, " ").trim().toLowerCase();
                      let boxes = [...document.querySelectorAll("input[type=checkbox]")].filter((b) => b.id.startsWith(gid + "_A_"));
                      if (!boxes.length) {
                        // tidak ikut pola id: cari container yang teksnya memuat pertanyaan
                        const q = clean(question).slice(0, 40);
                        const holders = [...document.querySelectorAll("div, fieldset")]
                          .filter((el) => el.querySelectorAll("input[type=checkbox]").length && clean(el.innerText).includes(q));
                        const h = holders[holders.length - 1];
                        if (h) boxes = [...h.querySelectorAll("input[type=checkbox]")];
                      }
                      if (!boxes.length) return "no-fieldset";

                      const neg = /(^|\\s)(tidak|no|none|belum|not|not available)(\\s|$)/;
                      const lvl = /(advanced|mahir|expert|fluent|lancar|profesional|professional|native)/;
                      const prefer = {
                        language: /(english|inggris|indonesia|indonesian)/,
                        industry: /(marketing|pemasaran|teknologi|technology|e-?commerce|retail|advertis|media|startup|it\\b|software|profesional|professional)/,
                      }[mode === "single" ? "language" : mode];
                      const label = (cb) => {
                        const lab = (cb.labels && cb.labels[0]) || cb.closest("label");
                        return clean(lab ? lab.innerText : "");
                      };
                      const isNo = /^(no|tidak|none|belum|not available|tidak bersedia)$/.test(wantLow);
                      const isYes = /^(yes|ya|bersedia|siap)$/.test(wantLow);

                      if (isNo) {
                        // jawaban eksplisit "No": centang opsi negatif bila ada, lepas sisanya
                        let picked = false, changed = 0;
                        for (const cb of boxes) {
                          const t = label(cb);
                          const wanted = !picked && (neg.test(t) || (wantLow && t.includes(wantLow)));
                          if (wanted) picked = true;
                          if (cb.checked !== wanted) { cb.click(); changed++; }
                        }
                        return "clicked:" + (changed || 1);
                      }
                      if (wantLow && !isYes) {
                        // jawaban spesifik (bukan Ya/No): centang opsi yang cocok, lepas sisanya
                        let picked = 0, changed = 0;
                        for (const cb of boxes) {
                          const t = label(cb);
                          const wanted = t.includes(wantLow);
                          if (wanted) picked++;
                          if (cb.checked !== wanted) { cb.click(); changed++; }
                        }
                        if (!picked) return "no-option";
                        return "clicked:" + (changed || 1);
                      }

                      if (mode === "single") {
                        // pilihan tunggal: ambil level paling tinggi, lepas sisanya
                        let best = boxes.find((cb) => lvl.test(label(cb)) && !neg.test(label(cb)));
                        if (!best) {
                          const ok = boxes.filter((cb) => !neg.test(label(cb)));
                          best = ok[ok.length - 1];
                        }
                        if (!best) return "no-option";
                        let changed = 0;
                        for (const cb of boxes) {
                          const wanted = cb === best;
                          if (cb.checked !== wanted) { cb.click(); changed++; }
                        }
                        return "clicked:" + (changed || 1);
                      }

                      let changed = 0;
                      for (const cb of boxes) {
                        const t = label(cb);
                        if (prefer) {
                          // pilih tepat yang relevan: centang yang cocok, lepas sisanya
                          const wanted = prefer.test(t) && !neg.test(t);
                          if (cb.checked !== wanted) { cb.click(); changed++; }
                        } else if (!cb.checked && !neg.test(t)) {
                          cb.click();
                          changed++;
                        }
                      }
                      if (!boxes.some((cb) => cb.checked)) return "no-option";
                      return changed ? "clicked:" + changed : "sudah-ok";
                    }""",
                    [q["id"], question, mode, (want or "").strip().lower()],
                )
                if str(res).startswith("clicked") or str(res) == "sudah-ok":
                    answered += 1
                    logq(question, kind, want, status)
                else:
                    unresolved.append(f"{res} pada: {question[:70]}")
                    logq(question, kind, want, "unresolved")
            else:
                res = page.evaluate(
                    """([question, values]) => {
                      const clean = (s) => (s || "").replace(/[\\u2060\\u00a0]/g, " ").replace(/\\s+/g, " ").trim().toLowerCase();
                      const fs = [...document.querySelectorAll("fieldset[role='radiogroup']")]
                        .find((f) => clean((f.querySelector("legend") || {}).innerText || "").includes(clean(question).slice(0, 60)));
                      if (!fs) return "no-fieldset";
                      const own = (r) => {
                        if (r.labels && r.labels.length) return clean(r.labels[0].innerText);
                        const sib = r.nextElementSibling;
                        if (sib && clean(sib.innerText)) return clean(sib.innerText);
                        const par = r.closest("label") || r.parentElement;
                        return clean(par ? par.innerText : "");
                      };
                      const radios = [...fs.querySelectorAll("input[type=radio]")].map((r) => ({ r, t: own(r) }));
                      for (const v of values) {
                        const want = clean(v);
                        const hit = radios.find((x) => x.t === want) || radios.find((x) => x.t.includes(want));
                        if (hit) {
                          hit.r.click();
                          return "clicked:" + hit.t.slice(0, 30);
                        }
                      }
                      return "no-option:" + JSON.stringify({ texts: radios.map((x) => x.t), values: values });
                    }""",
                    [question, answer_candidates(want)],
                )
                if str(res).startswith("clicked"):
                    answered += 1
                    logq(question, kind, want, status)
                elif str(res).startswith("no-option") and fallback_on:
                    best = None
                    try:
                        payload = json.loads(str(res)[len("no-option:"):])
                        best = positive_pick(payload.get("texts") or [])
                    except Exception:  # noqa: BLE001
                        best = None
                    if best and click_radio_by_text(page, question, best):
                        answered += 1
                        question += f"  [positif: {best}]"
                        logq(question, kind, want, "fallback")
                    else:
                        unresolved.append(f"{res} pada: {question[:70]}")
                        logq(question, kind, want, "unresolved")
                else:
                    unresolved.append(f"{res} pada: {question[:70]}")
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


def run_flow(page, job_id: str, row, letter: str, screen: dict, submit: bool,
             conn: sqlite3.Connection | None = None) -> dict:
    """Satu alur lamaran JobStreet. Return dict hasil, tidak pernah menebak jawaban."""
    page.goto(f"https://id.jobstreet.com/job/{job_id}/apply",
              wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(4000)

    # sebagian employer mengalihkan lamaran ke situs karir mereka sendiri;
    # redirect ke halaman login = sesi kedaluwarsa, bukan lowongan eksternal.
    # URL modern bisa /id/job/<id>/apply maupun /job/<id>/apply.
    url = page.url or ""
    low = url.lower()
    if "jobstreet.com" not in low or "/apply" not in low:
        if any(k in low for k in ("login", "/auth", "accounts.seek", "seek.com", "signin")):
            return {"result": "login_required", "url": url}
        return {"result": "external_site", "url": url}

    resume = pick_or_upload_resume(page, row["cv_id"], conn=conn)
    if resume_failed(resume):
        return {"result": "needs_review", "resume": resume,
                "unresolved": [f"resume: {resume}"], "shot": shot(page, f"apply2-{job_id}")}

    surat = write_cover_letter(page, letter)

    if not click_continue(page):
        return {"result": "no_continue", "resume": resume, "surat": surat}

    q_state: set[str] = set()
    answered, unresolved = answer_questions(page, screen, job_id=job_id, _processed=q_state)
    info = {"resume": resume, "surat": surat, "answered": answered, "unresolved": unresolved}
    if unresolved:
        info["result"] = "needs_review"
        info["shot"] = shot(page, f"apply2-{job_id}")
        return info

    # langkah setelah pertanyaan bisa bervariasi (role-requirements, update profil,
    # review, dsb): klik Continue sampai tombol Submit muncul (maks 4 langkah) dan
    # jawab pertanyaan baru yang mungkin muncul di langkah berikutnya.
    for _ in range(4):
        if find_submit_button(page) is not None:
            break
        if not click_continue(page, tries=2):
            break
        more_ans, more_unres = answer_questions(page, screen, job_id=job_id, _processed=q_state)
        info["answered"] += more_ans
        if more_unres:
            info["unresolved"] = more_unres
            info["result"] = "needs_review"
            info["shot"] = shot(page, f"apply2-{job_id}")
            return info
    info["shot"] = shot(page, f"apply3-{job_id}")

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
    btn.click(timeout=8000)
    page.wait_for_timeout(7000)
    after_url = (page.url or "").lower()
    if any(k in after_url for k in ("login", "/auth", "accounts.seek", "seek.com")):
        info["result"] = "login_required"
        info["shot"] = shot(page, f"apply-done-{job_id}")
        return info
    # verifikasi: tombol submit harus sudah hilang (halaman konfirmasi/redirect)
    still = find_submit_button(page) is not None
    info["result"] = "submit_unconfirmed" if still else "submitted"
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
    letter = letter_file.read_text(encoding="utf-8").split("---", 1)[-1].strip() if letter_file.exists() else ""

    log(f"lowongan : {row['title']} — {row['company']}")
    log(f"CV       : {row['cv_id']}")
    log(f"surat    : {letter_file.name if letter_file.exists() else 'belum ada'}")

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(args.cdp, timeout=20000)
        if not browser.contexts:
            log("Chrome tidak punya context/tab — buka Chrome bot dulu (start-chrome.bat)")
            return 1
        page = browser.contexts[0].new_page()
        try:
            info = run_flow(page, job_id, row, letter, screen, submit=bool(args.submit), conn=conn)
        except Exception as exc:  # noqa: BLE001
            info = {"result": "error", "error": str(exc)[:150]}
        finally:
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

    if not args.submit:
        if info.get("result") == "needs_review":
            log("\nSTOP: ada pertanyaan yang tidak bisa dijawab dari aturan. Tidak dilanjutkan.")
            log(f"screenshot: {info.get('shot', '')}")
            return 2
        log("\nsiap submit. jalankan dengan --submit untuk mengirim.")
        return 0 if info.get("result") == "ready" else 1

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
