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
import re
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

import apply_linkedin
import core
import coverletter
import jobstreet_apply as jsa
import manual_list

CDP = "http://127.0.0.1:9222"

_ATS_HOSTS = (
    ("greenhouse", ("greenhouse.io",)),
    ("lever", ("lever.co",)),
    ("workday", ("myworkdayjobs.com", "myworkdaysite.com", "workday.com")),
    ("ashby", ("ashbyhq.com",)),
    ("google_forms", ("forms.gle",)),
    ("smartrecruiters", ("smartrecruiters.com",)),
    ("bamboohr", ("bamboohr.com",)),
    ("icims", ("icims.com",)),
)
# halaman iklan di portal: formulir perusahaannya baru terbuka setelah tombol Apply diklik
_PORTAL_HOSTS = ("linkedin.com", "jobstreet.com", "jobstreet.co.id")
_APPLY_TEXT = re.compile(r"^\s*(apply|lamar)\b", re.I)


def _host(url: str) -> str:
    return (urlparse((url or "").strip()).hostname or "").lower()


def detect_ats(url: str) -> str:
    """Identifikasi platform ATS dari HOST ('clever.com' bukan Lever, begitu juga '?ref=lever.co')."""
    host = _host(url)
    for name, domains in _ATS_HOSTS:
        if jsa._host_is(host, *domains):
            return name
    if host == "docs.google.com" and urlparse(url.strip()).path.startswith("/forms"):
        return "google_forms"
    return "generic"


def on_portal(url: str) -> bool:
    return jsa._host_is(_host(url), *_PORTAL_HOSTS)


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


_FIELD_MATCHERS: tuple[tuple[str, re.Pattern], ...] = tuple((key, re.compile(pat, re.I)) for key, pat in (
    ("first_name", r"\b(first name|nama depan|given name)\b"),
    ("last_name", r"\b(last name|nama belakang|family name|surname)\b"),
    ("full_name", r"\b(full name|your name|nama lengkap)\b|^(legal )?name$|^nama$"),
    ("email", r"\b(e ?mail|surel)\b"),
    ("phone", r"\b(phone|telepon|telp|no hp|nomor hp|whatsapp|contact number|nomor kontak)\b(?! (type|model|country|extension))"
              r"|^mobile( (number|no))?$"),
    ("linkedin", r"\blinkedin\b"),
    ("github", r"\bgithub\b"),
    ("portfolio", r"\b(portfolio|portofolio|personal (web ?)?site|blog)\b|^website( url)?$"),
    ("location", r"\b(current (location|city)|domisili|kota tinggal)\b|^(location|city|kota)( \(?city\)?)?$"),
    ("company", r"\b(current (company|employer)|perusahaan saat ini)\b"),
    ("title", r"\b(current (job )?title|jabatan saat ini)\b"),
    ("university", r"\b(university|universitas|kampus|alma mater)\b|^school( name)?$"),
    ("cover_letter", r"\b(cover letter|surat lamaran|additional information)\b"),
))
# data orang lain: kontak darurat, pemberi referensi, orang tua, atasan
_OTHER_PERSON = re.compile(
    r"\b(emergency|darurat|referr\w*|referen\w*|reference|referensi|relative|kerabat|keluarga|spouse|suami|istri|"
    r"parent|orang tua|ayah|ibu|mother|father|manager|supervisor|atasan|hrd|recruiter|friend|teman)\b", re.I)
# nama teknis yang cukup jelas untuk dipakai walau labelnya tidak dikenali
_NAME_ATTR_KEYS = ("first_name", "last_name", "email", "phone", "linkedin", "github")
MAX_LABEL_WORDS = 6          # lebih panjang dari ini = pertanyaan, bukan nama kolom


def _tidy(text: str) -> str:
    """Label/nama kolom jadi kata biasa: 'candidate[firstName]' jadi 'candidate first name'."""
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text or "")
    text = re.sub(r"\((?:required|optional|wajib|opsional)\)|[*:]", " ", text, flags=re.I)
    return re.sub(r"[\s_\-.\[\]]+", " ", text).strip()


def match_standard_value(label: str, name_attr: str, input_type: str, values: dict[str, str],
                         screen: dict) -> tuple[str, str]:
    """Tentukan (nilai, sumber) untuk satu kolom formulir ATS. Return ('', '') jika tidak pasti."""
    text, name = _tidy(label), _tidy(name_attr)
    if any(jsa.is_blocked(t, screen) for t in (label, text, name) if t):
        return "", "blocked"
    if _OTHER_PERSON.search(text or name):
        return "", ""
    if input_type == "email" and values.get("email"):
        return values["email"], "profile:email"
    if input_type == "tel" and values.get("phone"):
        return values["phone"], "profile:phone"
    # "Do you have mobile development experience?" bukan kolom nomor HP
    if not text.endswith("?") and len(text.split()) <= MAX_LABEL_WORDS:
        for key, pat in _FIELD_MATCHERS:
            if values.get(key) and (pat.search(text) if text else pat.search(name)):
                return values[key], f"profile:{key}"
        for key, pat in _FIELD_MATCHERS:
            if text and key in _NAME_ATTR_KEYS and values.get(key) and pat.search(name):
                return values[key], f"profile:{key}"
    # pertanyaan lain hanya dijawab dari aturan yang ditulis pengguna
    if label:
        ans = jsa.match_rule(label, screen)
        if ans and not core.is_placeholder(ans) and str(ans).upper() != "N/A":
            return str(ans), "screening"
    return "", ""


_JS_COLLECT_FIELDS = r"""
(() => {
  const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
  // kolom jebakan untuk bot ditaruh di luar layar atau disembunyikan dari pembaca layar
  const shown = (e) => {
    const r = e.getBoundingClientRect(), st = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && r.right > 0 && st.visibility !== "hidden" && st.opacity !== "0"
      && !e.closest("[aria-hidden=true]");
  };
  const textOf = (ids) => (ids || "").split(/\s+/).filter(Boolean)
    .map((id) => document.getElementById(id)).filter(Boolean).map((x) => x.innerText).join(" ");
  const groupOf = (e) => {
    const g = e.closest("fieldset, [role=radiogroup], [role=group], [role=listitem], .field, .form-group");
    if (!g) return "";
    const h = g.querySelector("legend, [role=heading], .label") || g.querySelector("label");
    return clean(textOf(g.getAttribute("aria-labelledby")) || g.getAttribute("aria-label") || (h ? h.innerText : ""));
  };
  const labelOf = (e) => {
    if (e.labels && e.labels.length) return clean(e.labels[0].innerText);
    const wrap = e.closest("[role=listitem], .field, .form-group, label");
    const h = wrap ? wrap.querySelector("label, [role=heading], .label") : null;
    return clean(textOf(e.getAttribute("aria-labelledby")) || e.getAttribute("aria-label")
      || (h ? h.innerText : "") || e.getAttribute("placeholder") || "");
  };
  const required = (e) => !!(e.required || e.getAttribute("aria-required") === "true");
  const fields = [], files = [], manual = [];
  let idx = 0;
  document.querySelectorAll("input, textarea").forEach((el) => {
    const t = (el.type || "text").toLowerCase();
    if (t === "file") {
      el.dataset.aaFile = String(files.length);
      files.push({ has: el.files.length > 0, accept: el.accept || "",
        hint: clean([el.name, el.id, el.getAttribute("aria-label"), labelOf(el), groupOf(el)].join(" ")) });
      return;
    }
    if (["hidden", "submit", "button", "reset", "checkbox", "radio", "password", "search", "image"].includes(t)) return;
    if (el.disabled || el.readOnly || !shown(el) || (el.value || "").trim()) return;
    // combobox hanya menerima pilihan dari daftarnya; teks yang diketik hilang saat dikirim
    if (el.getAttribute("role") === "combobox" || el.hasAttribute("aria-autocomplete")) {
      if (required(el)) manual.push(labelOf(el) || el.name);
      return;
    }
    el.dataset.aaAts = String(++idx);
    fields.push({ key: el.dataset.aaAts, type: t, name: el.name || el.id || "", label: labelOf(el), required: required(el) });
  });
  document.querySelectorAll("select").forEach((el) => {
    if (required(el) && !el.disabled && shown(el) && !el.value) manual.push(labelOf(el) || el.name);
  });
  const seen = new Set();
  document.querySelectorAll("input[type=radio], input[type=checkbox]").forEach((el) => {
    const id = el.type + ":" + (el.name || el.id);
    if (!required(el) || el.disabled || seen.has(id)) return;
    seen.add(id);
    const peers = el.type === "radio" && el.name ? [...document.getElementsByName(el.name)] : [el];
    if (!peers.some((x) => x.checked)) manual.push((el.type === "radio" && groupOf(el)) || labelOf(el) || el.name);
  });
  document.querySelectorAll("[role=radiogroup][aria-required=true], [role=listbox][aria-required=true]").forEach((el) => {
    if (shown(el) && !el.querySelector("[aria-checked=true], [aria-selected=true]:not([data-value=''])"))
      manual.push(groupOf(el.parentElement || el) || groupOf(el));
  });
  return { fields: fields.slice(0, 80), files, manual: [...new Set(manual.filter(Boolean))].slice(0, 40) };
})()
"""

_CV_HINT = re.compile(r"\b(resume|résumé|cv|curriculum|riwayat hidup)\b", re.I)
_NOT_CV_HINT = re.compile(r"\b(cover|surat|letter|photo|foto|picture|avatar|ktp|ijazah|transcript|transkrip|portfolio|"
                          r"portofolio|certificate|sertifikat|image|other|lainnya|supporting|pendukung)\b", re.I)


def pick_cv_input(files: list[dict]) -> int | None:
    """Indeks kolom unggah untuk CV; None bila tidak pasti (CV tidak boleh masuk ke kolom foto/ijazah)."""
    named = [i for i, f in enumerate(files) if _CV_HINT.search(_tidy(f.get("hint") or ""))]
    if named:
        return named[0]
    neutral = [i for i, f in enumerate(files)
               if not _NOT_CV_HINT.search(_tidy(f.get("hint") or "")) and not re.fullmatch(r"(\s*(image/[\w*+-]+|\.(jpe?g|png|webp|heic))\s*,?)+", f.get("accept") or "", re.I)]
    return neutral[0] if len(neutral) == 1 else None


def _form_frames(page) -> list:
    """Halaman utama + iframe formulirnya (Greenhouse dll. sering ditanam di situs perusahaan).

    Iframe lain (iklan, widget chat) tidak diisi: itu sama dengan mengirim data pribadi ke pihak ketiga.
    """
    main_host = _host(page.url)
    return [page.main_frame] + [f for f in page.frames if f is not page.main_frame
                                and (detect_ats(f.url) != "generic" or (_host(f.url) and _host(f.url) == main_host))]


def autofill_page(page, profile: dict, screen: dict, cv_path: Path | None = None, letter: str = "") -> dict:
    """Isi kolom kosong & upload CV pada halaman ATS yang sudah terbuka. Tidak pernah submit."""
    values = build_field_values(profile, screen, letter)
    filled: list[str] = []
    unresolved: list[str] = []
    uploaded_cv = False
    found = 0

    for frame in _form_frames(page):
        try:
            info = frame.evaluate(_JS_COLLECT_FIELDS)
        except Exception:  # noqa: BLE001  # iframe keburu hilang
            continue
        fields, files = info["fields"], info["files"]
        found += len(fields) + len(files) + len(info["manual"])

        if files and not uploaded_cv:
            pick = pick_cv_input(files)
            if pick is not None and files[pick]["has"]:
                uploaded_cv = True
            elif pick is not None and cv_path and cv_path.is_file():
                try:
                    frame.locator(f"[data-aa-file='{pick}']").first.set_input_files(str(cv_path))
                    uploaded_cv = True
                    filled.append(f"CV ({cv_path.name})")
                    # sebagian ATS membaca CV lalu mengisi kolomnya sendiri: jangan berebut mengisi
                    page.wait_for_timeout(2000)
                    fields = frame.evaluate(_JS_COLLECT_FIELDS)["fields"]
                except Exception:  # noqa: BLE001
                    pass
            if not uploaded_cv:
                unresolved.append("CV (unggah manual)")

        for f in fields:
            label = f["label"] or f["name"]
            val, src = match_standard_value(f["label"], f["name"], f["type"], values, screen)
            if not val:
                if f["required"] or src == "blocked":
                    unresolved.append(f"{label} ({src or 'kosong'})")
                continue
            try:
                frame.locator(f"[data-aa-ats='{f['key']}']").first.fill(val, timeout=3000)
                filled.append(f"{label[:40]} [{src}]")
            except Exception:  # noqa: BLE001
                if f["required"]:
                    unresolved.append(f"{label} (gagal isi)")
        unresolved += [f"{label[:80]} (pilih sendiri)" for label in info["manual"]]

    return {
        "ats": next((a for a in (detect_ats(f.url) for f in _form_frames(page)) if a != "generic"), "generic"),
        "found": found,
        "filled": filled,
        "unresolved": unresolved,
        "uploaded_cv": uploaded_cv,
    }


def open_external_form(page):
    """Dari halaman iklan LinkedIn ke formulir perusahaan. Return tab formulirnya, atau None.

    Easy Apply tidak diklik: itu formulir LinkedIn sendiri, urusannya apply_linkedin.py.
    """
    for el in page.locator("button:visible, a:visible").filter(has_text=_APPLY_TEXT).all()[:6]:
        label = core.clean(f"{el.inner_text()} {el.get_attribute('aria-label') or ''}").lower()
        if any(k in label for k in apply_linkedin.EASY_APPLY_LABELS):
            continue
        before = len(page.context.pages)
        try:
            el.click(timeout=5000)
        except Exception:  # noqa: BLE001
            continue
        for _ in range(16):
            page.wait_for_timeout(500)
            tab = page.context.pages[-1] if len(page.context.pages) > before else page
            if tab.url.startswith("http") and not on_portal(tab.url):
                try:
                    tab.wait_for_load_state("domcontentloaded", timeout=20000)
                except Exception:  # noqa: BLE001
                    pass
                return tab
        return None
    return None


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

    if not url.lower().startswith(("http://", "https://")):
        print("URL lowongan tidak tersedia atau tidak valid")
        return 1
    if args.job and not args.url and portal == "jobstreet":
        url = f"https://id.jobstreet.com/job/{jid}/apply"       # dialihkan JobStreet ke situs perusahaan

    print(f"Membuka: {url}")
    with sync_playwright() as pw:
        browser = core.connect_chrome(pw, args.cdp)
        page = core.open_tab(browser)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception as exc:  # noqa: BLE001
            core.show_tab(page)
            print(f"Halaman tidak bisa dibuka: {str(exc).splitlines()[0][:150]}")
            return 1
        page.wait_for_timeout(4000)
        if on_portal(page.url) and args.job and portal == "linkedin":
            page = open_external_form(page) or page
            page.wait_for_timeout(3000)
        core.show_tab(page)
        if on_portal(page.url):
            print("Formulir perusahaan belum terbuka. Klik Apply/Lamar di tab itu (login dulu kalau diminta),\n"
                  "salin alamat formulirnya, lalu jalankan: ats_autofill.py --url <alamat>")
            return 1
        res = autofill_page(page, profile, screen, cv_path, letter)
        print(f"Platform: {res['ats']} | Terisi: {len(res['filled'])} kolom | CV diunggah: {res['uploaded_cv']}")
        for item in res["filled"][:15]:
            print("  +", item)
        if res["unresolved"]:
            print("Perlu diisi manual:")
            for u in res["unresolved"][:20]:
                print("  -", u)
        if not res["found"]:
            print("Belum ada formulir di halaman ini. Klik Apply di tab itu, lalu jalankan lagi dengan --url.")
        else:
            print("Tab Chrome dibiarkan terbuka. Periksa semua isian lalu klik Submit sendiri.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
