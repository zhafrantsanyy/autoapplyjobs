#!/usr/bin/env python3
"""Asisten Auto-Fill untuk formulir ATS eksternal (Greenhouse, Lever, Workday, Ashby,
Google Forms, dan situs karier perusahaan).

Prinsip keamanan:
- Bot TIDAK PERNAH menekan tombol Submit di situs eksternal.
- Hanya mengisi kolom standar yang kosong (nama, email, telepon, URL profil, lokasi,
  gaji, surat lamaran, upload CV) serta pertanyaan screening yang cocok dengan
  `screening.yaml` dan bukan `blocked_topics`.
- Tab Chrome dibiarkan terbuka di depan agar pengguna memeriksa dan klik Submit sendiri.

Pakai:
    .venv/bin/python ats_autofill.py --job linkedin:123456
    .venv/bin/python ats_autofill.py --url https://boards.greenhouse.io/company/jobs/123
"""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

import core
import coverletter
import jobstreet_apply as jsa
import manual_list

CDP = "http://127.0.0.1:9222"

_ATS_HOSTS = (
    ("greenhouse", ("greenhouse.io", "job-boards.greenhouse.io")),
    ("lever", ("jobs.lever.co", "lever.co")),
    ("workday", ("myworkdayjobs.com", "workday.com")),
    ("ashby", ("jobs.ashbyhq.com", "ashbyhq.com")),
    ("google_forms", ("docs.google.com/forms", "forms.gle")),
    ("smartrecruiters", ("jobs.smartrecruiters.com", "smartrecruiters.com")),
    ("bamboohr", ("bamboohr.com",)),
    ("icims", ("icims.com",)),
)


def detect_ats(url: str) -> str:
    """Identifikasi platform ATS dari URL lowongan."""
    low = (url or "").strip().lower()
    host = urlparse(low).netloc
    for name, markers in _ATS_HOSTS:
        if any(m in host or m in low for m in markers):
            return name
    return "generic"


def split_name(full_name: str) -> tuple[str, str]:
    parts = [p for p in str(full_name or "").strip().split() if p]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], parts[0]
    return parts[0], " ".join(parts[1:])


def _rule_val(screen: dict, *patterns: str) -> str:
    for r in (screen or {}).get("rules") or []:
        if not isinstance(r, dict):
            continue
        m = str(r.get("match") or "").lower()
        v = str(r.get("value") or "").strip()
        if v and not core.is_placeholder(v) and v.upper() != "N/A" and any(p in m for p in patterns):
            return v
    return ""


def build_field_values(profile: dict, screen: dict, letter: str = "") -> dict[str, str]:
    """Kumpulkan nilai standar yang aman diisi ke formulir eksternal."""
    p = profile or {}
    s = screen or {}
    full_name = "" if core.is_placeholder(p.get("nama")) else str(p.get("nama") or "").strip()
    first, last = split_name(full_name)
    email = "" if core.is_placeholder(p.get("email")) else str(p.get("email") or "").strip()
    phone = "" if core.is_placeholder(p.get("telepon")) else str(p.get("telepon") or "").strip()
    return {
        "full_name": full_name,
        "first_name": first,
        "last_name": last,
        "email": email,
        "phone": phone,
        "linkedin": _rule_val(s, "linkedin url"),
        "github": _rule_val(s, "github url"),
        "portfolio": _rule_val(s, "portfolio url", "blog or portfolio"),
        "location": _rule_val(s, "current location"),
        "company": _rule_val(s, "current company"),
        "title": _rule_val(s, "current (job )?title"),
        "university": _rule_val(s, "^school"),
        "salary": "" if core.is_placeholder(s.get("expected_salary_text")) else str(s.get("expected_salary_text") or ""),
        "cover_letter": (letter or "").strip(),
    }


_FIELD_MATCHERS: tuple[tuple[str, re.Pattern], ...] = (
    ("first_name", re.compile(r"\b(first[\s_-]*name|nama\s*depan|given[\s_-]*name)\b", re.I)),
    ("last_name", re.compile(r"\b(last[\s_-]*name|nama\s*belakang|family[\s_-]*name|surname)\b", re.I)),
    ("full_name", re.compile(r"\b(full[\s_-]*name|your[\s_-]*name|nama\s*lengkap|^nama$|^name$)\b", re.I)),
    ("email", re.compile(r"\b(e-?mail|alamat\s*email)\b", re.I)),
    ("phone", re.compile(r"\b(phone|mobile|telepon|no\.?\s*hp|whatsapp|nomor\s*hp|contact\s*number)\b", re.I)),
    ("linkedin", re.compile(r"\blinkedin\b", re.I)),
    ("github", re.compile(r"\bgithub\b", re.I)),
    ("portfolio", re.compile(r"\b(portfolio|portofolio|website|personal\s*site|blog)\b", re.I)),
    ("location", re.compile(r"\b(city|domisili|current\s*location|kota\s*tinggal|location)\b", re.I)),
    ("company", re.compile(r"\b(current\s*company|perusahaan\s*saat\s*ini|employer)\b", re.I)),
    ("title", re.compile(r"\b(current\s*(job\s*)?title|jabatan\s*saat\s*ini)\b", re.I)),
    ("university", re.compile(r"\b(university|universitas|school|kampus|alma\s*mater)\b", re.I)),
    ("cover_letter", re.compile(r"\b(cover\s*letter|surat\s*lamaran|why\s*do\s*you\s*want|additional\s*information)\b", re.I)),
)


def match_standard_value(label: str, name_attr: str, input_type: str, values: dict[str, str],
                         screen: dict) -> tuple[str, str]:
    """Tentukan (nilai, sumber) untuk satu kolom formulir ATS. Return ('', '') jika tidak pasti."""
    hay = f"{label} {name_attr}".strip()
    if jsa.is_blocked(label or name_attr, screen):
        return "", "blocked"
    if input_type == "email" and values.get("email"):
        return values["email"], "profile:email"
    if input_type == "tel" and values.get("phone"):
        return values["phone"], "profile:phone"
    for key, pat in _FIELD_MATCHERS:
        if pat.search(hay) and values.get(key):
            return values[key], f"profile:{key}"
    # fallback ke aturan screening.yaml untuk pertanyaan eksplisit
    if label:
        ans = jsa.match_rule(label, screen)
        if ans and not core.is_placeholder(ans):
            return str(ans), "screening"
    return "", ""


_JS_COLLECT_FIELDS = r"""
(() => {
  const vis = (e) => !!(e && e.offsetParent !== null && !e.disabled && !e.readOnly);
  const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
  const labelOf = (e) => {
    if (e.labels && e.labels.length) return clean(e.labels[0].innerText);
    const by = (e.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean)
      .map((id) => document.getElementById(id)).filter(Boolean).map((x) => x.innerText).join(" ");
    const wrap = e.closest("[role=listitem], .field, .form-group, label");
    const h = wrap ? wrap.querySelector("label, [role=heading], .label") : null;
    return clean(by || e.getAttribute("aria-label") || (h ? h.innerText : "") || e.getAttribute("placeholder") || "");
  };
  const out = [];
  let idx = 0;
  document.querySelectorAll("input, textarea").forEach((el) => {
    const t = (el.type || "text").toLowerCase();
    if (["hidden", "submit", "button", "reset", "checkbox", "radio", "file"].includes(t)) return;
    if (!vis(el) || (el.value || "").trim()) return;
    el.dataset.aaAts = String(++idx);
    out.push({
      key: el.dataset.aaAts,
      tag: el.tagName.toLowerCase(),
      type: t,
      name: el.name || el.id || "",
      label: labelOf(el),
      required: !!(el.required || el.getAttribute("aria-required") === "true"),
    });
  });
  return JSON.stringify(out.slice(0, 80));
})()
"""


def autofill_page(page, profile: dict, screen: dict, cv_path: Path | None = None, letter: str = "") -> dict:
    """Isi kolom kosong & upload CV pada halaman ATS yang sudah terbuka. Tidak pernah submit."""
    values = build_field_values(profile, screen, letter)
    filled: list[str] = []
    unresolved: list[str] = []
    uploaded_cv = False

    if cv_path and cv_path.is_file():
        try:
            finputs = page.locator("input[type='file']")
            for i in range(min(finputs.count(), 3)):
                fi = finputs.nth(i)
                attrs = ((fi.get_attribute("name") or "") + " " + (fi.get_attribute("id") or "")
                         + " " + (fi.get_attribute("aria-label") or "")).lower()
                if "cover" in attrs and i > 0:
                    continue
                fi.set_input_files(str(cv_path))
                uploaded_cv = True
                filled.append(f"CV ({cv_path.name})")
                break
        except Exception:  # noqa: BLE001
            pass

    try:
        raw = page.evaluate(_JS_COLLECT_FIELDS)
        fields = json.loads(raw) if raw else []
    except Exception:  # noqa: BLE001
        fields = []

    for f in fields:
        label = f.get("label") or f.get("name") or ""
        val, src = match_standard_value(f.get("label") or "", f.get("name") or "", f.get("type") or "", values, screen)
        if not val:
            if f.get("required") or src == "blocked":
                unresolved.append(f"{label} ({src or 'kosong'})")
            continue
        try:
            loc = page.locator(f"[data-aa-ats='{f['key']}']").first
            loc.fill(val, timeout=3000)
            filled.append(f"{label[:40]} [{src}]")
        except Exception:  # noqa: BLE001
            if f.get("required"):
                unresolved.append(f"{label} (gagal isi)")

    return {
        "ats": detect_ats(getattr(page, "url", "") or ""),
        "filled": filled,
        "unresolved": unresolved,
        "uploaded_cv": uploaded_cv,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Auto-fill formulir ATS eksternal (berhenti sebelum Submit)")
    ap.add_argument("--job", help="portal:job_id dari DB")
    ap.add_argument("--url", help="URL formulir ATS langsung")
    ap.add_argument("--cdp", default=CDP)
    args = ap.parse_args()
    if not args.job and not args.url:
        ap.error("butuh --job portal:job_id atau --url <URL>")

    profile = core.load_profile()
    screen = core.load_screen()
    url = args.url or ""
    cv_path: Path | None = None
    letter = ""

    if args.job:
        portal, sep, jid = args.job.partition(":")
        if not sep or not jid:
            print("--job harus berbentuk portal:job_id")
            return 2
        conn = core.connect()
        try:
            row = conn.execute("SELECT * FROM jobs WHERE portal=? AND job_id=?", (portal, jid)).fetchone()
            if row is None:
                print("Lowongan tidak ditemukan di DB")
                return 1
            url = url or manual_list.job_url(row)
            if row["cv_id"]:
                cand = core.CV_DIR / row["cv_id"]
                cv_path = cand if cand.is_file() else None
            safe_jid = re.sub(r"[^\w.-]+", "_", jid)
            lf = core.COVERLETTER_DIR / f"{portal}-{safe_jid}.md"
            if not lf.exists() and row["cv_id"]:
                lf = coverletter.generate(conn, profile, row) or lf
                conn.commit()
            if lf.exists():
                letter = core.letter_body(lf.read_text(encoding="utf-8"))
        finally:
            conn.close()

    if not url:
        print("URL lowongan tidak tersedia")
        return 1

    print(f"Membuka formulir ATS ({detect_ats(url)}): {url}")
    with sync_playwright() as pw:
        browser = core.connect_chrome(pw, args.cdp)
        page = core.open_tab(browser)
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(2.5)
        res = autofill_page(page, profile, screen, cv_path, letter)
        core.show_tab(page)
        print(f"Platform: {res['ats']} | Terisi: {len(res['filled'])} kolom | CV diunggah: {res['uploaded_cv']}")
        for item in res["filled"][:15]:
            print("  +", item)
        if res["unresolved"]:
            print("Perlu diisi manual:")
            for u in res["unresolved"][:10]:
                print("  ?", u)
        print("Tab Chrome dibiarkan terbuka. Periksa semua isian lalu klik Submit sendiri.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
