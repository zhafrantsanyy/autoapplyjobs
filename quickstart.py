#!/usr/bin/env python3
"""Wizard interaktif untuk mengisi placeholder di profile.yaml & screening.yaml.

Fitur:
- Menanyakan data penting (nama, kontak, peran target, skill, universitas, dll)
- Mengganti HANYA placeholder/teks contoh di file YAML (komentar lain dipertahankan)
- Backup file lama ke profile.yaml.bak-<waktu> / screening.yaml.bak-<waktu> (0600)
- Validasi hasil dengan preflight; gagal = tampilkan daftar yang belum beres
- Tidak mengedit CV, tidak mengirim lamaran, tidak memerlukan internet

Pakai:
    .venv\\Scripts\\python.exe quickstart.py
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time

import yaml

import core
import dash_settings as settings

PROFILE = core.HERE / "profile.yaml"
SCREENING = core.HERE / "screening.yaml"
# jawaban yang boleh dikosongkan di wizard; ditulis "N/A"
OPTIONAL_ANSWERS = ("headline", "summary", "relevant_experience", "linkedin_url", "github_url", "portfolio_url",
                    "university", "study_field", "current_company", "current_title")


# ------------------------------------------------------------------ YAML helper
def _yaml_scalar(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return json.dumps(str(v), ensure_ascii=False)


def _replace_scalar(text: str, key: str, value) -> str:
    """Ganti nilai scalar `key: ...` (seluruh baris) atau tambahkan di akhir."""
    pat = re.compile(rf"^(\s*){re.escape(key)}:[^\n]*$", re.M)
    new, n = pat.subn(lambda m: f"{m.group(1)}{key}: {_yaml_scalar(value)}", text, count=1)
    if n == 0:
        if new and not new.endswith("\n"):
            new += "\n"
        new += f"{key}: {_yaml_scalar(value)}\n"
    return new


def _replace_list(text: str, key: str, items: list[str]) -> str:
    """Ganti blok list `key:` (termasuk flow list & komentar di dalamnya) atau tambahkan."""
    if not items:
        return text
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    replaced = False
    while i < len(lines):
        line = lines[i]
        m = re.match(rf"^(\s*){re.escape(key)}:\s*(\[.*\])?\s*(#.*)?$", line)
        if m and not replaced:
            indent = m.group(1)
            item_indent = indent + "  "
            j = i + 1
            # konsumsi semua baris yang lebih menjorok (item list, komentar, baris kosong)
            while j < len(lines):
                nxt = lines[j]
                if not nxt.strip():
                    # kosong: hanya konsumsi jika baris setelahnya masih menjorok
                    k = j + 1
                    while k < len(lines) and not lines[k].strip():
                        k += 1
                    if k < len(lines) and len(lines[k]) - len(lines[k].lstrip()) > len(indent):
                        j = k
                        continue
                    break
                nxt_indent = len(nxt) - len(nxt.lstrip())
                if nxt_indent > len(indent):
                    j += 1
                    continue
                break
            out.append(f"{indent}{key}:")
            for it in items:
                out.append(f"{item_indent}- {_yaml_scalar(it)}")
            i = j
            replaced = True
            continue
        out.append(line)
        i += 1
    if not replaced:
        out.append(f"{key}:")
        for it in items:
            out.append(f"  - {_yaml_scalar(it)}")
    return "\n".join(out) + "\n"


def _parse_int(value, default=None):
    """Parse integer dari input user; dukung format Indonesia 7.000.000."""
    if value in (None, ""):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    try:
        return int(float(text))
    except ValueError:
        pass
    digits = core.salary_digits(text)
    if digits:
        return int(digits)
    return default


def _as_lines(value) -> list[str]:
    if isinstance(value, str):
        return [x.strip() for x in value.split(",") if x.strip()]
    if isinstance(value, (list, tuple)):
        return [str(x).strip() for x in value if str(x).strip()]
    return []


# ------------------------------------------------------------------ pure transform
def fill_profile_text(text: str, answers: dict) -> str:
    """Terapkan jawaban wizard ke isi profile.yaml (pure, mudah dites)."""
    out = text
    for key in ("nama", "email", "telepon", "level", "cover_letter_language"):
        val = answers.get(key)
        if val not in (None, ""):
            out = _replace_scalar(out, key, str(val).strip())
    years = _parse_int(answers.get("tahun_pengalaman"))
    if years is not None:
        out = _replace_scalar(out, "tahun_pengalaman", max(0, years))
    for key in ("target_roles", "skills", "lokasi_diterima"):
        items = _as_lines(answers.get(key))
        if items:
            out = _replace_list(out, key, items)
    min_salary = _parse_int(answers.get("salary_min_idr"))
    if min_salary is not None:
        out = _replace_scalar(out, "gaji_minimum", max(0, min_salary))
    return out


def fill_screen_text(text: str, answers: dict) -> str:
    """Isi screening.yaml dari jawaban wizard (pure, mudah dites)."""
    form = {k: answers.get(k) for k in settings.RULE_FIELDS}
    form["study_field"] = answers.get("major")
    form["relevant_experience"] = answers.get("relevant_experience") or answers.get("summary")
    for key in OPTIONAL_ANSWERS:
        form[key] = form[key] or "N/A"
    form["qualification_text"] = answers.get("qualification")
    form["expected_salary"] = core.salary_digits(str(answers.get("salary_text") or ""))
    if answers.get("current_salary"):
        form["current_salary"] = core.salary_digits(str(answers["current_salary"]))
    out = settings.fill_screening(text, form)[0]
    years = _parse_int(answers.get("tahun_pengalaman"))
    if years is not None:
        out = settings.set_scalar(out, "years_experience_text", settings.years_text(max(0, years)))
    return out


def apply_answers(profile_text: str, screen_text: str, answers: dict) -> tuple[str, str]:
    return fill_profile_text(profile_text, answers), fill_screen_text(screen_text, answers)


# ------------------------------------------------------------------ interactive
def _ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    val = input(f"{prompt}{suffix}: ").strip()
    return val or default


def _prompt_answers() -> dict:
    cur_profile = core.load_profile()
    a: dict = {}

    def need(prompt: str, default: str = "") -> str:
        val = _ask(prompt, default)
        while not val.strip():
            print("  wajib diisi.")
            val = _ask(prompt, default)
        return val.strip()

    print("\n=== Data diri ===")
    a["nama"] = need("Nama lengkap", str(cur_profile.get("nama") or "") if not core.is_placeholder(str(cur_profile.get("nama") or "")) else "")
    a["email"] = need("Email", str(cur_profile.get("email") or "") if not core.is_placeholder(str(cur_profile.get("email") or "")) else "")
    a["telepon"] = need("Nomor telepon (mis. +62812xxxx)", str(cur_profile.get("telepon") or "") if not core.is_placeholder(str(cur_profile.get("telepon") or "")) else "")

    print("\n=== Target karier ===")
    roles_def = ", ".join(_as_lines(cur_profile.get("target_roles")))
    a["target_roles"] = _as_lines(_ask("Posisi target (pisahkan dengan koma)", roles_def))
    skills_def = ", ".join(_as_lines(cur_profile.get("skills")))
    a["skills"] = _as_lines(_ask("Skill utama (pisahkan dengan koma)", skills_def))
    locs_def = ", ".join(_as_lines(cur_profile.get("lokasi_diterima")))
    a["lokasi_diterima"] = _as_lines(_ask("Kota/lokasi diterima (pisahkan dengan koma, kosong = semua)", locs_def))
    years = need("Tahun pengalaman kerja (0 kalau belum pernah)", str(cur_profile.get("tahun_pengalaman") or ""))
    a["tahun_pengalaman"] = years
    a["level"] = need("Level (junior/mid/senior)", str(cur_profile.get("level") or "junior")).lower()
    lang = _ask("Bahasa surat lamaran (id/en)", "id").lower()
    if lang in ("id", "en"):
        a["cover_letter_language"] = lang
    salary_min = _ask("Gaji minimum yang diterima (Rupiah/bulan, 0 = tanpa filter)", str(cur_profile.get("gaji_minimum") or 0))
    a["salary_min_idr"] = salary_min

    print("\n=== Profil & jawaban screening ===")
    default_headline = a["target_roles"][0].title() if a.get("target_roles") else ""
    a["headline"] = _ask("Headline LinkedIn / ringkasan jabatan", default_headline)
    a["summary"] = _ask("Ringkasan profil 2-3 kalimat", "")
    a["relevant_experience"] = _ask("Satu kalimat pengalaman paling relevan", a.get("summary", ""))
    a["university"] = _ask("Nama universitas", "")
    a["major"] = _ask("Jurusan kuliah", "")
    a["current_company"] = _ask("Perusahaan saat ini (N/A kalau tidak ada)", "N/A")
    a["current_title"] = _ask("Jabatan saat ini (N/A kalau tidak ada)", "N/A")
    a["current_location"] = need("Kota domisili, mis. Bandung, Indonesia")
    a["qualification"] = need("Pendidikan terakhir, mis. Bachelor Degree (S1) atau High School (SMA/SMK)")
    a["salary_text"] = need("Ekspektasi gaji per bulan, mis. Rp 6.000.000")
    a["current_salary"] = _ask("Gaji saat ini/terakhir (kosongkan = bot berhenti kalau ditanya)", "")
    a["notice_period"] = need("Kapan bisa mulai kerja (Immediately / 2 weeks / 1 month)")
    a["english_level"] = need("Kemampuan bahasa Inggris (Basic/Intermediate/Advanced/Fluent/Native)")
    a["indonesian_level"] = need("Kemampuan bahasa Indonesia (Basic/Intermediate/Advanced/Fluent/Native)")
    a["nationality"] = need("Kewarganegaraan, mis. Indonesian citizen")
    a["work_permit"] = need("Boleh bekerja di Indonesia (Yes/No)")
    a["willing_relocate"] = need("Bersedia pindah kota (Yes/No)")
    a["willing_onsite"] = need("Bersedia kerja di kantor (Yes/No)")
    a["willing_overtime"] = need("Bersedia lembur atau shift (Yes/No)")
    a["willing_travel"] = need("Bersedia dinas luar kota (Yes/No)")
    a["linkedin_url"] = _ask("URL LinkedIn (kosongkan = N/A)", "")
    a["github_url"] = _ask("URL GitHub (kosongkan = N/A)", "")
    a["portfolio_url"] = _ask("URL portfolio/website (kosongkan = N/A)", "")
    return a


def main() -> int:
    ap = argparse.ArgumentParser(description="Wizard isi profile.yaml & screening.yaml")
    ap.add_argument("--show-only", action="store_true", help="tampilkan pertanyaan tanpa menulis file (uji coba)")
    args = ap.parse_args()

    core.ensure_user_files()
    if not PROFILE.exists() or not SCREENING.exists():
        print("profile.yaml / screening.yaml tidak ditemukan. Jalankan dari folder autoapply.")
        return 1
    profile_text = PROFILE.read_text(encoding="utf-8")
    screen_text = SCREENING.read_text(encoding="utf-8")

    print("Wizard konfigurasi AutoApply — jawab pertanyaan berikut.")
    print("Tekan Enter untuk memakai nilai default. Ctrl+C kapan saja untuk batal.")
    try:
        answers = _prompt_answers()
    except (EOFError, KeyboardInterrupt):
        print("\nDibatalkan — tidak ada file yang diubah.")
        return 1

    new_profile, new_screen = apply_answers(profile_text, screen_text, answers)
    if args.show_only:
        print("\n--- preview profile.yaml ---")
        print(new_profile[:1500])
        return 0

    # pastikan hasil edit masih YAML valid SEBELUM menimpa file
    try:
        parsed_profile = yaml.safe_load(new_profile) or {}
        parsed_screen = yaml.safe_load(new_screen) or {}
        if not isinstance(parsed_profile, dict) or not isinstance(parsed_screen, dict):
            raise ValueError("hasil bukan mapping YAML")
    except Exception as exc:  # noqa: BLE001
        print(f"\nDibatalkan: hasil edit bukan YAML valid ({exc}). File lama tidak diubah.")
        return 2

    ts = time.strftime("%Y%m%d-%H%M%S")
    for p in (PROFILE, SCREENING):
        bak = p.with_name(f"{p.name}.bak-{ts}")
        shutil.copy2(p, bak)
        core.harden_file(bak)
    core.write_private(PROFILE, new_profile)
    core.write_private(SCREENING, new_screen)

    problems = core.validate_setup(parsed_profile, parsed_screen, core.load_config())
    if problems:
        print("\nFile tersimpan, tapi masih ada masalah konfigurasi:")
        for p in problems:
            print("  -", p)
        return 2
    print("\nSelesai! profile.yaml & screening.yaml sudah terisi dan valid.")
    print("Langkah berikutnya:")
    print("  1. .venv\\Scripts\\python.exe cv_index.py --scan")
    print("  2. .venv\\Scripts\\python.exe preflight.py --check-db")
    print("  3. start-chrome.bat lalu login JobStreet + LinkedIn")
    print("  4. jalan.bat")
    return 0


if __name__ == "__main__":
    sys.exit(main())
