#!/usr/bin/env python3
"""Pencocokan jawaban screening ke opsi/kolom formulir (murni, tanpa browser).

Prinsip: lebih baik tidak menjawab (None → needs_review) daripada menjawab salah.
- Cocok per kata utuh, bukan potongan huruf ("ya" tidak cocok dengan "saya").
- Jawaban positif tidak pernah memilih opsi bernada negatif, dan sebaliknya.
- Lama waktu & gaji dibandingkan sebagai angka/rentang, bukan sebagai teks.
"""
from __future__ import annotations

import re

import core

ANSWER_ALIASES = {
    "yes": ["ya", "yes", "bersedia", "saya bersedia", "true"],
    "no": ["tidak", "no", "tidak bersedia", "false"],
    "1 month": ["1 month", "1 bulan", "satu bulan", "one month", "30 hari"],
    "high school (sma/smk)": ["high school", "senior high school", "sma/smk", "sma", "smk"],
    "diploma (d3)": ["diploma 3", "diploma iii", "d3", "d-3"],
    "master degree (s2)": ["master's degree", "master degree", "master", "magister", "s2"],
    "doctoral degree (s3)": ["doctoral degree", "doctorate", "phd", "s3"],
    "bachelor degree (s1)": ["bachelor degree", "bachelor's degree", "bachelor", "s1", "sarjana",
                             "s1 / bachelor degree", "diploma 4 / s1"],
    "advanced": ["advanced", "mahir", "lanjutan", "professional", "professional working",
                 "full professional", "fluent"],
    "basic": ["basic", "beginner", "elementary", "dasar", "pemula"],
    "intermediate": ["intermediate", "conversational", "limited working", "menengah"],
    "fluent": ["fluent", "full professional", "advanced", "fasih", "lancar", "mahir"],
    "native": ["native", "fluent", "fasih", "mother tongue", "bahasa ibu", "native or bilingual"],
    "immediately": ["segera", "immediately", "asap", "dapat segera",
                    "none, i'm ready to go now", "less than 1 month", "kurang dari 1 bulan"],
    "indonesian citizen": ["wni", "warga negara indonesia", "indonesian citizen"],
}

_YES = {"yes", "ya", "true", "bersedia"}
_NO = {"no", "tidak", "false"}
_NEGATIONS = {"no", "not", "never", "none", "neither", "without", "cannot", "false",
              "tidak", "tak", "bukan", "belum", "tanpa"}


def answer_candidates(want: str) -> list[str]:
    w = want.strip().lower()
    return [want] + [a for a in ANSWER_ALIASES.get(w, []) if a.lower() != w]


def _flat(text) -> str:
    return re.sub(r"[\s\u2060\u200b\u00a0]+", " ", str(text or "")).strip().lower()


def is_negative(text: str) -> bool:
    """True kalau teks bernada negatif ('Tidak, saya tidak bersedia', "I don't have")."""
    low = _flat(text).replace("’", "'")
    words = core.norm(low).split()
    if not words:
        return False
    if words[0] in ("ya", "yes"):
        return False
    return bool(_NEGATIONS & set(words)) or bool(re.search(r"n't\b", low))


# ------------------------------------------------------------------ angka & rentang
_DUR_UNITS = {
    "year": 12.0, "years": 12.0, "yr": 12.0, "yrs": 12.0, "tahun": 12.0, "thn": 12.0,
    "month": 1.0, "months": 1.0, "bulan": 1.0, "bln": 1.0,
    "week": 0.25, "weeks": 0.25, "minggu": 0.25,
    "day": 1 / 30, "days": 1 / 30, "hari": 1 / 30,
}
_UNIT = "|".join(sorted(_DUR_UNITS, key=len, reverse=True))
_NUM = r"\d+(?:[.,]\d+)?"
_DUR_RANGE = re.compile(rf"({_NUM})\s*({_UNIT})?\s*(?:-|–|—|to|sampai|hingga|s/d)\s*({_NUM})\s*\+?\s*({_UNIT})?\b")
_DUR_ONE = re.compile(rf"({_NUM})\s*\+?\s*({_UNIT})?\b")
_DUR_WANT = re.compile(rf"({_NUM})\s*({_UNIT})", re.I)
_LESS = re.compile(r"less than|fewer than|under\b|below|up to|kurang dari|di ?bawah|maksimal|maks\b|<")
_MORE = re.compile(r"more than|over\b|above|at least|or more|and above|lebih dari|di ?atas|"
                   r"minimal|minimum|atau lebih|ke atas|>|≥|\d\s*(?:\w+\s*)?\+")
_MORE_STRICT = re.compile(r"more than|over\b|above|lebih dari|di ?atas|>(?!=)")
_INF = float("inf")


def _f(num: str) -> float:
    return float(num.replace(",", "."))


def _with_qualifier(low: float, high: float, text: str) -> tuple[float, float, bool]:
    """Terapkan 'kurang dari'/'lebih dari' → (low, high, low_eksklusif)."""
    if low == high:
        if _LESS.search(text):
            return 0.0, high, False
        if _MORE.search(text):
            return low, _INF, bool(_MORE_STRICT.search(text))
    return low, high, False


def _duration(option: str, default_unit: str) -> tuple[float, float, bool] | None:
    """Rentang lama waktu dalam bulan, atau None kalau bukan lama waktu."""
    t = _flat(option)
    m = _DUR_RANGE.search(t)
    if m:
        u2 = m.group(4) or m.group(2)
        u1 = m.group(2) or m.group(4)
        nums = (_f(m.group(1)), _f(m.group(3)))
    else:
        m = _DUR_ONE.search(t)
        if not m:
            return None
        u1 = u2 = m.group(2)
        nums = (_f(m.group(1)),) * 2
    if not u1:
        # tanpa satuan hanya diterima kalau opsinya memang cuma angka ("3", "3-5", "5+")
        if re.search(r"[a-z]", _MORE.sub("", _LESS.sub("", t)).replace("to", "")):
            return None
        u1 = u2 = default_unit
    low, high = nums[0] * _DUR_UNITS[u1], nums[1] * _DUR_UNITS[u2]
    return _with_qualifier(low, high, t) if low <= high else None


def _money(option: str) -> tuple[float, float, bool] | None:
    rng = core.parse_salary_idr(option)
    return _with_qualifier(float(rng[0]), float(rng[1]), _flat(option)) if rng else None


def _best_range(options: list[str], value: float, parse) -> str | None:
    """Opsi yang memuat `value`: angka persis > rentang yang memuat > batas atas rentang."""
    best, best_rank = None, 99
    for o in options:
        rng = parse(o)
        if rng is None:
            continue
        low, high, strict = rng
        if low == high == value:
            rank = 0
        elif low <= value < high and not (strict and value == low):
            rank = 1 if high != _INF else 2
        elif value == high and low != 0:
            rank = 3
        else:
            continue
        if rank < best_rank:
            best, best_rank = o, rank
    return best


def is_money(text: str) -> bool:
    return bool(core._UNIT_RE.search(text or "") or re.search(r"\b(rp|idr)\b", text or "", re.I))


def pick_option(options: list[str], want: str) -> str | None:
    """Cocokkan satu jawaban ke opsi. None = tidak ada yang cocok dengan aman."""
    w = _flat(want)
    if not w:
        return None
    options = [o for o in options if _flat(o)]
    for o in options:
        if _flat(o) == w:
            return o

    m = _DUR_WANT.fullmatch(w)
    if m:
        unit = m.group(2)
        return _best_range(options, _f(m.group(1)) * _DUR_UNITS[unit],
                           lambda o: _duration(o, unit))
    if is_money(w):
        digits = core.salary_digits(w)
        return _best_range(options, float(digits), _money) if digits else None
    if re.fullmatch(r"[\d.,]+", w):
        same = [o for o in options if core.salary_digits(o) == core.salary_digits(w)
                and len(re.findall(r"\d+(?:[.,]\d+)*", o)) == 1
                and not _LESS.search(_flat(o)) and not _MORE.search(_flat(o))]
        return same[0] if len(same) == 1 else None

    negative = w in _NO or is_negative(w)
    hits = [o for o in options if core.phrase_in(w, o) and is_negative(o) == negative]
    # "Ya, penuh waktu" vs "Ya, paruh waktu": jawaban Ya/Tidak saja tidak cukup untuk memilih
    if len(hits) > 1 and (w in _YES or w in _NO):
        return None
    return hits[0] if hits else None


def choose_option(options: list[str], want: str) -> str | None:
    """pick_option untuk jawaban + padanannya; kecocokan persis selalu didahulukan."""
    cands = answer_candidates(want)
    for c in cands:
        for o in options:
            if _flat(o) == _flat(c) and _flat(c):
                return o
    for c in cands:
        hit = pick_option(options, c)
        if hit:
            return hit
    return None


# ------------------------------------------------------------------ checkbox
def choose_checkboxes(options: list[str], want: str, known_terms: list[str]) -> list[str]:
    """Opsi yang boleh dicentang. Jawaban 'Yes' TIDAK berarti centang semuanya:
    hanya opsi yang memang ada di skill/peran profile.yaml."""
    options = [o for o in options if _flat(o)]
    w = _flat(want)
    if w in _NO:
        return [o for o in options if is_negative(o)][:1]
    if w not in _YES:
        hit = choose_option(options, want)
        return [hit] if hit else []
    if len(options) == 1:                       # persetujuan tunggal ("Saya setuju")
        return [] if is_negative(options[0]) else options
    exact = [o for o in options if _flat(o) in _YES]
    if exact:
        return exact[:1]
    return [o for o in options if not is_negative(o) and mentions_known_term(o, known_terms)]


def mentions_known_term(text: str, known_terms) -> bool:
    import score
    return any(score.term_in(t, text) for t in known_terms or [])


# ------------------------------------------------------------------ pengalaman per skill
_GENERIC_EXPERIENCE = set(
    "how many much year years yr yrs month months of experience experiences do does did you your have had "
    "has with in as a an the and or for at to on is are what total totally overall work working worked "
    "professional relevant related similar this that role position job field area industry s "
    "please enter number state indicate currently "
    "berapa tahun bulan lama lamanya pengalaman kerja bekerja kerjamu kamu anda miliki memiliki punya yang di "
    "bidang dalam dengan sebagai untuk ini itu posisi peran pekerjaan serupa relevan total jumlah apa "
    "sudah telah sebutkan".split()
)


_GENERIC_SKILL = _GENERIC_EXPERIENCE | set(
    "any prior previous using use used software tool tools familiar knowledge skill skills able can know "
    "apakah ada pernah memakai menggunakan pakai menguasai keahlian kemampuan aplikasi bisa mampu dapat".split()
)


def skill_claim(question: str, known_terms) -> bool:
    """"Punya pengalaman X?" boleh dijawab Ya: seluruh topiknya ada di profile.yaml.

    Sisa kata sekecil apa pun ("expert", "5 tahun", skill lain) berarti pertanyaannya
    lebih dari sekadar X, jadi tidak diklaim.
    """
    import score
    rest = f" {core.norm(question)} "
    known = sorted((core.norm(v) for t in known_terms or [] for v in score.term_variants(str(t))),
                   key=len, reverse=True)
    found = False
    for term in filter(None, known):
        if f" {term} " in rest:
            rest, found = rest.replace(f" {term} ", " "), True
    return found and all(w in _GENERIC_SKILL for w in rest.split())


def experience_answer(question: str, screen: dict) -> str:
    """Lama pengalaman untuk pertanyaan ini; '' kalau skill-nya tidak dikenal.

    Urutan: `skill_years` di screening.yaml → pertanyaan umum / skill & peran yang
    tercantum di profile.yaml memakai `years_experience_text` → selain itu kosong.
    """
    total = str(screen.get("years_experience_text", "") or "")
    for skill, years in (screen.get("skill_years") or {}).items():
        if core.phrase_in(str(skill), question):
            y = str(years).strip()
            return f"{y} years" if re.fullmatch(_NUM, y) else y
    if "known_terms" not in screen:
        return total
    topic = [w for w in core.norm(question).split()
             if w not in _GENERIC_EXPERIENCE and not re.fullmatch(r"\d+\+?", w)]
    if not topic or mentions_known_term(question, screen["known_terms"]):
        return total
    return ""


# ------------------------------------------------------------------ kolom teks
_MONEY_LABEL = re.compile(r"\b(salary|gaji|idr|rp|pay|compensation|penghasilan|upah|kompensasi)\b", re.I)
_FOREIGN_LABEL = re.compile(r"\b(sgd|usd|eur|gbp|aud|myr|dollars?)\b|[$€£]", re.I)
_COUNT_LABEL = re.compile(r"\b(how many|number of|berapa (tahun|lama|bulan|banyak)|jumlah)\b", re.I)
_UNIT_LABEL = re.compile(r"\b(?:in|dalam)\s+(days|weeks|months|years|hari|minggu|bulan|tahun)\b|"
                         r"\((days|weeks|months|years|hari|minggu|bulan|tahun)\)|"
                         r"\b(?:how many|berapa)\s+(days|weeks|months|years|hari|minggu|bulan|tahun)\b", re.I)


def text_answer(label: str, want: str, numeric: bool = False) -> str | None:
    """Bentuk jawaban untuk kolom teks pendek; None kalau tidak bisa diisi dengan benar.

    Kolom jumlah tahun/gaji di LinkedIn hanya menerima angka ("2", bukan "2 years").
    """
    want = (want or "").strip()
    if not want:
        return None
    if _MONEY_LABEL.search(label) and (is_money(want) or re.fullmatch(r"[\d.,]+", want)):
        if _FOREIGN_LABEL.search(label):
            return None                       # jawaban rupiah untuk kolom mata uang asing
        return core.salary_digits(want) or None
    unit = _UNIT_LABEL.search(label)
    if not (numeric or unit or _COUNT_LABEL.search(label)):
        return want
    if re.fullmatch(_NUM, want):
        return want
    m = _DUR_WANT.fullmatch(want)
    if not m:
        return None
    asked = next((g for g in unit.groups() if g), "").lower() if unit else m.group(2).lower()
    value = _f(m.group(1)) * _DUR_UNITS[m.group(2).lower()] / _DUR_UNITS[asked]
    return str(round(value)) if abs(value - round(value)) < 0.01 else None
