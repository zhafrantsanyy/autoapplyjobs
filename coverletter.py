#!/usr/bin/env python3
"""Generate cover letter per lowongan dari CV yang dipilih (cv_id).

Bawaan tanpa AI: ambil bullet CV yang paling relevan (overlap keyword + ada angka metrik),
susun jadi surat 3 paragraf. Bahasa bisa diatur di profile.yaml
(`cover_letter_language: id | en`, default id) atau lewat `--lang`.

Kalau "Tulis surat lamaran" diaktifkan di Pengaturan > AI, lowongan teratas ditulis AI
(lihat ai.py); yang gagal atau tidak lolos pemeriksaan tetap memakai susunan di atas.

Hasil disimpan ke out/coverletters/ dan tabel applications.

    .venv/bin/python coverletter.py --top 5
    .venv/bin/python coverletter.py --job jobstreet:96204509 --lang en
"""
from __future__ import annotations

import argparse
import re

import ai
import core

HERE = core.HERE
DB = core.DB
OUT = core.COVERLETTER_DIR
PROFILE = HERE / "profile.yaml"

STOP = set(
    "dan atau yang untuk dengan pada dari ke di the and for with our your you we are will "
    "a an of to in on as is be this that role team work pengalaman experience experiences "
    "skill skills ability able strong good plus etc memiliki mampu baik sebagai serta juga "
    "akan bisa dapat adalah ini itu anda kamu kami kita dalam harus dapat serta tentang "
    "lebih oleh sebagai secara serta minimum maksimum tahun bulan".split()
)


def norm(s: str) -> str:
    return core.norm(s)


def keywords(text: str, limit: int = 12) -> list[str]:
    low = norm(text)
    counts: dict[str, int] = {}
    for w in low.split():
        if len(w) < 2 or w in STOP:
            continue
        counts[w] = counts.get(w, 0) + 1
    return [w for w, _ in sorted(counts.items(), key=lambda kv: -kv[1])[:limit]]


_MONTHS = (
    r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|januari|februari|maret|april|mei|"
    r"juni|juli|agustus|september|oktober|november|desember)"
)
DATE_RE = re.compile(
    r"^" + _MONTHS + r"\.?\s+\d{4}"
    r"|^\d{1,2}[/-]\d{4}"
    r"|^\(?\d{4}\)?\s*(?:[-–—]|\bto\b)\s*\(?(\d{4}|present|now|current|sekarang|saat ini)\)?"
    r"|\b(present|sekarang|saat ini|current)\b$",
    re.I,
)
METRIC_RE = re.compile(
    r"\d+([.,]\d+)?\s*(%|x\b|IDR|USD|Rp\.?|k\b|jt\b|juta|ribu|rb\b|million|m\b|\+)", re.I
)


def bullets(cv_text: str) -> list[str]:
    """Pecah CV jadi 'achievement blocks'.

    Menangani dua format: bullet bertanda • dan paragraf yang kepotong PDF
    (baris disambung sampai tanda baca akhir kalimat).
    """
    lines = [ln.strip() for ln in (cv_text or "").splitlines() if ln.strip()]
    blocks: list[str] = []
    cur = ""

    for line in lines:
        if re.match(r"^[•\-\u2022*●]", line):
            if cur:
                blocks.append(cur)
            cur = re.sub(r"^[•\-\u2022*●]\s*", "", line)
            continue

        is_date = bool(DATE_RE.match(line))
        is_header = line.isupper() or (line.count("|") == 1 and len(line) < 70)
        if is_date or is_header:
            if cur:
                blocks.append(cur)
                cur = ""
            continue
        if not cur and len(line) < 25:
            continue

        cur = (cur + " " + line).strip() if cur else line
        if cur.endswith((".", "!", "?", ";", ":")) and len(cur) > 55:
            blocks.append(cur)
            cur = ""
    if cur:
        blocks.append(cur)

    out: list[str] = []
    for b in blocks:
        b = re.sub(r"\s+", " ", b).strip()
        b = re.sub(r"([A-Za-z])-\s+([a-z])", r"\1-\2", b)   # "YMYL- compliant" → "YMYL-compliant"
        b = re.sub(r"[\s,;:|\-–]+$", "", b)
        if len(b) < 60:
            continue
        if b.count("|") >= 2:      # daftar skill, bukan pencapaian
            continue
        if " | " in b and len(b) < 95 and not b.endswith("."):   # baris judul posisi
            continue
        if len(b) > 240:
            b = b[:237].rsplit(" ", 1)[0] + "…"
        out.append(b)
    return out


def relevant(cv_text: str, job_text: str, n: int = 3) -> list[str]:
    jk = set(keywords(job_text, 20))
    scored: list[tuple[int, int, str]] = []
    for b in bullets(cv_text):
        bk = set(norm(b).split())
        overlap = len(bk & jk)
        metric = len(METRIC_RE.findall(b))
        scored.append((overlap * 2 + metric, metric, b))
    scored.sort(key=lambda x: -x[0])

    picked: list[str] = []
    for _score, _metric, b in scored:
        if _score <= 0:
            continue
        if any(b[:60] in p for p in picked):
            continue
        picked.append(b)
        if len(picked) >= n:
            break

    # fallback 1: bullet dengan metrik terbanyak (deskripsi lowongan minim keyword)
    if len(picked) < n:
        for _score, metric, b in sorted(scored, key=lambda x: (-x[1], -x[0])):
            if metric <= 0 or any(b[:60] in p for p in picked):
                continue
            picked.append(b)
            if len(picked) >= n:
                break
    # fallback 2: bullet dengan overlap tertinggi walau tanpa angka metrik
    if len(picked) < n:
        for _score, _metric, b in sorted(scored, key=lambda x: -x[0]):
            if _score <= 0 or any(b[:60] in p for p in picked):
                continue
            picked.append(b)
            if len(picked) >= n:
                break
    return picked


def resolve_language(profile: dict, lang: str | None = None) -> str:
    val = lang if lang else ((profile or {}).get("cover_letter_language") or "id")
    return "en" if str(val).strip().lower().startswith("en") else "id"


def _bullet_line(text: str) -> str:
    text = text.rstrip(".")
    return f"- {text}" if text.endswith("…") else f"- {text}."


def _compose_id(profile: dict, job: dict, cv_label: str, picks: list[str]) -> str:
    title = job.get("title") or "posisi ini"
    company = job.get("company") or "perusahaan Anda"
    who = str(profile.get("nama") or "").strip()
    who_header = who or "Saya"
    who_sentence = f"Saya {who}" if who else "Saya"
    years_raw = profile.get("tahun_pengalaman")
    years = str(years_raw).strip() if years_raw not in (None, "") else ""
    if years == "0":
        intro = f"{who_sentence} ingin memulai karier di bidang {cv_label}."
    else:
        intro = (f"{who_sentence}, dengan pengalaman " + (f"sekitar {years} tahun " if years else "")
                 + f"di bidang {cv_label}.")
    lines = [
        f"Perihal: Lamaran {title} - {who_header}",
        "",
        f"Kepada Tim Rekrutmen {company},",
        "",
        f"{intro} Saya ingin melamar posisi {title} di {company}."
        + (" Beberapa hal dari CV saya yang relevan:" if picks else ""),
        "",
    ]
    lines += [_bullet_line(p) for p in picks]
    lines += [
        "",
        "Detail lengkapnya ada di CV saya. Saya senang bila ada kesempatan wawancara untuk "
        "membahas bagaimana saya bisa membantu tim Anda.",
        "",
        "Terima kasih atas waktu dan pertimbangannya.",
        "",
        str(profile.get("nama") or ""),
        str(profile.get("email") or ""),
        str(profile.get("telepon") or ""),
    ]
    return "\n".join(lines)


def _compose_en(profile: dict, job: dict, cv_label: str, picks: list[str]) -> str:
    title = job.get("title") or "this role"
    company = job.get("company") or "your company"
    who = str(profile.get("nama") or "").strip()
    years_raw = profile.get("tahun_pengalaman")
    years = str(years_raw).strip() if years_raw not in (None, "") else ""
    intro = (f"I am {who}, " if who else "")
    if years == "0":
        intro += f"looking to start my career in {cv_label}."
    else:
        intro += (f"with about {years} years of experience in {cv_label}." if years
                  else f"with experience in {cv_label}.")
    intro = intro[0].upper() + intro[1:]
    lines = [
        f"Subject: Application for {title} - {who or 'Candidate'}",
        "",
        f"Dear {company} Hiring Team,",
        "",
        f"{intro} I would like to apply for the {title} role at {company}."
        + (" Some relevant points from my resume:" if picks else ""),
        "",
    ]
    lines += [_bullet_line(p) for p in picks]
    lines += [
        "",
        "My resume has the full details. I would welcome an interview to discuss how I can "
        "support your team.",
        "",
        "Thank you for your time and consideration.",
        "",
        "Sincerely,",
        str(profile.get("nama") or ""),
        str(profile.get("email") or ""),
        str(profile.get("telepon") or ""),
    ]
    return "\n".join(lines)


def compose(profile: dict, job: dict, cv_label: str, picks: list[str],
            lang: str | None = None) -> str:
    if resolve_language(profile or {}, lang) == "en":
        return _compose_en(profile or {}, job or {}, cv_label, picks)
    return _compose_id(profile or {}, job or {}, cv_label, picks)


def compose_ai(profile: dict, job: dict, paragraphs: list[str], lang: str) -> str:
    """Bungkus isi surat dari AI dengan perihal, salam, dan kontak (tidak pernah dikirim ke AI)."""
    title, who = job.get("title") or "", str(profile.get("nama") or "").strip()
    company = job.get("company") or ""
    if lang == "en":
        head = [f"Subject: Application for {title} - {who}", "", f"Dear {company} Hiring Team,".replace("  ", " ")]
        tail = ["Thank you for your time and consideration.", "", "Sincerely,"]
    else:
        head = [f"Perihal: Lamaran {title} - {who}", "", f"Kepada Tim Rekrutmen {company}".rstrip() + ","]
        tail = ["Terima kasih atas waktu dan pertimbangannya.", "", "Hormat saya,"]
    body = [line for p in paragraphs for line in ("", p)]
    return "\n".join([*head, *body, "", *tail, who, str(profile.get("email") or ""),
                      str(profile.get("telepon") or "")])


_AI_MARK = re.compile(r"^- AI: (\w+)$", re.M)


class AiWriter:
    """Surat dari AI untuk satu kali jalan: berhenti sendiri kalau jatah habis atau key bermasalah."""

    def __init__(self, conn, cfg: dict):
        self.opt = ai.options(cfg)
        self.on = self.opt["letters"]
        self.min_score = core.min_score(cfg)
        self.left = ai.remaining(conn, "letter", self.opt["daily_limit"]) if self.on else 0

    def write(self, conn, profile: dict, job: dict, cv_text: str, lang: str) -> str | None:
        if not self.on or self.left <= 0 or not job.get("description") \
                or (job.get("score") or 0) < self.min_score:
            return None
        self.left -= 1
        try:
            return compose_ai(profile, job, ai.letter(conn, self.opt, profile, cv_text, job, lang), lang)
        except ai.AiError as exc:
            print(f"    {exc}. Memakai surat template.")
            self.on = not exc.fatal
            return None


def generate(conn, profile: dict, r, lang: str | None = None, writer: AiWriter | None = None):
    """Buat & simpan surat untuk satu lowongan. Return path file, atau None (alasan dicetak)."""
    cv_key = r["cv_id"]
    if not cv_key:
        print(f"  - skip {(r['title'] or '')[:40]}: belum ada CV terpilih")
        return None
    row = conn.execute("SELECT text,label FROM cvs WHERE cv_key=?", (cv_key,)).fetchone()
    if not row:
        print(f"  - skip {(r['title'] or '')[:40]}: CV {cv_key} tidak ada di index")
        return None
    safe_jid = re.sub(r"[^\w.-]+", "_", str(r["job_id"]))
    OUT.mkdir(parents=True, exist_ok=True)
    fn = OUT / f"{r['portal']}-{safe_jid}.md"

    job, cv_text, language = dict(r), row["text"] or "", resolve_language(profile, lang)
    mark, body = "", None
    if writer is not None and writer.opt["letters"]:
        key = ai.letter_key(profile, cv_text, job, language)
        old = _AI_MARK.search(fn.read_text(encoding="utf-8").split("\n---\n", 1)[0]) if fn.exists() else None
        if old and old.group(1) == key:
            return fn                  # sudah ditulis AI dan tidak ada yang berubah
        body = writer.write(conn, profile, job, cv_text, language)
        mark = f"- AI: {key}\n" if body else ""
    how = "ditulis AI"
    if body is None:
        job_text = f"{r['title'] or ''} {r['description'] or ''} {r['snippet'] or ''}"
        picks = relevant(cv_text, job_text, 3)
        body = compose(profile, job, row["label"] or cv_key, picks, lang=language)
        how = f"{len(picks)} bullet"
    fn.write_text(
        f"# {r['title']} — {r['company']}\n\n"
        f"- Portal: {r['portal']}\n- URL: {r['url']}\n- Skor: {r['score']}\n"
        f"- CV: {cv_key}\n- Dibuat: {core.now_iso()}\n{mark}\n"
        f"---\n\n{body}\n",
        encoding="utf-8",
    )
    core.harden_file(fn)
    core.record_application(conn, r["portal"], r["job_id"], cv_key, str(fn), "draft", "")
    print(f"  + {(r['title'] or '')[:44]} → {fn.name} ({how})")
    return fn


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--job", help="portal:job_id")
    ap.add_argument("--lang", choices=["id", "en"], help="override bahasa surat")
    args = ap.parse_args()

    profile = core.load_profile()
    conn = core.connect()

    if args.job:
        portal, sep, jid = args.job.partition(":")
        if not sep or not jid:
            print("--job harus berbentuk portal:job_id")
            return 2
        rows = conn.execute(
            "SELECT * FROM jobs WHERE portal=? AND job_id=?", (portal, jid)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE status='scored' AND cv_id IS NOT NULL"
            " ORDER BY score DESC",
        ).fetchall()
        # lowongan yang sudah diproses tidak boleh menghabiskan jatah --top
        rows = [r for r in rows
                if not core.already_processed(conn, r["portal"], r["job_id"])][: args.top]

    if not rows:
        print("Tidak ada lowongan baru yang perlu surat.")
        return 1 if args.job else 0

    writer = AiWriter(conn, core.load_config())
    made = sum(1 for r in rows if generate(conn, profile, r, args.lang, writer) is not None)
    conn.commit()
    print(f"\n{made} cover letter siap di {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
