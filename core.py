#!/usr/bin/env python3
"""Modul bersama AutoApply: path, SQLite (skema + migrasi + backup), util teks,
kuota harian, token CV, gaji, dan preflight validasi konfigurasi.
"""
from __future__ import annotations

import hashlib
import html
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path

import requests
import yaml

FROZEN = bool(getattr(sys, "frozen", False))      # True di aplikasi hasil PyInstaller
# berkas program (template, tampilan dashboard)
APP_DIR = Path(getattr(sys, "_MEIPASS", "")) if FROZEN else Path(__file__).resolve().parent


def _user_dir() -> Path:
    """Folder isian & data pengguna. Aplikasi terpasang menyimpannya di luar folder program,
    supaya pembaruan tidak menghapusnya."""
    if os.environ.get("AUTOAPPLY_HOME"):
        return Path(os.environ["AUTOAPPLY_HOME"]).resolve()
    if FROZEN and sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "AutoApply"
    if FROZEN:
        return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "AutoApply"
    return APP_DIR


HERE = _user_dir()
DATA_DIR = HERE / "data"
DB = DATA_DIR / "jobs.db"
OUT = HERE / "out"
CV_DIR = HERE / "cv"
COVERLETTER_DIR = OUT / "coverletters"
BRIEF_DIR = OUT / "briefs"
TAILORED_DIR = OUT / "tailored"
SECRETS_DIR = HERE / "secrets"
TEMPLATE_DIR = APP_DIR / "templates"
USER_FILES = ("profile.yaml", "screening.yaml", "config.yaml")

DEFAULT_DAILY_LIMIT = 10
DEFAULT_MIN_SCORE = 45
DEFAULT_LINKEDIN_QUEUE = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    portal       TEXT NOT NULL,
    job_id       TEXT NOT NULL,
    title        TEXT,
    company      TEXT,
    location     TEXT,
    url          TEXT,
    salary       TEXT,
    posted       TEXT,
    keyword      TEXT,
    snippet      TEXT,
    first_seen   TEXT,
    last_seen    TEXT,
    status       TEXT DEFAULT 'new',
    score        REAL,
    reason       TEXT,
    cv_id        TEXT,
    description  TEXT,
    easy_apply   INTEGER,
    detail_tries INTEGER DEFAULT 0,
    ai_score     REAL,
    ai_reason    TEXT,
    ai_key       TEXT,
    PRIMARY KEY (portal, job_id)
);
CREATE INDEX IF NOT EXISTS idx_status ON jobs(status);
CREATE TABLE IF NOT EXISTS applications (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    portal      TEXT,
    job_id      TEXT,
    applied_at  TEXT,
    cv_path     TEXT,
    cover_letter TEXT,
    result      TEXT,
    evidence    TEXT
);
CREATE INDEX IF NOT EXISTS idx_app_job ON applications(portal, job_id);
CREATE TABLE IF NOT EXISTS cvs (
    cv_key    TEXT PRIMARY KEY,
    path      TEXT NOT NULL,
    label     TEXT,
    roles     TEXT,
    skills    TEXT,
    level     TEXT,
    chars     INTEGER,
    text      TEXT,
    indexed_at TEXT
);
CREATE TABLE IF NOT EXISTS outcomes (
    portal             TEXT NOT NULL,
    job_id             TEXT NOT NULL,
    replied_at         TEXT,
    test_at            TEXT,
    hr_interview_at    TEXT,
    user_interview_at  TEXT,
    interview_at       TEXT,
    offer_at           TEXT,
    accepted_at        TEXT,
    rejected_at        TEXT,
    ghosted_at         TEXT,
    followups          INTEGER NOT NULL DEFAULT 0,
    followed_at        TEXT,
    notes              TEXT,
    recruiter          TEXT,
    interview_at_sched TEXT,
    salary_offered     TEXT,
    PRIMARY KEY (portal, job_id)
);
CREATE TABLE IF NOT EXISTS email_suggestions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    portal          TEXT NOT NULL,
    job_id          TEXT NOT NULL,
    email_id        TEXT NOT NULL UNIQUE,
    sender          TEXT,
    subject         TEXT,
    received_at     TEXT,
    suggested_stage TEXT NOT NULL,
    snippet         TEXT,
    status          TEXT NOT NULL DEFAULT 'pending',
    created_at      TEXT
);
"""

# kolom yang ditambahkan setelah versi awal skema (untuk DB lama)
_JOB_COLUMNS = {
    "cv_id": "TEXT",
    "description": "TEXT",
    "easy_apply": "INTEGER",
    "detail_tries": "INTEGER DEFAULT 0",
    "ai_score": "REAL",
    "ai_reason": "TEXT",
    "ai_key": "TEXT",
}
_OUTCOME_COLUMNS = {
    "test_at": "TEXT",
    "hr_interview_at": "TEXT",
    "user_interview_at": "TEXT",
    "offer_at": "TEXT",
    "accepted_at": "TEXT",
    "ghosted_at": "TEXT",
    "notes": "TEXT",
    "recruiter": "TEXT",
    "interview_at_sched": "TEXT",
    "salary_offered": "TEXT",
}

# hasil di tabel applications yang berarti lowongan sudah diproses
# (tidak boleh diproses ulang otomatis; draft bukan lamaran)
DONE_RESULTS = (
    "submitted", "queued", "needs_review", "external_site", "failed",
    "submit_button_not_found", "submit_unconfirmed", "login_required",
    "no_continue", "error", "skipped",
)
# hasil yang boleh dicoba ulang saat --retry-failed
RETRYABLE_RESULTS = (
    "failed", "submit_button_not_found", "login_required", "no_continue", "error",
)
# hasil yang tidak boleh diulang otomatis di LinkedIn queue
NON_RETRY_RESULTS = (
    "submitted", "queued", "failed", "submit_unconfirmed", "external_site",
    "login_required", "no_continue", "error", "skipped", "submit_button_not_found",
)


# ------------------------------------------------------------------ waktu
def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def now_local_wib() -> datetime:
    return datetime.now(timezone(timedelta(hours=7)))


# ------------------------------------------------------------------ teks
def clean(text) -> str:
    if text is None:
        return ""
    return re.sub(r"\s+", " ", html.unescape(str(text))).strip()


def norm(text) -> str:
    """Huruf kecil, tanda baca jadi spasi, `+` dipertahankan (untuk '5+ years')."""
    if text is None:
        return ""
    return re.sub(r"[^a-z0-9+]+", " ", str(text).lower()).strip()


def phrase_in(phrase: str, text: str) -> bool:
    """Cek frasa sebagai kata utuh (bukan substring).

    'intern' tidak cocok dengan 'International' / 'internal';
    '5+ years' tidak cocok dengan '15+ years'; 'seo' tidak cocok dengan 'Seoul'.
    """
    p = norm(phrase)
    if not p:
        return False
    return f" {p} " in f" {norm(text)} "


# varian kata umum yang maknanya sama saat filter judul/dealbreaker
_PHRASE_VARIANTS = {
    "intern": ("internship", "interns", "internships"),
    "magang": ("pemagang", "magangnya"),
    "freelance": ("freelancer", "freelancers", "freelancing"),
    "fresh graduate": ("fresh graduates", "fresh grad"),
    "part time": ("parttime",),
}
# buat simetris: "internship" juga harus menangkap "intern"
for _k, _vs in list(_PHRASE_VARIANTS.items()):
    for _v in _vs:
        _PHRASE_VARIANTS.setdefault(_v, tuple(sorted(set(_PHRASE_VARIANTS.get(_v, ())) | {_k})))


def phrase_any_in(term: str, text: str) -> bool:
    """Seperti phrase_in, tapi juga mengenali varian kata (internship, freelancer, dll)."""
    if phrase_in(term, text):
        return True
    return any(phrase_in(v, text) for v in _PHRASE_VARIANTS.get(norm(term), ()))


def stable_id(text: str) -> str:
    """ID deterministik lintas-proses (pengganti hash() yang di-salt)."""
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------ YAML
def load_yaml(path) -> dict:
    p = Path(path)
    if not p.exists():
        return {}
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def ensure_user_files() -> None:
    """Buat file isian pribadi dari templates/ kalau belum ada (tidak pernah menimpa)."""
    HERE.mkdir(parents=True, exist_ok=True)
    for name in USER_FILES:
        path = HERE / name
        if not path.exists() and (TEMPLATE_DIR / name).exists():
            shutil.copyfile(TEMPLATE_DIR / name, path)
            harden_file(path)


def _load_user(name: str) -> dict:
    ensure_user_files()
    return load_yaml(HERE / name)


def search_keywords(cfg: dict, profile: dict) -> list[str]:
    """Kata kunci pencarian; kalau tidak diisi, pakai posisi yang dicari."""
    return [str(k) for k in cfg.get("keywords") or profile.get("target_roles") or []]


DEFAULT_MAX_AGE_DAYS = 7


def max_age_days(cfg: dict) -> int:
    """Umur maksimal lowongan yang dicari (hari); 0 = semua umur."""
    raw = (cfg or {}).get("search_max_age_days")
    try:
        return DEFAULT_MAX_AGE_DAYS if raw is None else max(0, int(float(raw)))
    except (TypeError, ValueError):
        return DEFAULT_MAX_AGE_DAYS


def load_config() -> dict:
    return _load_user("config.yaml")


def load_profile() -> dict:
    return _load_user("profile.yaml")


def load_screen() -> dict:
    """screening.yaml + `known_terms`: skill & peran dari profile.yaml yang boleh diklaim."""
    screen = _load_user("screening.yaml")
    if screen:
        profile = load_profile()
        screen["known_terms"] = [
            str(t) for key in ("skills", "target_roles") for t in (profile.get(key) or []) if t
        ]
    return screen


# ------------------------------------------------------------------ DB
def _db_file(conn: sqlite3.Connection) -> str | None:
    try:
        for row in conn.execute("PRAGMA database_list"):
            if row[2]:
                return row[2]
    except sqlite3.Error:
        pass
    return None


def _prune_backups(db_path: Path, keep: int = 3) -> None:
    baks = sorted(p for p in db_path.parent.glob(db_path.name + ".bak-*") if not p.name.endswith(".tmp"))
    for old in baks[:-keep] if len(baks) > keep else []:
        try:
            old.unlink()
        except OSError:
            pass


def _backup_db(conn: sqlite3.Connection) -> str | None:
    """Buat backup file DB secara atomik (0600) sebelum migrasi (simpan 3 terbaru)."""
    path = _db_file(conn)
    if not path:
        return None
    p = Path(path)
    if not p.exists():
        return None
    ts = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    bak = p.with_name(f"{p.name}.bak-{ts}")
    tmp = bak.with_name(bak.name + ".tmp")
    try:
        dst = sqlite3.connect(str(tmp))
        try:
            conn.backup(dst)
        finally:
            dst.close()
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, bak)
    except (sqlite3.Error, OSError):
        try:
            tmp.unlink()
        except OSError:
            pass
        return None
    _prune_backups(p)
    return str(bak)


def _missing_table_columns(conn: sqlite3.Connection, table: str, expected: dict[str, str]) -> list[tuple[str, str]]:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    if not row:
        return []
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    return [(name, ddl) for name, ddl in expected.items() if name not in cols]


def _missing_job_columns(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    return _missing_table_columns(conn, "jobs", _JOB_COLUMNS)


def _missing_outcome_columns(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    return _missing_table_columns(conn, "outcomes", _OUTCOME_COLUMNS)


def migrate(conn: sqlite3.Connection, backup: bool = True) -> None:
    """Migrasi aditif: tambahkan kolom yang belum ada di DB lama (backup dulu)."""
    missing_jobs = _missing_job_columns(conn)
    missing_outcomes = _missing_outcome_columns(conn)
    if not missing_jobs and not missing_outcomes:
        return
    if backup and conn.execute("SELECT 1 FROM jobs LIMIT 1").fetchone() is not None:
        if _backup_db(conn) is None:
            print("PERINGATAN: backup DB sebelum migrasi gagal; lanjut migrasi.", file=sys.stderr)
    for name, ddl in missing_jobs:
        conn.execute(f"ALTER TABLE jobs ADD COLUMN {name} {ddl}")
    for name, ddl in missing_outcomes:
        conn.execute(f"ALTER TABLE outcomes ADD COLUMN {name} {ddl}")
    conn.commit()


def connect(db_path=None) -> sqlite3.Connection:
    """Buka DB dengan setelan aman (WAL, busy_timeout) + skema/migrasi + backup."""
    path = Path(db_path) if db_path else DB
    created_dir = not path.parent.exists()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if created_dir:
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    conn = sqlite3.connect(str(path), timeout=60)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=60000")
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.DatabaseError:
        pass
    conn.execute("PRAGMA foreign_keys=ON")

    # backup SEBELUM executescript/ALTER bila DB lama butuh migrasi kolom
    legacy_missing = _missing_job_columns(conn) or _missing_outcome_columns(conn)
    if legacy_missing:
        has_rows = conn.execute("SELECT 1 FROM jobs LIMIT 1").fetchone() is not None
        if has_rows and _backup_db(conn) is None:
            print("PERINGATAN: backup DB sebelum migrasi gagal; lanjut migrasi.", file=sys.stderr)
    conn.executescript(SCHEMA)
    migrate(conn, backup=False)
    harden_file(path)
    return conn


# bentuk badan usaha: bukan bagian dari nama
_LEGAL_FORMS = re.compile(
    r"\b(?:pt|cv|ud|tbk|persero|inc|incorporated|ltd|limited|llc|llp|corp|corporation|"
    r"co|company|pte|sdn|bhd|gmbh|plc|sa|bv)\b",
)
_TRAILING_REGION = re.compile(r"(?: (?:group|indonesia))+$")
# kata umum: "Bank Indonesia" bukan "Bank", "Media Group" bukan "Media"
_GENERIC_NAMES = frozenset(
    "bank media asuransi rumah sakit yayasan universitas politeknik sekolah hotel klinik koperasi toko "
    "digital global solusi teknologi tech power pos kereta api energi logistik konsultan kimia semen".split()
)
# nama samaran portal: dua lowongan "Private Advertiser" belum tentu dari perusahaan yang sama
_ANONYMOUS = frozenset((
    "private advertiser", "confidential", "anonymous", "company confidential", "confidential company",
    "perusahaan dirahasiakan", "dirahasiakan", "rahasia", "perusahaan rahasia", "nama perusahaan dirahasiakan",
))


@lru_cache(maxsize=16384)
def _company_core(name: str) -> str:
    """Nama tanpa badan usaha: 'PT Bank Indonesia (Persero)' jadi 'bank indonesia'."""
    raw = norm(name)
    return re.sub(r"\s+", " ", _LEGAL_FORMS.sub(" ", raw)).strip() or raw


@lru_cache(maxsize=16384)
def normalize_company(name: str) -> str:
    """Normalisasi nama perusahaan untuk blacklist, cooldown, dan deduplikasi lintas portal."""
    base = _company_core(name)
    short = _TRAILING_REGION.sub("", base)
    if all(w in _GENERIC_NAMES or w in ("group", "indonesia") for w in short.split()):
        return base
    return short


def _company_known(name: str) -> bool:
    return bool(norm(name)) and norm(name) not in _ANONYMOUS and _company_core(name) not in _ANONYMOUS


@lru_cache(maxsize=16384)
def normalize_job_key(company: str, title: str) -> tuple[str, str]:
    """Kunci normalisasi (perusahaan, judul) untuk mendeteksi lowongan ganda lintas portal."""
    return normalize_company(company), norm(title)


def company_blocked(company: str, profile: dict) -> str | None:
    """Return pola perusahaan yang memblokir `company` dari profile['exclude_companies'], atau None."""
    comp = _company_core(company or "")
    if not comp:
        return None
    for bad in (profile or {}).get("exclude_companies") or []:
        b = str(bad or "").strip()
        if norm(b) and (phrase_in(_company_core(b), comp) or normalize_company(b) == normalize_company(company)):
            return b
    return None


def find_cross_portal_duplicate(conn: sqlite3.Connection, portal: str, job_id: str,
                                company: str, title: str) -> dict | None:
    """Cek apakah lowongan identik (perusahaan + judul sama) di portal lain sudah dilamar/diantrekan."""
    key = normalize_job_key(company or "", title or "")
    if not key[0] or not key[1] or not _company_known(company):
        return None
    rows = conn.execute(
        "SELECT DISTINCT j.portal, j.job_id, j.company, j.title, a.result"
        " FROM applications a JOIN jobs j ON j.portal=a.portal AND j.job_id=a.job_id"
        " WHERE a.result IN ('submitted','submit_unconfirmed','queued')"
        "   AND j.portal != ?",
        (portal,),
    ).fetchall()
    hits = [r for r in rows if normalize_job_key(r["company"] or "", r["title"] or "") == key]
    if not hits:
        return None
    # yang sudah terkirim lebih menentukan daripada yang baru mengantre
    best = min(hits, key=lambda r: r["result"] == "queued")
    return {"portal": best["portal"], "job_id": best["job_id"], "result": best["result"]}


def int_setting(cfg: dict | None, key: str, default: int = 0) -> int:
    """Angka bulat >= 0 dari config.yaml; isi yang tidak masuk akal = default."""
    raw = (cfg or {}).get(key)
    try:
        return default if raw is None or raw == "" else max(0, int(float(raw)))
    except (TypeError, ValueError, OverflowError):
        return default


def company_in_cooldown(conn: sqlite3.Connection, company: str, cfg: dict,
                        exclude_portal: str = "", exclude_job_id: str = "") -> str | None:
    """Return alasan jika perusahaan sedang dalam masa cooldown lamaran, atau None."""
    days = int_setting(cfg, "company_cooldown_days")
    if days <= 0 or not _company_known(company):
        return None
    target = normalize_company(company)
    cap = max(1, int_setting(cfg, "max_per_company"))
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    rows = conn.execute(
        "SELECT DISTINCT j.portal, j.job_id, j.company"
        " FROM applications a JOIN jobs j ON j.portal=a.portal AND j.job_id=a.job_id"
        " WHERE a.result IN ('submitted','submit_unconfirmed','queued')"
        "   AND a.applied_at >= ?"
        "   AND NOT (j.portal=? AND j.job_id=?)",
        (since, exclude_portal, exclude_job_id),
    ).fetchall()
    hits = sum(1 for r in rows if normalize_company(r["company"] or "") == target)
    if hits >= cap:
        return f"cooldown perusahaan ({hits} lamaran dalam {days} hari)"
    return None


def company_skip_reason(conn: sqlite3.Connection, portal: str, job_id: str, company: str, title: str,
                        profile: dict, cfg: dict) -> tuple[str, bool]:
    """Alasan melewati lowongan karena perusahaannya → (alasan, permanen); ('', False) = boleh dilamar.

    Hanya alasan permanen yang boleh dicatat sebagai 'skipped'. Cooldown akan berakhir dan antrean
    di portal lain bisa dibatalkan; kalau dicatat, lowongannya tidak pernah dicoba lagi.
    """
    blocked = company_blocked(company, profile)
    if blocked:
        return f"perusahaan diblokir: {blocked}", True
    if (cfg or {}).get("dedup_cross_portal", True) is not False:
        dup = find_cross_portal_duplicate(conn, portal, job_id, company, title)
        if dup:
            return f"duplikat lintas portal ({dup['portal']}:{dup['job_id']})", dup["result"] != "queued"
    return company_in_cooldown(conn, company, cfg, portal, job_id) or "", False


def record_application(conn: sqlite3.Connection, portal: str, job_id: str, cv_key: str,
                       cover_letter: str, result: str, evidence: str = "") -> None:
    """Simpan hasil lamaran; idempotent per (portal, job_id, result)."""
    conn.execute(
        "DELETE FROM applications WHERE portal=? AND job_id=? AND result=?",
        (portal, job_id, result),
    )
    conn.execute(
        "INSERT INTO applications (portal, job_id, applied_at, cv_path, cover_letter, result, evidence)"
        " VALUES (?,?,?,?,?,?,?)",
        (portal, job_id, now_iso(), cv_key or "", cover_letter or "", result, evidence or ""),
    )


def has_result(conn: sqlite3.Connection, portal: str, job_id: str, results) -> bool:
    marks = ",".join("?" for _ in results)
    row = conn.execute(
        f"SELECT 1 FROM applications WHERE portal=? AND job_id=? AND result IN ({marks}) LIMIT 1",
        (portal, job_id, *results),
    ).fetchone()
    return row is not None


def has_submitted(conn: sqlite3.Connection, portal: str, job_id: str) -> bool:
    return has_result(conn, portal, job_id, ("submitted",))


def has_submitted_or_unconfirmed(conn: sqlite3.Connection, portal: str, job_id: str) -> bool:
    return has_result(conn, portal, job_id, ("submitted", "submit_unconfirmed"))


def clear_results(conn: sqlite3.Connection, portal: str, job_id: str,
                  results=("queued", "needs_review")) -> None:
    """Hapus baris hasil tertentu untuk satu lowongan (mis. antrean LinkedIn basi)."""
    marks = ",".join("?" for _ in results)
    conn.execute(
        f"DELETE FROM applications WHERE portal=? AND job_id=? AND result IN ({marks})",
        (portal, job_id, *results),
    )


def processed_result(conn: sqlite3.Connection, portal: str, job_id: str) -> str:
    """Hasil terakhir yang tercatat (selain draft), atau '' bila belum pernah diproses."""
    row = conn.execute(
        "SELECT result FROM applications WHERE portal=? AND job_id=? AND result != 'draft'"
        # versi lama mencatat 'skipped' permanen hanya karena suratnya belum dibuat
        " AND NOT (result='skipped' AND evidence='surat belum ada')"
        " ORDER BY id DESC LIMIT 1",
        (portal, job_id),
    ).fetchone()
    return row["result"] if row else ""


def rules_changed_since(iso_time: str) -> bool:
    """True kalau screening.yaml/profile.yaml diubah setelah `iso_time`."""
    try:
        at = datetime.fromisoformat(iso_time)
    except (TypeError, ValueError):
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    mtimes = [int(p.stat().st_mtime) for p in (HERE / "screening.yaml", HERE / "profile.yaml")
              if p.exists()]
    return bool(mtimes) and max(mtimes) > at.timestamp()


def already_processed(conn: sqlite3.Connection, portal: str, job_id: str,
                      retry_failed: bool = False, retry_review: bool = False) -> bool:
    """True bila lowongan tidak boleh diproses ulang otomatis.

    `needs_review` dicoba lagi SEKALI setiap kali aturan/profil diubah (bukan tiap
    hari, supaya tidak menghabiskan antrean), atau kapan saja dengan retry_review.
    """
    if has_submitted_or_unconfirmed(conn, portal, job_id):
        return True
    res = processed_result(conn, portal, job_id)
    if not res:
        return False
    if res == "needs_review":
        if retry_review:
            return False
        row = conn.execute(
            "SELECT applied_at FROM applications WHERE portal=? AND job_id=? AND result='needs_review'"
            " ORDER BY id DESC LIMIT 1", (portal, job_id),
        ).fetchone()
        return not rules_changed_since(row["applied_at"])
    if retry_failed and res in RETRYABLE_RESULTS:
        return False
    return True


# ------------------------------------------------------------------ kuota
def daily_cap(cfg: dict) -> int:
    raw = (cfg or {}).get("daily_apply_limit")
    if raw is None:
        return DEFAULT_DAILY_LIMIT
    try:
        return max(0, int(float(raw)))
    except (TypeError, ValueError):
        return DEFAULT_DAILY_LIMIT


def min_score(cfg: dict) -> float:
    """Skor minimal untuk dilamar (config.yaml: min_apply_score)."""
    raw = (cfg or {}).get("min_apply_score")
    try:
        return DEFAULT_MIN_SCORE if raw is None else min(100, max(0, float(raw)))
    except (TypeError, ValueError):
        return DEFAULT_MIN_SCORE


def linkedin_queue_limit(cfg: dict) -> int:
    """Jumlah lamaran LinkedIn yang disiapkan per proses (config.yaml: linkedin_queue_limit)."""
    raw = (cfg or {}).get("linkedin_queue_limit")
    try:
        return DEFAULT_LINKEDIN_QUEUE if raw is None else max(0, int(float(raw)))
    except (TypeError, ValueError):
        return DEFAULT_LINKEDIN_QUEUE


def submitted_last_24h(conn: sqlite3.Connection, portal: str | None = None) -> int:
    """Jumlah lamaran terkirim dalam 24 jam terakhir (semua portal bila portal=None).

    `submit_unconfirmed` ikut dihitung: tombol Submit sudah diklik, jadi bisa saja terkirim.
    """
    since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
    if portal:
        row = conn.execute(
            "SELECT COUNT(*) FROM applications WHERE portal=? AND result IN ('submitted','submit_unconfirmed') AND applied_at >= ?",
            (portal, since),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COUNT(*) FROM applications WHERE result IN ('submitted','submit_unconfirmed') AND applied_at >= ?",
            (since,),
        ).fetchone()
    return int(row[0] or 0) if row else 0


def quota_frees_at(conn: sqlite3.Connection, cap: int) -> datetime | None:
    """Kapan kuota 24 jam terbuka lagi minimal satu, kalau sekarang habis."""
    since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
    rows = conn.execute("SELECT applied_at FROM applications WHERE applied_at >= ?"
                        " AND result IN ('submitted','submit_unconfirmed') ORDER BY applied_at", (since,)).fetchall()
    if cap < 1 or len(rows) < cap:
        return None
    at = datetime.fromisoformat(rows[len(rows) - cap][0])
    return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)) + timedelta(hours=24)


def remaining_quota(conn: sqlite3.Connection, cfg: dict, portal: str | None = None) -> int:
    return max(0, daily_cap(cfg) - submitted_last_24h(conn, portal))


# ------------------------------------------------------------------ tab Chrome
def _who_answers(cdp: str) -> str:
    """Program yang menjawab di port debug, untuk pesan galat."""
    try:
        with requests.Session() as s:
            s.trust_env = False             # localhost tidak boleh lewat proxy
            info = s.get(cdp.rstrip("/") + "/json/version", timeout=3).json()
        return f"{info.get('Browser')} | {info.get('User-Agent')}"[:300]
    except (requests.RequestException, ValueError, AttributeError):
        return "tidak ada"


def connect_chrome(pw, cdp: str):
    """Sambungkan ke Chrome bot; kalau gagal, berhenti dengan pesan yang bisa ditindaklanjuti."""
    try:
        return pw.chromium.connect_over_cdp(cdp, timeout=20000)
    except Exception as exc:  # noqa: BLE001
        # "Browser context management is not supported" = yang menjawab tidak punya profil browser
        # yang bisa dipakai. Terjadi di Mac setelah semua jendela Chrome bot ditutup (tidak selalu;
        # diuji di packaging/smoke_test.py)
        raise SystemExit("Tidak bisa tersambung ke Chrome bot.\n"
                         "Tutup Chrome bot sepenuhnya (Mac: Cmd+Q), klik Buka Chrome bot di dashboard"
                         " (atau start-chrome.bat), lalu jalankan lagi.\n"
                         f"Yang menjawab di {cdp}: {_who_answers(cdp)}\n"
                         f"Detail: {(str(exc).splitlines() or [''])[0][:200]}") from None


def open_tab(browser):
    """Tab baru di latar belakang Chrome bot.

    new_page() membuka tab di depan: jendela yang sudah di-minimize muncul lagi dan
    merebut fokus di setiap lowongan. Kalau cara ini tidak didukung, pakai new_page().
    """
    ctx = browser.contexts[0]
    try:
        cdp = browser.new_browser_cdp_session()
        try:
            with ctx.expect_page(timeout=10000) as opened:
                cdp.send("Target.createTarget", {"url": "about:blank", "background": True})
            return opened.value
        finally:
            cdp.detach()
    except Exception:  # noqa: BLE001
        return ctx.new_page()


def show_tab(page) -> None:
    """Munculkan tab ke depan; hanya saat pengguna harus bertindak (login/captcha)."""
    try:
        page.bring_to_front()
    except Exception:  # noqa: BLE001
        pass


def capture(page, path) -> None:
    """Screenshot yang juga jalan di tab latar belakang / jendela yang di-minimize.

    Chrome tidak menggambar tab seperti itu, jadi screenshot biasa sering menunggu
    sampai timeout. Selama screencast aktif, Chrome tetap menggambar.
    """
    cdp = None
    try:
        cdp = page.context.new_cdp_session(page)
        cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 1})
    except Exception:  # noqa: BLE001
        pass
    try:
        # timeout pendek: screenshot hanya bukti, jangan sampai menggagalkan lamaran
        page.screenshot(path=str(path), timeout=8000, animations="disabled")
    finally:
        if cdp is not None:
            try:
                cdp.send("Page.stopScreencast")
                cdp.detach()
            except Exception:  # noqa: BLE001
                pass


# ------------------------------------------------------------------ path util
def ensure_out_dirs() -> None:
    for p in (DATA_DIR, OUT, COVERLETTER_DIR, BRIEF_DIR, TAILORED_DIR, CV_DIR):
        p.mkdir(parents=True, exist_ok=True, mode=0o700)


def harden_file(path) -> None:
    """Batasi izin file sensitif (screenshot, audit log, tracker, DB) ke 0600."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def write_private(path, text: str) -> None:
    """Tulis file rahasia secara atomik dengan izin 0600 (folder dibuat 0700)."""
    path = Path(path)
    created_dir = not path.parent.exists()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if created_dir:
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ------------------------------------------------------------------ CV
# kata yang boleh mendahului nama file di label halaman ("Select resume cv-seo.pdf")
_CV_PREFIX = r"(?:(?:select|deselect|selected|choose|use|pilih|dipilih|gunakan|resume|résumé|file|uploaded)\b[\s:]*)*"


def _cv_name(text: str) -> str:
    return re.sub(r"[\s_\-\u2060\u00a0]+", " ", text or "").strip().lower()


def cv_matches(cv_key: str, text: str) -> bool:
    """True kalau `text` (label radio di halaman) menunjuk persis ke file CV ini.

    Nama file harus sama utuh: 'cv-marketing.pdf' tidak cocok dengan
    'cv-digital-marketing.pdf'. Beda tanda hubung/garis bawah/spasi diabaikan.
    """
    if not cv_key:
        return False
    full = re.compile(_CV_PREFIX + re.escape(_cv_name(cv_key)) + r"(?![\w.])")
    stem = re.compile(_CV_PREFIX + re.escape(_cv_name(Path(cv_key).stem)))
    return any(full.match(n) or stem.fullmatch(n)
               for n in (_cv_name(line) for line in (text or "").splitlines()))


def letter_body(text: str) -> str:
    """Isi surat tanpa header metadata (dipisah baris '---' tersendiri)."""
    head, sep, body = (text or "").partition("\n---\n")
    return (body if sep else head).strip()


# ------------------------------------------------------------------ gaji
_UNIT_MULT = {
    "jt": 1_000_000, "juta": 1_000_000, "million": 1_000_000, "m": 1_000_000,
    "rb": 1_000, "ribu": 1_000, "thousand": 1_000, "k": 1_000,
    "miliar": 1_000_000_000, "milyar": 1_000_000_000, "billion": 1_000_000_000,
}
_UNIT_RE = re.compile(
    r"(\d+(?:[.,]\d+)*)\s*(miliar|milyar|billion|million|thousand|juta|ribu|jt|rb|k|m)(?![a-z])",
    re.I,
)
_RANGE_RE = re.compile(
    r"(\d+(?:[.,]\d+)*)\s*(miliar|milyar|billion|million|thousand|juta|ribu|jt|rb|k|m)?"
    r"\s*(?:-|–|—|sampai|hingga|\bto\b)\s*"
    r"(?:rp\.?\s*|idr\s*|s\$\s*|sgd\s*|usd\s*)?"
    r"(\d+(?:[.,]\d+)*)\s*(miliar|milyar|billion|million|thousand|juta|ribu|jt|rb|k|m)?",
    re.I,
)
_PLAIN_RANGE_RE = re.compile(
    r"(\d[\d.,]*)\s*(?:-|–|—|sampai|hingga|\bto\b)\s*(\d[\d.,]*)", re.I
)
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")
_CURRENCY_FOREIGN = re.compile(
    r"(\bs\$\s*|\bsgd\b|\busd\b|\$|€|£|\beur\b|\bgbp\b|\brm\b|\bmyr\b|₹|\binr\b|\baud\b|\bcad\b)"
)
_CURRENCY_IDR = re.compile(r"\b(rp\.?|idr)\b")
_PERIOD_YEAR = re.compile(
    r"(per\s*tahun|/\s*tahun|/\s*thn|per\s*annum|per\s*year|/\s*year|/\s*yr|a\s*year"
    r"|(?:annual|yearly)\s+(?:salary|pay|compensation|package|income))"
)
_PERIOD_MONTH = re.compile(r"(per\s*bulan|/\s*bulan|/\s*bln|monthly|per\s*month|a\s*month)")


def _to_decimal(num: str, unit_mult: int) -> Decimal:
    n = (num or "").strip()
    if unit_mult > 1:
        # dengan satuan: "7,5" / "7.5" = desimal; "10.000 juta" = ribuan
        if "," in n and "." not in n and len(n.rsplit(",", 1)[1]) <= 2:
            n = n.replace(".", "").replace(",", ".")
        elif "." in n and "," not in n and n.count(".") == 1 and len(n.rsplit(".", 1)[1]) <= 2:
            pass
        else:
            n = n.replace(".", "").replace(",", "")
        return Decimal(n) * unit_mult
    # tanpa satuan: "10.000.000" / "8,000,000" / "10.000.000,00" / "7000"
    s = n
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?", s):
        s = s.split(",")[0].replace(".", "")
    elif re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?", s):
        s = s.split(".")[0].replace(",", "")
    elif "," in s and "." not in s:
        return Decimal(s.replace(",", ".")).to_integral_value(rounding=ROUND_HALF_UP)
    else:
        s = s.replace(",", "").replace(".", "")
    return Decimal(s)


def salary_digits(text: str) -> str:
    """Ubah teks gaji jadi angka mentah untuk kolom gaji LinkedIn/JobStreet.

    'Rp 8 million' -> '8000000'; 'Rp 7,5 juta' -> '7500000';
    'Rp 10.000.000' -> '10000000'; 'Rp 10k' -> '10000'; '10jt' -> '10000000';
    '7000' -> '7000'; teks tanpa angka -> ''.
    """
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).lower()
    s = re.sub(r"\b(?:rp\.?|idr)\b", " ", s)
    m = _UNIT_RE.search(s)
    if m:
        try:
            val = _to_decimal(m.group(1), _UNIT_MULT[m.group(2).lower()])
            return str(int(val))
        except (InvalidOperation, ValueError, KeyError):
            pass
    m2 = _NUM_RE.search(s)
    if not m2:
        return ""
    try:
        return str(int(_to_decimal(m2.group(0), 1)))
    except (InvalidOperation, ValueError):
        return ""


def parse_salary_idr(text: str) -> tuple[int, int] | None:
    """Parse rentang gaji bulanan IDR dari teks lowongan.

    Return (low, high) dalam rupiah/bulan, atau None kalau tidak yakin
    (teks tanpa angka, mata uang asing, atau rentang tidak valid).
    """
    if not text:
        return None
    s = unicodedata.normalize("NFKC", str(text)).lower()
    if _CURRENCY_FOREIGN.search(s) and not _CURRENCY_IDR.search(s):
        return None
    low = high = None
    m = _RANGE_RE.search(s)
    if m and (m.group(2) or m.group(4)):
        u1 = (m.group(2) or m.group(4) or "").lower()
        u2 = (m.group(4) or m.group(2) or "").lower()
        try:
            low = int(_to_decimal(m.group(1), _UNIT_MULT.get(u1, 1)))
            high = int(_to_decimal(m.group(3), _UNIT_MULT.get(u2, 1)))
        except (InvalidOperation, ValueError, KeyError):
            low = high = None
    if low is None:
        units = list(_UNIT_RE.finditer(s))
        if units:
            try:
                low = high = int(_to_decimal(units[0].group(1), _UNIT_MULT[units[0].group(2).lower()]))
            except (InvalidOperation, ValueError, KeyError):
                return None
        else:
            # tanpa satuan/currency: butuh angka besar khas gaji; "2024-2025" bukan gaji
            pm = _PLAIN_RANGE_RE.search(s)
            try:
                if pm:
                    low = int(_to_decimal(pm.group(1), 1))
                    high = int(_to_decimal(pm.group(2), 1))
                else:
                    nm = _NUM_RE.search(s)
                    if not nm:
                        return None
                    low = high = int(_to_decimal(nm.group(0), 1))
            except (InvalidOperation, ValueError):
                return None
            if low < 100_000:
                return None
    if low is None or high is None or low <= 0 or high < low:
        return None
    if _PERIOD_YEAR.search(s) and not _PERIOD_MONTH.search(s):
        low = low // 12
        high = high // 12
    return low, high


# ------------------------------------------------------------------ preflight
PLACEHOLDER_PATTERNS = [
    r"\bGANTI\b",
    r"NAMA UNIVERSITASMU",
    r"NAMA PERUSAHAAN SEKARANG",
    r"JABATAN SEKARANG",
    r"USERNAME",
    r"example\.com",
    r"emailkamu@gmail\.com",
    r"Nama Lengkap Kamu",
    r"\+62 8xx",
]
_PLACEHOLDER_RE = re.compile("|".join(PLACEHOLDER_PATTERNS), re.I)


def is_placeholder(value) -> bool:
    return isinstance(value, str) and bool(_PLACEHOLDER_RE.search(value))


def _iter_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _iter_strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _iter_strings(v)


def validate_setup_details(profile: dict | None, screen: dict | None,
                           cfg: dict | None = None) -> list[tuple[str, str]]:
    """Validasi konfigurasi → daftar (jenis, pesan); jenis: 'placeholder' | 'config'."""
    problems: list[tuple[str, str]] = []
    profile = profile or {}
    screen = screen or {}

    for field in ("nama", "email", "telepon"):
        val = str(profile.get(field) or "").strip()
        if not val:
            problems.append(("config", f"profile.yaml: '{field}' belum diisi"))
        elif is_placeholder(val):
            problems.append(("placeholder", f"profile.yaml: '{field}' masih placeholder ({val!r})"))
    for field in ("target_roles", "skills", "tahun_pengalaman", "level"):
        if field in profile and profile[field] in (None, "", []):
            problems.append(("placeholder", f"profile.yaml: '{field}' belum diisi"))
    email = str(profile.get("email") or "")
    if email and "@" not in email:
        problems.append(("config", "profile.yaml: 'email' tidak valid"))

    for key in ("expected_salary_text", "years_experience_text", "qualification_text"):
        val = str(screen.get(key) or "").strip()
        if not val:
            problems.append(("config", f"screening.yaml: '{key}' belum diisi"))
        elif is_placeholder(val):
            problems.append(("placeholder", f"screening.yaml: '{key}' masih placeholder ({val!r})"))

    shown = 0
    for s in _iter_strings(screen):
        if is_placeholder(s):
            problems.append(("placeholder", f"screening.yaml: masih ada teks contoh/placeholder: {s[:70]!r}"))
            shown += 1
            if shown >= 8:
                problems.append(("placeholder", "screening.yaml: ... (dan placeholder lainnya)"))
                break

    if not isinstance(screen.get("skill_years") or {}, dict):
        problems.append(("config", "screening.yaml: 'skill_years' harus berupa 'skill: tahun'"))

    rules = screen.get("rules")
    if rules is not None and not isinstance(rules, list):
        problems.append(("config", "screening.yaml: 'rules' harus berupa list"))
    else:
        for i, rule in enumerate(rules or []):
            if not isinstance(rule, dict) or not isinstance(rule.get("match"), str) or "value" not in rule:
                problems.append(("config", f"screening.yaml: rules[{i}] harus punya 'match' (string) dan 'value'"))
                continue
            if not rule["match"].strip():
                problems.append(("config", f"screening.yaml: rules[{i}] 'match' kosong (akan cocok ke semua)"))
            else:
                try:
                    re.compile(rule["match"], re.I)
                except re.error as exc:
                    problems.append(("config", f"screening.yaml: regex rules[{i}] tidak valid: {exc}"))
            if is_placeholder(str(rule.get("value") or "")):
                problems.append(("placeholder", f"screening.yaml: rules[{i}] value masih placeholder: "
                                                f"{str(rule.get('value'))[:60]!r}"))
    blocked = screen.get("blocked_topics")
    if blocked is not None and not isinstance(blocked, (list, tuple)):
        problems.append(("config", "screening.yaml: 'blocked_topics' harus berupa list"))
        blocked = []
    for i, pat in enumerate(blocked or []):
        if not str(pat).strip():
            problems.append(("config", f"screening.yaml: blocked_topics[{i}] kosong (akan memblokir semua)"))
            continue
        try:
            re.compile(str(pat), re.I)
        except re.error as exc:
            problems.append(("config", f"screening.yaml: blocked_topics[{i}] regex tidak valid: {exc}"))

    if cfg is not None:
        cfg = cfg or {}
        for key in ("max_pages", "max_pages_linkedin", "jobstreet_pages", "daily_apply_limit",
                    "linkedin_request_delay", "search_max_age_days", "min_apply_score",
                    "linkedin_queue_limit", "company_cooldown_days", "max_per_company",
                    "housekeeping_archive_days", "housekeeping_prune_days"):
            if key in cfg and cfg[key] is not None:
                try:
                    if float(cfg[key]) < 0:
                        problems.append(("config", f"config.yaml: '{key}' tidak boleh negatif"))
                except (TypeError, ValueError):
                    problems.append(("config", f"config.yaml: '{key}' harus angka"))
        if not isinstance(cfg.get("linkedin_easy_apply_only", True), bool):
            problems.append(("config", "config.yaml: 'linkedin_easy_apply_only' harus true atau false"))
        portals = cfg.get("portals")
        if portals is not None and not isinstance(portals, (list, tuple)):
            problems.append(("config", "config.yaml: 'portals' harus berupa list"))
        elif isinstance(portals, (list, tuple)):
            for portal in portals:
                if portal not in ("linkedin", "glints", "kalibrr", "dealls", "karirhub", "himalayas", "jobstreet"):
                    problems.append(("config", f"config.yaml: portal tidak dikenal: {portal}"))
    return problems


def validate_setup(profile: dict | None, screen: dict | None, cfg: dict | None = None) -> list[str]:
    """Validasi konfigurasi sebelum melamar. Return daftar masalah (kosong = OK)."""
    return [msg for _kind, msg in validate_setup_details(profile, screen, cfg)]


def preflight_ok(profile: dict | None, screen: dict | None, cfg: dict | None = None) -> bool:
    """Cetak masalah konfigurasi dan return False bila belum siap melamar.

    AUTOAPPLY_ALLOW_PLACEHOLDERS=1 hanya melewati masalah placeholder/nilai contoh,
    BUKAN error struktural (regex rusak, angka negatif, portal tidak dikenal).
    """
    details = validate_setup_details(profile, screen, cfg)
    if not details:
        return True
    if os.environ.get("AUTOAPPLY_ALLOW_PLACEHOLDERS") == "1":
        details = [(k, m) for k, m in details if k != "placeholder"]
        if not details:
            print("PERINGATAN: placeholder dilewati karena AUTOAPPLY_ALLOW_PLACEHOLDERS=1",
                  file=sys.stderr)
            return True
    print("PREFLIGHT GAGAL — perbaiki konfigurasi dulu (atau set "
          "AUTOAPPLY_ALLOW_PLACEHOLDERS=1 untuk melewati placeholder):", file=sys.stderr)
    for _kind, msg in details:
        print("  -", msg, file=sys.stderr)
    return False
