#!/usr/bin/env python3
"""AutoApply scoring — ranking lowongan terhadap profile.yaml.

Heuristik, tanpa LLM (gratis & cepat). Skor 0-100:
  title match        40  (role target muncul di judul)
  bidang berdekatan  20  (hanya kalau ada skill kamu yang cocok)
  skill match        30  (skill di deskripsi, maks 6 skill dihitung)
  lokasi             15
  fresh (<=14 hari)  10
  penalti seniority -25  (lowongan senior/lead padahal level junior/mid)
  flag scam/red-flag -15 (indikasi lowongan mencurigakan; tidak auto-skip)
  dealbreaker/gaji di bawah minimum/lokasi di luar daftar -> status 'skipped' (skor 0)

Pencocokan memakai batas kata (bukan substring): "intern" tidak membuang
"International", "api" tidak cocok ke "capital".

Pakai:
    python score.py              # skor semua status=new
    python score.py --top 15
    python score.py --rescore    # hitung ulang semua yang sudah scored/skipped
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from datetime import datetime, timezone

import ai
import core

HERE = core.HERE
DB = core.DB
PROFILE = HERE / "profile.yaml"

_INDUSTRIAL = ("instrument", "plc", "maintenance", "mechanical", "electrical", "hvac", "cnc")
# kata jabatan umum: kesamaan di kata ini saja tidak berarti bidangnya sama
_GENERIC_TITLE = set(
    "senior junior mid sr jr staff staf specialist spesialis officer executive eksekutif manager "
    "manajer lead leader head kepala supervisor coordinator koordinator assistant asisten engineer "
    "consultant konsultan associate intern magang and dan of the di for untuk remote full part time".split())

# padanan istilah umum (skill/role) supaya tidak gagal cocok hanya karena beda singkatan
TERM_ALIASES = {
    "js": ("javascript",),
    "javascript": ("js",),
    "ml": ("machine learning",),
    "machine learning": ("ml",),
    "k8s": ("kubernetes",),
    "kubernetes": ("k8s",),
    "powerbi": ("power bi",),
    "power bi": ("powerbi",),
    "adwords": ("google ads",),
    "google ads": ("adwords",),
    "ga4": ("google analytics",),
    "google analytics": ("ga4",),
    "seo": ("search engine optimization",),
    "search engine optimization": ("seo",),
    "gcp": ("google cloud",),
    "google cloud": ("gcp",),
    "aws": ("amazon web services",),
    "amazon web services": ("aws",),
    "sql": ("mysql", "postgresql", "mariadb", "sql server"),
    "api": ("rest api",),
}

# red flags lowongan mencurigakan (dinilai sebagai penalti + alasan, bukan auto-skip)
_SCAM_PATTERNS = [
    re.compile(r"biaya\s+(administrasi|pendaftaran|registrasi|pelatihan|seragam|medical)", re.I),
    re.compile(r"\b(deposit|uang jaminan|wajib bayar|pay to apply|registration fee|"
               r"training fee|security deposit)\b", re.I),
    re.compile(r"transfer ke rekening pribadi", re.I),
    re.compile(r"(kirim|foto|selfie)[^.]{0,30}\bktp\b", re.I),
    re.compile(r"\b(kode otp|foto atm)\b", re.I),
    re.compile(r"\b(slot terbatas|tanpa wawancara|langsung diterima|langsung kerja)\b", re.I),
]


def load_profile() -> dict:
    return core.load_profile()


def norm(s: str) -> str:
    return core.norm(s)


def term_variants(term: str) -> list[str]:
    t = (term or "").strip()
    if not t:
        return []
    variants = [t, *TERM_ALIASES.get(t.lower(), ())]
    # bentuk jamak sederhana untuk singkatan pendek: api -> apis
    if len(t) >= 3 and " " not in t and not t.endswith("s"):
        variants.append(t + "s")
    return variants


def term_in(term: str, text: str) -> bool:
    """Cocokkan istilah + sinonimnya dengan batas kata."""
    if not text:
        return False
    return any(core.phrase_in(v, text) for v in term_variants(term))


def _canonical_term(term: str) -> str:
    t = (term or "").strip().lower()
    group = [t, *(a.lower() for a in TERM_ALIASES.get(t, ()))]
    return sorted(group)[0]


def dealbreaker_hit(title: str, profile: dict) -> str | None:
    """Kata dealbreaker di JUDUL lowongan (batas kata + varian) → kata yang cocok, atau None."""
    title = title or ""
    for bad in profile.get("dealbreaker") or []:
        if core.phrase_any_in(bad, title):
            return str(bad)
    return None


def job_text(job: dict) -> str:
    """Teks lowongan untuk matching skill: deskripsi lengkap diutamakan."""
    parts = [job.get("title") or "", job.get("description") or "", job.get("snippet") or ""]
    return " ".join(str(p) for p in parts if p)


def related_title(title: str, roles: list[str]) -> bool:
    """Judul berbagi kata bidang dengan salah satu posisi yang dicari (mis. "marketing")."""
    words = {w for r in roles for w in norm(r).split()} - _GENERIC_TITLE
    return any(core.phrase_in(w, title) for w in words)


def _wants_industrial(p: dict) -> bool:
    terms = [str(t) for key in ("target_roles", "skills") for t in p.get(key) or []]
    return any(core.phrase_in(w, t) for w in _INDUSTRIAL for t in terms)


def scam_flags(text: str) -> list[str]:
    """Daftar frasa red-flag scam/penipuan yang ditemukan di teks lowongan."""
    t = text or ""
    hits: list[str] = []
    for pat in _SCAM_PATTERNS:
        m = pat.search(t)
        if m and m.group(0).lower() not in hits:
            hits.append(m.group(0).lower())
    return hits


def _salary_min(profile: dict) -> int:
    for key in ("salary_min_idr", "gaji_minimum"):
        raw = profile.get(key)
        if raw not in (None, ""):
            try:
                return max(0, int(float(raw)))
            except (TypeError, ValueError):
                return 0
    return 0


_MIN_PLAUSIBLE_SALARY = 100_000      # di bawah ini pasti bukan gaji bulanan rupiah
_AMOUNT = r"(?:(?:rp|idr)\.?\s*)?\d+(?:[.,]\d+)*\s*(?:jt|juta|million|rb|ribu)?(?![a-z\d])"
_SALARY_MENTION = re.compile(
    r"\b(?:gaji|salary|upah|kompensasi|remunerasi)\b[^\d\n.;•|]{0,30}?"
    rf"({_AMOUNT}(?:\s*(?:-|–|—|sampai|hingga|s/d|to)\s*{_AMOUNT})?(?:\s*(?:/|per)\s*(?:tahun|thn|year|annum))?)",
    re.I,
)
_NOT_MONTHLY = re.compile(r"\s*(?:/|per)\s*(?:hari|jam|minggu|day|hour|week)\b", re.I)


def _job_salary_range(job: dict) -> tuple[int, int] | None:
    """Ambil rentang gaji dari field salary; kalau kosong, cari baris bergaji di deskripsi."""
    rng = core.parse_salary_idr(job.get("salary") or "")
    if rng is not None and rng[1] >= _MIN_PLAUSIBLE_SALARY:
        return rng
    # deskripsi sering tanpa baris baru, jadi hanya baca angka uang tepat SETELAH kata gaji
    # ("2 orang staf ... gaji kompetitif" bukan gaji 2 rupiah)
    text = " ".join(str(job.get(k) or "") for k in ("description", "snippet"))
    for m in _SALARY_MENTION.finditer(text):
        if _NOT_MONTHLY.match(text, m.end()):
            continue
        rng = core.parse_salary_idr(m.group(1))
        if rng is not None and rng[1] >= _MIN_PLAUSIBLE_SALARY:
            return rng
    return None


def _remote_ok(job: dict, body: str) -> bool:
    for key in ("location", "title"):
        if core.phrase_in("remote", job.get(key) or ""):
            return True
    if re.search(r"\b(not remote|no remote|onsite only|on-site only|tidak remote)\b", body):
        return False
    return bool(re.search(r"\b(fully remote|remote work|remote-first|work from home|wfh|"
                          r"remote position|remote role)\b", body))


def _location_ok(location: str, wanted: list[str]) -> bool:
    """Lokasi lowongan termasuk `lokasi_diterima`?

    'indonesia' di samping nama kota hanya berarti lowongan yang lokasinya ditulis
    "Indonesia" saja; kalau itu satu-satunya isi daftar, semua kota diterima.
    """
    loc = norm(location)
    cities = [w for w in wanted if norm(w) not in ("indonesia", "remote")]
    if any(core.phrase_in(w, loc) for w in cities):
        return True
    if core.phrase_in("jabodetabek", loc) and any(norm(w) in _JABODETABEK for w in cities):
        return True
    if any(norm(w) == "indonesia" for w in wanted):
        return loc == "indonesia" or not cities
    return False


_JABODETABEK = ("jakarta", "bogor", "depok", "tangerang", "bekasi")


_WORK_MODE_PATTERNS = {
    "remote": re.compile(
        r"\b(fully remote|remote work|remote-first|work from home|wfh|remote position|remote role|100%\s*remote|"
        r"remote(?!\s+(?:sensing|control|monitoring|area|site)))\b",
        re.I,
    ),
    "hybrid": re.compile(r"\b(hybrid|hibrida|wfo\s*/\s*wfh|wfh\s*/\s*wfo)\b", re.I),
    "onsite": re.compile(
        r"\b(on-?site|onsite|work from office|wfo|di kantor|onsite only|on-site only|not remote|no remote)\b",
        re.I,
    ),
}

_EMP_TYPE_PATTERNS = {
    "full-time": re.compile(r"\b(full[\s-]*time|penuh\s*waktu|permanent|karyawan\s*tetap)\b", re.I),
    # "Contract Manager" dan "manajemen kontrak" adalah bidang kerja, bukan tipe kerja
    "contract": re.compile(
        r"(?<!legal )(?<!smart )(?<!manajemen )(?<!administrasi )"
        r"\b(contract(?!s?\s+(?:manage|admin|special|officer|negotiat|analy|engineer|law|legal|review|draft|"
        r"staff|coordinat|executive|compliance|market|farming|manufactur))|kontrak(?!\s+(?:kerja\s*sama|legal|hukum))|"
        r"pkwt|fixed[\s-]*term|project[\s-]*based)\b", re.I),
    "part-time": re.compile(r"\b(part[\s-]*time|paruh\s*waktu)\b", re.I),
    "internship": re.compile(r"\b(intern|internship|magang)\b", re.I),
    "freelance": re.compile(r"\b(freelance|freelancer|lepas)\b", re.I),
}


def detect_work_mode(job: dict) -> str:
    """Deteksi mode kerja lowongan: 'remote', 'hybrid', 'onsite', atau '' bila tidak jelas."""
    head = " ".join(str(job.get(k) or "") for k in ("location", "title", "snippet"))
    full = " ".join(str(job.get(k) or "") for k in ("location", "title", "snippet", "description"))
    if _WORK_MODE_PATTERNS["hybrid"].search(head):
        return "hybrid"
    if re.search(r"\b(not remote|no remote|onsite only|on-site only|tidak remote)\b", full, re.I):
        return "onsite"
    if _WORK_MODE_PATTERNS["remote"].search(head):
        return "remote"
    if _WORK_MODE_PATTERNS["onsite"].search(head):
        return "onsite"
    if _WORK_MODE_PATTERNS["hybrid"].search(full):
        return "hybrid"
    if re.search(r"\b(fully remote|remote work|remote-first|work from home|wfh|remote position|remote role)\b", full, re.I):
        return "remote"
    if _WORK_MODE_PATTERNS["onsite"].search(full):
        return "onsite"
    return ""


def detect_employment_type(job: dict) -> str:
    """Deteksi tipe kerja lowongan: 'full-time', 'contract', 'part-time', 'internship', 'freelance', atau ''."""
    head = " ".join(str(job.get(k) or "") for k in ("title", "snippet"))
    for etype in ("internship", "freelance", "part-time", "contract", "full-time"):
        if _EMP_TYPE_PATTERNS[etype].search(head):
            return etype
    # deskripsi sering menyebut beberapa tipe ("full-time; membimbing intern; negosiasi contract").
    # Hasil ini dipakai untuk membuang lowongan, jadi yang tidak pasti dianggap tidak jelas
    found = [t for t, pat in _EMP_TYPE_PATTERNS.items() if pat.search(str(job.get("description") or ""))]
    return found[0] if len(found) == 1 else ""


def score_job(job: dict, p: dict, now: datetime | None = None) -> tuple[float, str, bool]:
    title_raw = job.get("title") or ""
    title = norm(title_raw)
    body_text = job_text(job)
    body = norm(body_text)
    reasons: list[str] = []
    score = 0.0
    now = now or datetime.now(timezone.utc)

    bad = dealbreaker_hit(title_raw, p)
    if bad:
        return 0.0, f"dealbreaker: {bad}", True

    blocked_comp = core.company_blocked(job.get("company") or "", p)
    if blocked_comp:
        return 0.0, f"perusahaan diblokir: {blocked_comp}", True

    wanted_modes = [str(m).strip().lower() for m in (p.get("work_modes") or []) if str(m).strip()]
    if wanted_modes:
        mode = detect_work_mode(job)
        if mode and mode not in wanted_modes:
            return 0.0, f"mode kerja tidak cocok ({mode})", True

    wanted_types = [str(t).strip().lower() for t in (p.get("employment_types") or []) if str(t).strip()]
    if wanted_types:
        etype = detect_employment_type(job)
        if etype and etype not in wanted_types:
            return 0.0, f"tipe kerja tidak cocok ({etype})", True

    min_salary = _salary_min(p)
    if min_salary > 0:
        rng = _job_salary_range(job)
        if rng is not None and rng[1] < min_salary:
            return 0.0, f"gaji di bawah minimum ({rng[1]:,} < {min_salary:,})", True

    roles = [r for r in (p.get("target_roles") or []) if r]
    hit_roles = [r for r in roles if core.phrase_in(r, title)]
    if hit_roles:
        score += 40
        reasons.append(f"role:{hit_roles[0]}")

    skills = [s for s in (p.get("skills") or []) if s]
    hit_groups: dict[str, str] = {}
    for s in skills:
        if term_in(s, body):
            hit_groups.setdefault(_canonical_term(s), str(s))
    if hit_groups:
        hits = list(hit_groups.values())
        score += min(30, 6 * len(hits))
        if not hit_roles and related_title(title, roles):
            score += 20
            reasons.append("role:adjacent")
        reasons.append("skill:" + "+".join(hits[:4]))

    location = str(job.get("location") or "").strip()
    outside = False
    locs = [str(loc_) for loc_ in (p.get("lokasi_diterima") or []) if loc_]
    if not locs:
        score += 15
        reasons.append("lokasi:bebas")
    elif _location_ok(location, locs) or _remote_ok(job, body):
        score += 15
        reasons.append(f"lokasi:{location[:20]}")
    elif not location:
        reasons.append("lokasi:tidak diketahui")
    else:
        outside = p.get("filter_lokasi", True) is not False
        reasons.append(f"lokasi:luar({location[:16]})")

    posted = str(job.get("posted") or "").strip()
    if posted:
        try:
            d = datetime.fromisoformat(posted.replace("Z", "+00:00"))
            if d.tzinfo is None:
                d = d.replace(tzinfo=timezone.utc)
            age_days = (now.astimezone(timezone.utc).date() - d.astimezone(timezone.utc).date()).days
            if 0 <= age_days <= 14:
                score += 10
                reasons.append("fresh")
        except ValueError:
            pass

    level = (p.get("level") or "").lower()
    if level in ("junior", "mid"):
        t_check = re.sub(r"\b(lead\s+generation|head\s+office)\b", " ", title_raw, flags=re.I)
        if re.search(r"\b(senior|sr|lead|head|principal|director|vp|vice president|"
                     r"chief|svp|evp|avp|cmo|cto|ceo|cfo|coo|manager)\b", t_check, re.I):
            score -= 25
            reasons.append("penalti:seniority")

    # pencari kerja automation software sering dapat lowongan automation industri
    # (PLC/instrumentasi); turunkan, kecuali memang itu bidangnya
    if any(core.phrase_in("automation", r) for r in roles) and not _wants_industrial(p) and any(core.phrase_in(w, title_raw) for w in _INDUSTRIAL):
        score -= 30
        reasons.append("penalti:industrial")

    flags = scam_flags(body_text)
    if flags:
        score -= 15
        reasons.append("flag:" + ",".join(flags[:3]))

    if outside:
        return 0.0, "; ".join(reasons), True
    return max(0.0, min(100.0, score)), "; ".join(reasons), False


def load_cvs(conn: sqlite3.Connection) -> list[dict]:
    """Ambil CV terindeks (kalau ada). Dipakai untuk memilih CV terbaik per lowongan."""
    try:
        rows = conn.execute("SELECT cv_key,label,roles,skills FROM cvs ORDER BY cv_key").fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for r in rows:
        try:
            roles = json.loads(r["roles"] or "[]")
            skills = json.loads(r["skills"] or "[]")
        except (TypeError, ValueError):
            roles, skills = [], []
        if not isinstance(roles, list) or not isinstance(skills, list):
            continue
        out.append({
            "key": r["cv_key"],
            "label": r["label"],
            "roles": [str(x) for x in roles if x],
            "skills": [str(x) for x in skills if x],
        })
    return out


def pick_cv(job: dict, cvs: list[dict]) -> tuple[str | None, str]:
    """Pilih CV dengan overlap tertinggi terhadap judul + deskripsi lowongan."""
    if not cvs:
        return None, ""
    title = job.get("title") or ""
    body = job_text(job)
    best, best_score, best_hits = None, -1, []
    for cv in cvs:
        s = 0
        hits: list[str] = []
        for r in cv["roles"]:
            if term_in(r, title):
                s += 10
                hits.append(r)
        for sk in cv["skills"]:
            if term_in(sk, body):
                s += 2
                hits.append(sk)
        if s > best_score:
            best, best_score, best_hits = cv, s, hits
    if best_score <= 0:
        return None, ""          # tidak ada CV yang benar-benar cocok
    return (best["key"] if best else None), (", ".join(best_hits[:4]) if best_hits else "")


def choose_cv(job: dict, cvs: list[dict], p: dict) -> tuple[str | None, str]:
    """pick_cv, ditambah: kalau CV cuma satu dan judulnya posisi yang dicari, pakai CV itu.

    Deteksi skill dari teks CV tidak mengenal semua profesi, sedangkan lowongan
    tanpa CV terpilih tidak akan pernah dilamar.
    """
    key, hits = pick_cv(job, cvs)
    if key is None and len(cvs) == 1 \
            and any(core.phrase_in(r, job.get("title") or "") for r in p.get("target_roles") or []):
        return cvs[0]["key"], ""
    return key, hits


def cv_texts(conn: sqlite3.Connection) -> dict[str, str]:
    return {r["cv_key"]: r["text"] or "" for r in conn.execute("SELECT cv_key, text FROM cvs ORDER BY cv_key")}


def with_ai(job: dict, s: float, reason: str, key: str) -> tuple[float, str]:
    """Nilai AI menggantikan skor kata kunci, selama dihitung untuk CV, profil, dan iklan yang sama.

    Saringan pasti (lokasi, gaji, dealbreaker) sudah lewat sebelum ini; tanda penipuan tetap memotong skor.
    """
    if job.get("ai_score") is None or job.get("ai_key") != key:
        return s, reason
    final = float(job["ai_score"]) - (15 if scam_flags(job_text(job)) else 0)
    return max(0.0, final), f"AI {job['ai_score']:.0f}: {job.get('ai_reason') or ''} ({reason})"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--rescore", action="store_true")
    args = ap.parse_args()

    p = load_profile()
    cfg = core.load_config()
    conn = core.connect()
    cvs = load_cvs(conn)
    texts = cv_texts(conn) if ai.options(cfg)["review"] else {}
    if cvs:
        print(f"CV terindeks: {len(cvs)} → {', '.join(c['key'] for c in cvs)}")

    where = "status IN ('new','scored','skipped')" if args.rescore else "status='new'"
    rows = conn.execute(f"SELECT * FROM jobs WHERE {where}").fetchall()
    if not rows:
        print("Tidak ada lowongan baru. Jalankan discover.py dulu.")
        return 0

    scored = 0
    for r in rows:
        s, reason, skip = score_job(dict(r), p)
        if not skip:
            # status 'skipped' di sini dihitung ulang setiap --rescore, jadi cooldown yang berakhir terbuka lagi
            why, _ = core.company_skip_reason(
                conn, r["portal"], r["job_id"], r["company"] or "", r["title"] or "", p, cfg)
            if why:
                s, reason, skip = 0.0, why, True
        cv_key, cv_hits = choose_cv(dict(r), cvs, p)
        # kalau sudah ada draft surat lamaran, jangan ganti CV (surat & CV harus sinkron)
        has_draft = conn.execute(
            "SELECT 1 FROM applications WHERE portal=? AND job_id=? AND result='draft' LIMIT 1",
            (r["portal"], r["job_id"]),
        ).fetchone()
        if has_draft and r["cv_id"] in {c["key"] for c in cvs}:
            cv_key = r["cv_id"]
        if cv_hits:
            reason = f"{reason}; cv:{cv_hits}"
        if not skip and cv_key in texts:
            s, reason = with_ai(dict(r), s, reason, ai.review_key(p, texts[cv_key], dict(r)))
        conn.execute(
            "UPDATE jobs SET score=?, reason=?, status=?, cv_id=? WHERE portal=? AND job_id=?",
            (s, reason, "skipped" if skip else "scored", cv_key, r["portal"], r["job_id"]),
        )
        scored += 1
    conn.commit()

    top = conn.execute(
        "SELECT portal,title,company,location,score,url,reason,status,cv_id FROM jobs "
        "WHERE status='scored' ORDER BY score DESC LIMIT ?",
        (args.top,),
    ).fetchall()

    skipped = conn.execute("SELECT COUNT(*) FROM jobs WHERE status='skipped'").fetchone()[0]
    print(f"diskor: {scored} | skipped(dealbreaker/gaji/lokasi): {skipped}")
    print(f"\n=== TOP {len(top)} ===")
    for i, t in enumerate(top, 1):
        cvtag = f" | CV: {t['cv_id']}" if t["cv_id"] else ""
        print(f"{i:2}. [{t['score']:.0f}] {(t['title'] or '')[:48]} — {(t['company'] or '')[:24]} "
              f"({(t['location'] or '')[:18]}){cvtag}")
        print(f"    {(t['reason'] or '')[:110]}")
        print(f"    {t['url'] or ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
