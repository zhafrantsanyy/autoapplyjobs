#!/usr/bin/env python3
"""Baca & tulis profile.yaml / screening.yaml / config.yaml untuk dashboard.

Penyuntingan dilakukan di posisi nilai yang tepat (lewat posisi node YAML) supaya
komentar di file tetap ada. Setiap hasil dicek ulang: kalau isi file setelah
disunting tidak persis seperti yang diharapkan, file tidak ditulis.
"""
from __future__ import annotations

import copy
import io
import json
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile
import zlib
from pathlib import Path

import yaml

import ai
import core
import cv_index
import dash_schedule
import email_sync
import jobstreet_apply as jsa
import notify

KEEP_BACKUPS = 10
PORTALS = ("linkedin", "glints", "dealls", "kalibrr", "karirhub", "himalayas")
WORK_MODES = ("remote", "hybrid", "onsite")
EMPLOYMENT_TYPES = ("full-time", "contract", "part-time", "internship", "freelance")
MIN_LINKEDIN_DELAY = 10
MAX_LINKEDIN_QUEUE = 15        # sama dengan jumlah yang dicek Easy Apply-nya per proses

_LOCK = threading.Lock()


class SettingsError(ValueError):
    """Masukan tidak valid; pesannya aman ditampilkan ke pengguna."""


# ------------------------------------------------------------------ edit teks YAML
def _root(text: str) -> yaml.MappingNode | None:
    node = yaml.compose(text, Loader=yaml.SafeLoader)
    return node if isinstance(node, yaml.MappingNode) else None


def _child(node: yaml.MappingNode | None, key: str) -> yaml.Node | None:
    found = None
    for k, v in (node.value if node is not None else []):
        if k.value == key:
            found = v          # sama seperti yaml.safe_load: kunci terakhir menang
    return found


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _splice(text: str, node: yaml.Node, new: str) -> str:
    start, end = node.start_mark.index, node.end_mark.index
    pad = " " if start == end else ""
    return text[:start] + pad + new + text[end:]


def _append(text: str, block: str) -> str:
    if text and not text.endswith("\n"):
        text += "\n"
    return text + block


def _line_start(text: str, index: int) -> int:
    return text.rfind("\n", 0, index) + 1


def _line_end(text: str, index: int) -> int:
    pos = text.find("\n", index)
    return len(text) if pos < 0 else pos


def set_scalar(text: str, key: str, value) -> str:
    node = _child(_root(text), key)
    if node is None:
        return _append(text, f"{key}: {_dump(value)}\n")
    return _splice(text, node, _dump(value))


def set_list(text: str, key: str, items: list[str]) -> str:
    node = _child(_root(text), key)
    if node is None:
        return _append(text, f"{key}: {_dump(items)}\n")
    is_block = isinstance(node, yaml.SequenceNode) and not node.flow_style and node.value
    if not is_block:
        return _splice(text, node, _dump(items))
    start = _line_start(text, node.value[0].start_mark.index)
    end = _line_end(text, node.value[-1].end_mark.index)
    if not items:
        # `key:` tanpa isi = null, jadi tulis [] eksplisit di baris kuncinya
        colon = text.rfind(":", 0, start)
        return text[:colon + 1] + " []" + text[colon + 1:start].rstrip("\n") + text[end:]
    indent = " " * node.start_mark.column
    old = text[start:end].split("\n")
    comments = [ln for ln in old if ln.lstrip().startswith("#")]
    return text[:start] + "\n".join([f"{indent}- {_dump(i)}" for i in items] + comments) + text[end:]


def set_rule_value(text: str, index: int, value: str) -> str:
    rules = _child(_root(text), "rules")
    if not isinstance(rules, yaml.SequenceNode) or not 0 <= index < len(rules.value):
        raise SettingsError("Aturan tidak ditemukan. Muat ulang halaman.")
    node = _child(rules.value[index], "value")
    if node is None:
        raise SettingsError("Aturan ini tidak punya 'value'. Perbaiki di screening.yaml.")
    return _splice(text, node, _dump(value))


def insert_rule(text: str, match: str, value: str) -> str:
    """Sisipkan aturan di urutan pertama (aturan pertama yang cocok menang)."""
    rules = _child(_root(text), "rules")
    if rules is None:
        return _append(text, f"rules:\n  - match: {_dump(match)}\n    value: {_dump(value)}\n")
    if not isinstance(rules, yaml.SequenceNode) or rules.flow_style or not rules.value:
        if isinstance(rules, yaml.SequenceNode) and not rules.value:
            return _splice(text, rules, _dump([{"match": match, "value": value}]))
        raise SettingsError("Format 'rules' di screening.yaml tidak bisa disunting dari dashboard.")
    pos = _line_start(text, rules.value[0].start_mark.index)
    pad = " " * rules.start_mark.column
    return text[:pos] + f"{pad}- match: {_dump(match)}\n{pad}  value: {_dump(value)}\n" + text[pos:]


# ------------------------------------------------------------------ simpan
def _backup(path: Path) -> None:
    bak = path.with_name(f"{path.name}.bak-dash-{time.strftime('%Y%m%d-%H%M%S')}")
    if not bak.exists():
        shutil.copy2(path, bak)
        core.harden_file(bak)
    old = sorted(path.parent.glob(f"{path.name}.bak-dash-*"))[:-KEEP_BACKUPS]
    for p in old:
        try:
            p.unlink()
        except OSError:
            pass


def _parse(text: str, name: str) -> dict:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise SettingsError(f"{name} tidak bisa dibaca (format YAML rusak): {str(exc)[:200]}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise SettingsError(f"{name} harus berisi pasangan kunci: nilai")
    return data


def _commit(name: str, text: str, new: str, expected: dict) -> bool:
    if new == text:
        return False
    try:
        ok = yaml.safe_load(new) == expected
    except yaml.YAMLError:
        ok = False
    if not ok:
        raise SettingsError(f"{name} tidak diubah: strukturnya tidak bisa disunting otomatis. "
                            "Edit file itu langsung.")
    path = core.HERE / name
    _backup(path)
    core.write_private(path, new)
    return True


def _read(name: str) -> tuple[str, dict]:
    core.ensure_user_files()
    path = core.HERE / name
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if not path.exists():
        raise SettingsError(f"{name} tidak ditemukan di folder AutoApply.")
    return text, _parse(text, name)


def _apply_keys(name: str, changes: dict) -> bool:
    with _LOCK:
        text, data = _read(name)
        new, expected = text, copy.deepcopy(data)
        for key, value in changes.items():
            if key in expected and expected[key] == value:
                continue
            new = set_list(new, key, value) if isinstance(value, list) else set_scalar(new, key, value)
            expected[key] = value
        return _commit(name, text, new, expected)


# ------------------------------------------------------------------ validasi masukan
def _text(value, label: str, limit: int = 1000) -> str:
    out = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
    if len(out) > limit:
        raise SettingsError(f"{label} terlalu panjang (maksimal {limit} karakter)")
    return out


def _number(value, label: str, low: int = 0, high: int = 10**12) -> int:
    raw = str(value if value is not None else "").strip()
    if not re.fullmatch(r"\d+", raw):
        raise SettingsError(f"{label} harus angka bulat tanpa titik atau koma")
    num = int(raw)
    if not low <= num <= high:
        raise SettingsError(f"{label} harus antara {low} dan {high}")
    return num


def _items(value, label: str) -> list[str]:
    if not isinstance(value, list):
        raise SettingsError(f"{label} harus berupa daftar")
    out: list[str] = []
    for item in value:
        s = _text(item, label, 200)
        if s and s.lower() not in {o.lower() for o in out}:
            out.append(s)
    return out


def _choice(value, label: str, options: tuple[str, ...]) -> str:
    if value not in options:
        raise SettingsError(f"{label} harus salah satu dari: {', '.join(options)}")
    return value


def _salary_key(profile: dict) -> str:
    """Kunci gaji minimum yang benar-benar dipakai score.py."""
    return "salary_min_idr" if profile.get("salary_min_idr") not in (None, "") else "gaji_minimum"


# ------------------------------------------------------------------ profile.yaml
def read_profile() -> dict:
    p = _read("profile.yaml")[1]

    def text(key: str) -> str:
        val = str(p.get(key) if p.get(key) is not None else "")
        return "" if core.is_placeholder(val) else val

    out = {k: text(k) for k in ("nama", "email", "telepon", "level", "cover_letter_language")}
    out["tahun_pengalaman"] = p.get("tahun_pengalaman")
    out["gaji_minimum"] = p.get(_salary_key(p)) or 0
    for key in ("target_roles", "skills", "lokasi_diterima", "dealbreaker",
                "exclude_companies", "work_modes", "employment_types"):
        val = p.get(key)
        out[key] = [str(v) for v in val] if isinstance(val, list) else []
    return out


def save_profile(form: dict) -> bool:
    current = _read("profile.yaml")[1]
    ch: dict = {}
    for key, label in (("nama", "Nama"), ("email", "Email"), ("telepon", "Telepon")):
        if key in form:
            val = _text(form[key], label, 200)
            if not val:
                raise SettingsError(f"{label} wajib diisi")
            ch[key] = val
    if "email" in ch and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", ch["email"]):
        raise SettingsError("Email tidak valid")
    if "tahun_pengalaman" in form:
        ch["tahun_pengalaman"] = _number(form["tahun_pengalaman"], "Tahun pengalaman", 0, 60)
    if "level" in form:
        ch["level"] = _choice(form["level"], "Level", ("junior", "mid", "senior"))
    if "cover_letter_language" in form:
        ch["cover_letter_language"] = _choice(form["cover_letter_language"], "Bahasa surat", ("id", "en"))
    if "gaji_minimum" in form:
        ch[_salary_key(current)] = _number(form["gaji_minimum"], "Gaji minimum")
    for key, label in (("target_roles", "Posisi target"), ("skills", "Skill"),
                       ("lokasi_diterima", "Lokasi"), ("dealbreaker", "Kata yang dilewati"),
                       ("exclude_companies", "Perusahaan yang diblokir")):
        if key in form:
            ch[key] = _items(form[key], label)
            if not ch[key] and key in ("target_roles", "skills"):
                raise SettingsError(f"{label} minimal satu")
    if "work_modes" in form:
        modes = [m.lower() for m in _items(form["work_modes"], "Mode kerja")]
        for m in modes:
            _choice(m, "Mode kerja", WORK_MODES)
        ch["work_modes"] = modes
    if "employment_types" in form:
        etypes = [t.lower() for t in _items(form["employment_types"], "Tipe kerja")]
        for t in etypes:
            _choice(t, "Tipe kerja", EMPLOYMENT_TYPES)
        ch["employment_types"] = etypes
    changed = _apply_keys("profile.yaml", ch)
    if "tahun_pengalaman" in ch:
        # satu isian untuk dua file; teks yang disunting sendiri tidak ditimpa
        old = str(_read("screening.yaml")[1].get("years_experience_text") or "")
        if not _real(old) or current.get("tahun_pengalaman") != ch["tahun_pengalaman"]:
            changed |= _apply_keys("screening.yaml",
                                   {"years_experience_text": years_text(ch["tahun_pengalaman"])})
    return changed


# ------------------------------------------------------------------ config.yaml
def read_config() -> dict:
    c = _read("config.yaml")[1]
    delay = c.get("linkedin_request_delay")
    return {
        "keywords": [str(k) for k in c.get("keywords") or []],
        "exclude_title": [str(k) for k in c.get("exclude_title") or []],
        "portals": [str(k) for k in c.get("portals") or []],
        "location": str(c.get("location") or ""),
        "daily_apply_limit": core.daily_cap(c),
        "linkedin_request_delay": 20 if delay is None else delay,
        "search_max_age_days": core.max_age_days(c),
        "min_apply_score": round(core.min_score(c)),
        "linkedin_queue_limit": core.linkedin_queue_limit(c),
        "linkedin_easy_apply_only": c.get("linkedin_easy_apply_only", True) is not False,
        "dedup_cross_portal": c.get("dedup_cross_portal", True) is not False,
        "company_cooldown_days": core.int_setting(c, "company_cooldown_days"),
        "max_per_company": core.int_setting(c, "max_per_company"),
        "portal_options": list(PORTALS),
    }


def save_config(form: dict) -> bool:
    current = _read("config.yaml")[1]
    ch: dict = {}
    if "keywords" in form:
        ch["keywords"] = _items(form["keywords"], "Kata kunci")
    if "exclude_title" in form:
        ch["exclude_title"] = _items(form["exclude_title"], "Judul yang dibuang")
    if "portals" in form:
        picked = _items(form["portals"], "Portal")
        for p in picked:
            _choice(p, "Portal", PORTALS + ("jobstreet",))
        ch["portals"] = picked
    if "location" in form:
        ch["location"] = _text(form["location"], "Lokasi", 100)
    if "daily_apply_limit" in form:
        ch["daily_apply_limit"] = _number(form["daily_apply_limit"], "Batas harian", 0, 100)
    if "search_max_age_days" in form:
        ch["search_max_age_days"] = _number(form["search_max_age_days"], "Umur lowongan", 0, 31)
    if "min_apply_score" in form:
        ch["min_apply_score"] = _number(form["min_apply_score"], "Skor minimum", 0, 100)
    if "linkedin_queue_limit" in form:
        ch["linkedin_queue_limit"] = _number(form["linkedin_queue_limit"], "Jumlah LinkedIn per proses",
                                             0, MAX_LINKEDIN_QUEUE)
    if "linkedin_easy_apply_only" in form:
        ch["linkedin_easy_apply_only"] = form["linkedin_easy_apply_only"] is True
    if "dedup_cross_portal" in form:
        ch["dedup_cross_portal"] = form["dedup_cross_portal"] is True
    if "company_cooldown_days" in form:
        ch["company_cooldown_days"] = _number(form["company_cooldown_days"], "Cooldown perusahaan (hari)", 0, 365)
    if "max_per_company" in form:
        ch["max_per_company"] = _number(form["max_per_company"], "Maks lamaran per perusahaan", 0, 50)
    delay = form.get("linkedin_request_delay")
    if delay is not None and str(delay) != str(current.get("linkedin_request_delay")):
        ch["linkedin_request_delay"] = _number(delay, "Jeda LinkedIn", MIN_LINKEDIN_DELAY, 600)
    return _apply_keys("config.yaml", ch)


# ------------------------------------------------------------------ jadwal
def save_schedule(form: dict) -> bool:
    at = dash_schedule.parse_time(form.get("schedule_time"))
    if not at:
        raise SettingsError("Jam harus diisi, contoh 09:00")
    picked = _items(form.get("schedule_days"), "Hari")
    for day in picked:
        _choice(day, "Hari", dash_schedule.DAYS)
    enabled = form.get("schedule_enabled") is True
    if enabled and not picked:
        raise SettingsError("Pilih minimal satu hari")
    return _apply_keys("config.yaml", {
        "schedule_enabled": enabled, "schedule_time": at,
        "schedule_days": [d for d in dash_schedule.DAYS if d in picked],
        "schedule_action": _choice(form.get("schedule_action"), "Yang dijalankan", dash_schedule.ACTIONS)})


# ------------------------------------------------------------------ AI (config.yaml + file key)
def read_ai(conn) -> dict:
    opt = ai.options(_read("config.yaml")[1])
    keys = {slot: ("" if ai.is_local_provider(opt[field]) else ai.saved_key(slot, opt[field]))
            for slot, field in AI_SLOTS.items()}
    return {**opt, "keys": {slot: key[-4:] for slot, key in keys.items()}, "usage": ai.usage_summary(conn),
            "models": [{"id": k, "label": v[0], "cost": ai.estimate(k),
                        "local": ai.is_local_provider(k)} for k, v in ai.MODELS.items()]}


def _url(value, label: str) -> str:
    url = _text(value, label, 300)
    if url and not re.match(r"https?://[^\s/]", url, re.I):
        raise SettingsError(f"{label} harus diawali http:// atau https://")
    return url


AI_SLOTS = {"utama": "model", "cadangan": "fallback"}


def save_ai(form: dict) -> bool:
    model = _choice(str(form.get("ai_model") or ai.DEFAULT_MODEL), "Model AI", tuple(ai.MODELS))
    spare = _choice(str(form.get("ai_fallback") or ""), "Model cadangan", ("", *ai.MODELS))
    ch: dict = {"ai_model": model, "ai_fallback": spare,
                "ai_daily_limit": _number(form.get("ai_daily_limit"), "Batas lowongan per hari", 0, 100),
                "ai_review": form.get("ai_review") is True, "ai_letters": form.get("ai_letters") is True}
    if "ai_ollama_url" in form:
        ch["ai_ollama_url"] = _url(form.get("ai_ollama_url"), "URL Ollama") or ai.DEFAULT_OLLAMA_URL
    if "ai_ollama_model" in form:
        ch["ai_ollama_model"] = _text(form.get("ai_ollama_model"), "Model Ollama", 120) or ai.DEFAULT_OLLAMA_MODEL
    if "ai_custom_url" in form:
        ch["ai_custom_url"] = _url(form.get("ai_custom_url"), "URL Custom AI")
    if "ai_custom_model" in form:
        ch["ai_custom_model"] = _text(form.get("ai_custom_model"), "Model Custom AI", 120)

    merged_opt = ai.options({**_read("config.yaml")[1], **ch})
    new = {"utama": (model, str(form.get("key_utama") or "").strip()),
           "cadangan": (spare, str(form.get("key_cadangan") or "").strip())}
    if (ch["ai_review"] or ch["ai_letters"]) and not ai.is_local_provider(model) \
            and not (new["utama"][1] or ai.saved_key("utama", model)):
        raise SettingsError("Isi API key model utama dulu sebelum mengaktifkan fitur AI")
    if spare and ai.same_provider(model, spare):
        raise SettingsError("Model cadangan harus dari penyedia yang berbeda dengan model utama")
    if spare and not ai.is_local_provider(spare) and not (new["cadangan"][1] or ai.saved_key("cadangan", spare)):
        raise SettingsError("Isi API key model cadangan, atau pilih Tidak ada")
    changed = False
    for slot, (chosen, key) in new.items():
        if key and chosen and not ai.is_local_provider(chosen):
            try:
                ai.save_key(slot, chosen, key, opt=merged_opt)
            except ai.AiError as exc:
                raise SettingsError(str(exc)) from exc
            changed = True
    return _apply_keys("config.yaml", ch) or changed


def forget_ai_keys() -> None:
    ai.clear_keys()
    _apply_keys("config.yaml", {"ai_review": False, "ai_letters": False})


# ------------------------------------------------------------------ Notifikasi, Email Sync, Housekeeping
def read_tools() -> dict:
    c = _read("config.yaml")[1]
    sec = notify.load_secrets()
    tok, cid = notify.telegram_credentials()
    hook = notify.discord_webhook()
    return {
        "notify_telegram_enabled": c.get("notify_telegram_enabled") is True,
        "notify_discord_enabled": c.get("notify_discord_enabled") is True,
        "notify_email_enabled": c.get("notify_email_enabled") is True,
        "notify_alerts": c.get("notify_alerts", True) is not False,
        "telegram_bot_enabled": c.get("telegram_bot_enabled") is True,
        "telegram_chat_id": cid,
        "has_telegram_token": bool(tok),
        "telegram_token_tail": tok[-4:] if tok else "",
        "has_discord_webhook": bool(hook),
        "smtp_host": str(sec.get("smtp_host") or ""),
        "smtp_port": core.int_setting(sec, "smtp_port", 587),
        "smtp_user": str(sec.get("smtp_user") or ""),
        "smtp_to": str(sec.get("smtp_to") or ""),
        "has_smtp_password": bool(sec.get("smtp_password")),
        "housekeeping_archive_days": core.int_setting(c, "housekeeping_archive_days"),
        "housekeeping_prune_days": core.int_setting(c, "housekeeping_prune_days"),
        "email_sync_enabled": c.get("email_sync_enabled") is True,
        "email_sync_mode": str(c.get("email_sync_mode") or "imap"),
        "email_imap_host": str(c.get("email_imap_host") or ""),
        "email_imap_port": core.int_setting(c, "email_imap_port", 993),
        "email_imap_user": str(c.get("email_imap_user") or ""),
        "has_imap_password": bool(email_sync.load_imap_password()),
    }


def save_tools(form: dict) -> bool:
    ch: dict = {}
    for k in ("notify_telegram_enabled", "notify_discord_enabled", "notify_email_enabled",
              "notify_alerts", "telegram_bot_enabled", "email_sync_enabled"):
        if k in form:
            ch[k] = form[k] is True
    if "housekeeping_archive_days" in form:
        ch["housekeeping_archive_days"] = _number(form["housekeeping_archive_days"], "Arsip lowongan (hari)", 0, 365)
    if "housekeeping_prune_days" in form:
        ch["housekeeping_prune_days"] = _number(form["housekeeping_prune_days"], "Hapus screenshot (hari)", 0, 365)
    if "email_sync_mode" in form:
        ch["email_sync_mode"] = _choice(str(form["email_sync_mode"]), "Mode sync email", ("imap", "gmail"))
    if "email_imap_host" in form:
        ch["email_imap_host"] = _text(form["email_imap_host"], "Host IMAP", 200)
    if "email_imap_port" in form:
        ch["email_imap_port"] = _number(form["email_imap_port"], "Port IMAP", 1, 65535)
    if "email_imap_user" in form:
        ch["email_imap_user"] = _text(form["email_imap_user"], "Email IMAP", 200)

    sec_updates: dict = {}
    if str(form.get("telegram_bot_token") or "").strip():
        sec_updates["telegram_bot_token"] = _text(form["telegram_bot_token"], "Token Telegram", 300)
    if "telegram_chat_id" in form:
        sec_updates["telegram_chat_id"] = _text(form["telegram_chat_id"], "Chat ID Telegram", 100)
    if str(form.get("discord_webhook_url") or "").strip():
        hook = _text(form["discord_webhook_url"], "Discord Webhook", 500)
        if not hook.lower().startswith(("https://discord.com/api/webhooks/", "https://discordapp.com/api/webhooks/")):
            raise SettingsError("URL Discord Webhook harus diawali https://discord.com/api/webhooks/")
        sec_updates["discord_webhook_url"] = hook
    for k, lbl in (("smtp_host", "SMTP Host"), ("smtp_user", "SMTP User"), ("smtp_to", "Email Tujuan")):
        if k in form:
            sec_updates[k] = _text(form[k], lbl, 200)
    if "smtp_port" in form and str(form["smtp_port"]).strip():
        sec_updates["smtp_port"] = str(_number(form["smtp_port"], "SMTP Port", 1, 65535))
    if str(form.get("smtp_password") or "").strip():
        sec_updates["smtp_password"] = str(form["smtp_password"]).strip()

    changed = False
    if sec_updates:
        notify.save_secrets(sec_updates)
        changed = True
    if str(form.get("email_imap_password") or "").strip():
        email_sync.save_imap_password(str(form["email_imap_password"]).strip())
        changed = True
    return _apply_keys("config.yaml", ch) or changed


# ------------------------------------------------------------------ Tester aturan & Backup/Restore
def test_screening_rule(question: str) -> dict:
    """Uji satu teks pertanyaan terhadap screening.yaml tanpa menjalankan browser."""
    q = str(question or "").strip()
    if not q:
        raise SettingsError("Tulis teks pertanyaan dulu")
    screen = core.load_screen()
    if jsa.is_blocked(q, screen):
        return {"question": q, "status": "blocked", "rule_index": None, "pattern": "", "raw_value": "", "answer": "",
                "note": "Masuk blocked_topics: bot selalu berhenti dan menyerahkan ke kamu."}
    rules = _rules(screen)
    for i, r in enumerate(rules):
        pat = str(r.get("match") or "")
        if not pat:
            continue
        try:
            hit = bool(re.search(pat, q, re.I))
        except re.error:
            hit = False
        if hit:
            resolved = jsa.match_rule(q, screen)
            return {
                "question": q, "status": "matched" if resolved else "unresolved",
                "rule_index": i, "pattern": pat, "raw_value": str(r.get("value", "")),
                "answer": str(resolved or ""),
                "note": (f"Cocok aturan #{i + 1}." if resolved
                         else f"Cocok aturan #{i + 1} ({r.get('value')}), tetapi nilai tidak tersedia di profil/CV sehingga bot berhenti."),
            }
    return {"question": q, "status": "unresolved", "rule_index": None, "pattern": "", "raw_value": "", "answer": "",
            "note": "Tidak cocok aturan mana pun. Bot akan berhenti dan mencatat ke menu Pertanyaan."}


MAX_RESTORE = 300_000_000       # byte setelah diekstrak


def _db_snapshot(path: Path) -> None:
    """Salinan jobs.db yang utuh. Menyalin filenya saja tidak cukup: perubahan terbaru ada di jobs.db-wal."""
    src = core.connect()
    try:
        dst = sqlite3.connect(str(path))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def create_backup_zip() -> bytes:
    """Buat arsip ZIP berisi YAML pengaturan, folder CV, dan database jobs.db (tanpa secrets)."""
    buf = io.BytesIO()
    with _LOCK, tempfile.TemporaryDirectory() as tmp, \
            zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, strict_timestamps=False) as zf:
        for name in core.USER_FILES:
            p = core.HERE / name
            if p.is_file():
                zf.write(p, name)
        for p in cv_index.cv_files():
            if not p.is_symlink():
                zf.write(p, f"cv/{p.name}")
        if core.DB.is_file():
            snap = Path(tmp) / "jobs.db"
            _db_snapshot(snap)
            zf.write(snap, "data/jobs.db")
    return buf.getvalue()


def _check_db(path: Path) -> None:
    try:
        db = sqlite3.connect(str(path))
        try:
            ok = db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            db.close()
    except sqlite3.DatabaseError as exc:
        raise SettingsError("data/jobs.db di backup rusak atau bukan database") from exc
    if not ok or not {"jobs", "applications"} <= tables:
        raise SettingsError("data/jobs.db di backup rusak atau bukan database AutoApply")


def _restore_db(src_path: Path) -> None:
    """Isi ulang database lewat SQLite, bukan menimpa filenya: sisa jobs.db-wal yang lama akan
    tercampur ke file baru dan merusaknya, dan di Windows file yang sedang dibuka tidak bisa ditimpa."""
    live = core.connect()
    try:
        if live.execute("SELECT 1 FROM jobs LIMIT 1").fetchone() and core._backup_db(live) is None:
            raise SettingsError("Database sekarang tidak bisa dicadangkan, jadi tidak ada yang diganti")
        src = sqlite3.connect(str(src_path))
        try:
            src.backup(live)
        finally:
            src.close()
    except sqlite3.Error as exc:
        raise SettingsError(f"Database tidak bisa dipulihkan: {str(exc)[:120]}") from exc
    finally:
        live.close()
    core.connect().close()              # migrasi kalau backup-nya dari versi lama


def restore_backup_zip(raw: bytes) -> dict:
    """Pulihkan konfigurasi, CV, dan DB dari ZIP hasil backup.

    Semua isi diperiksa dulu sebelum ada yang ditulis, supaya ZIP yang rusak tidak meninggalkan
    data setengah baru setengah lama.
    """
    if not raw:
        raise SettingsError("File backup kosong")
    yamls: dict[str, str] = {}
    cvs: dict[str, bytes] = {}
    has_db = False
    with tempfile.TemporaryDirectory() as tmp, _LOCK:
        db_path = Path(tmp) / "jobs.db"
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                if sum(i.file_size for i in zf.infolist()) > MAX_RESTORE:
                    raise SettingsError("Isi backup terlalu besar")
                for info in zf.infolist():
                    name = info.filename
                    if name in core.USER_FILES:
                        yamls[name] = zf.read(info).decode("utf-8")
                        _parse(yamls[name], name)
                    elif name.startswith("cv/"):
                        fname = name[3:]
                        if (fname and not fname.startswith(".") and not re.search(r'[<>:"/\\|?*\x00-\x1f]', fname)
                                and Path(fname).suffix.lower() in cv_index.CV_SUFFIXES):
                            cvs[fname] = zf.read(info)
                    elif name == "data/jobs.db":
                        db_path.write_bytes(zf.read(info))
                        has_db = True
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError) as exc:
            raise SettingsError("File bukan arsip ZIP yang valid") from exc
        except UnicodeDecodeError as exc:
            raise SettingsError("File pengaturan di backup tidak bisa dibaca") from exc
        if has_db:
            _check_db(db_path)
        restored = [*yamls, *(f"cv/{n}" for n in cvs), *(["data/jobs.db"] if has_db else [])]
        if not restored:
            raise SettingsError("Arsip ZIP tidak memuat file AutoApply yang dikenali")

        if has_db:                      # paling mungkin gagal, jadi didahulukan
            _restore_db(db_path)
        for name, text in yamls.items():
            dst = core.HERE / name
            if dst.exists():
                _backup(dst)
            core.write_private(dst, text)
        core.CV_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        for fname, content in cvs.items():
            dst = core.CV_DIR / fname
            dst.write_bytes(content)
            core.harden_file(dst)
    return {"restored": restored, "count": len(restored)}


# ------------------------------------------------------------------ screening.yaml
# isian form → potongan teks `match` dari aturan yang nilainya diatur isian itu
RULE_FIELDS: dict[str, tuple[str, ...]] = {
    "headline": ("linkedin headline",),
    "summary": ("profile summary",),
    "relevant_experience": ("describe your relevant experience",),
    "linkedin_url": ("linkedin url",),
    "github_url": ("github url",),
    "portfolio_url": ("portfolio url", "blog or portfolio"),
    "university": ("^school",),
    "study_field": ("^discipline",),
    "current_company": ("current company",),
    "current_title": ("current (job )?title",),
    "current_location": ("current location",),
    "nationality": ("right to work",),
    "work_permit": ("bekerja di indonesia",),
    "notice_period": ("notice period", "kapan (bisa|dapat) mulai"),
    "english_level": ("english proficiency", "proficiency in english", "rate your english"),
    "indonesian_level": ("proficiency in indonesian",),
    "willing_relocate": ("relokasi|berpindah",),
    "willing_onsite": ("work from office",),
    "willing_overtime": ("lembur",),
    "willing_travel": ("business trip|",),
}
# gaji disimpan sebagai teks rupiah; aturan lama yang menulis angka langsung ikut diperbarui
SALARY_FIELDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "expected_salary": ("expected_salary_text", ("desired salary", "take home pay")),
    "current_salary": ("current_salary_text", ("last salary received", "current monthly (gross )?salary")),
}
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")


def _rules(screen: dict) -> list[dict]:
    rules = screen.get("rules")
    return [r if isinstance(r, dict) else {} for r in rules] if isinstance(rules, list) else []


def _rule_indexes(rules: list[dict], keys: tuple[str, ...]) -> list[int]:
    return [i for i, r in enumerate(rules) if any(k in str(r.get("match") or "") for k in keys)]


def _real(value) -> str:
    """Nilai untuk ditampilkan di form; teks contoh dianggap kosong."""
    text = "" if value is None else str(value)
    return "" if core.is_placeholder(text) else text


def read_screening() -> dict:
    s = _read("screening.yaml")[1]
    rules = _rules(s)
    form: dict = {"qualification_text": _real(s.get("qualification_text"))}
    for field, (key, _old) in SALARY_FIELDS.items():
        form[field] = core.salary_digits(_real(s.get(key)))
    for field, keys in RULE_FIELDS.items():
        idx = _rule_indexes(rules, keys)
        # None = aturannya tidak ada di file, isian disembunyikan
        form[field] = _real(rules[idx[0]].get("value")) if idx else None
    return {
        "form": form,
        "rules": [{"index": i, "match": str(r.get("match") or ""), "value": str(r.get("value", "")),
                   "placeholder": core.is_placeholder(str(r.get("value", "")))}
                  for i, r in enumerate(rules)],
        "positive_fallback": bool(s.get("positive_fallback", False)),
    }


def rupiah(amount: int) -> str:
    return "Rp " + f"{amount:,}".replace(",", ".")


def fill_screening(text: str, form: dict) -> tuple[str, dict]:
    """Terapkan isian form ke isi screening.yaml → (teks baru, isi yang diharapkan).

    Isian kosong berarti belum diisi: nilai lama dibiarkan, kecuali gaji saat ini yang
    memang boleh kosong (bot berhenti kalau ditanya).
    """
    data = _parse(text, "screening.yaml")
    expected, rules = copy.deepcopy(data), _rules(data)
    top: dict[str, str] = {}
    updates: dict[int, str] = {}

    qualification = _text(form.get("qualification_text"), "Pendidikan terakhir", 200)
    if qualification:
        top["qualification_text"] = qualification
    for field, (key, old_rules) in SALARY_FIELDS.items():
        raw = str(form.get(field) if form.get(field) is not None else "").strip()
        if raw:
            amount = _number(raw, "Gaji")
            top[key] = rupiah(amount)
            for i in _rule_indexes(rules, old_rules):
                old = str(rules[i].get("value") or "")
                if _NUMBER_RE.search(old):
                    updates[i] = _NUMBER_RE.sub(str(amount), old, count=1)
        elif field == "current_salary" and field in form:
            top[key] = ""
    for field, keys in RULE_FIELDS.items():
        val = _text(form.get(field), field)
        if val:
            updates.update({i: val for i in _rule_indexes(rules, keys)})

    new = text
    for key, val in top.items():
        if expected.get(key) != val:
            new = set_scalar(new, key, val)
            expected[key] = val
    for i, val in updates.items():
        if rules[i].get("value") != val:
            new = set_rule_value(new, i, val)
            expected["rules"][i]["value"] = val
    return new, expected


def save_screening(form: dict) -> bool:
    with _LOCK:
        text, _data = _read("screening.yaml")
        return _commit("screening.yaml", text, *fill_screening(text, form))


def years_text(years: int) -> str:
    return "1 year" if years == 1 else f"{years} years"


def update_rule(index, match: str, value) -> bool:
    val = _text(value, "Jawaban")
    if not val:
        raise SettingsError("Jawaban wajib diisi")
    with _LOCK:
        text, data = _read("screening.yaml")
        rules = _rules(data)
        if not isinstance(index, int) or not 0 <= index < len(rules) \
                or str(rules[index].get("match") or "") != match:
            raise SettingsError("screening.yaml sudah berubah. Muat ulang halaman lalu coba lagi.")
        expected = copy.deepcopy(data)
        expected["rules"][index]["value"] = val
        return _commit("screening.yaml", text, set_rule_value(text, index, val), expected)


def suggest_pattern(question: str) -> str:
    """Pola regex literal untuk satu pertanyaan (tanda baca di ujung dibuang)."""
    words = question.strip().rstrip("?*: ").split()
    sep = " " if " ".join(question.split()) == question.strip() else r"\s+"
    return sep.join(re.escape(w) for w in words)


def add_rule(question: str, value, pattern: str = "") -> bool:
    question = str(question or "").strip()
    val = _text(value, "Jawaban")
    if not question or not val:
        raise SettingsError("Pertanyaan dan jawaban wajib diisi")
    if core.is_placeholder(val):
        raise SettingsError("Jawaban masih berupa teks contoh")
    pattern = str(pattern or "").strip() or suggest_pattern(question)
    try:
        rx = re.compile(pattern, re.I)
    except re.error as exc:
        raise SettingsError(f"Pola tidak valid: {exc}") from exc
    if rx.search(""):
        raise SettingsError("Pola terlalu umum: cocok dengan semua pertanyaan")
    if not rx.search(question):
        raise SettingsError("Pola tidak cocok dengan pertanyaan ini")
    with _LOCK:
        text, data = _read("screening.yaml")
        for topic in data.get("blocked_topics") or []:
            try:
                hit = re.search(str(topic), question, re.I)
            except re.error:
                hit = str(topic).lower() in question.lower()
            if hit:
                raise SettingsError("Pertanyaan ini masuk topik yang wajib dijawab manual (blocked_topics)")
        expected = copy.deepcopy(data)
        expected["rules"] = [{"match": pattern, "value": val}] + (data.get("rules") or [])
        return _commit("screening.yaml", text, insert_rule(text, pattern, val), expected)
