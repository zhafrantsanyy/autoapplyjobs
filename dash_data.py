#!/usr/bin/env python3
"""Query & aksi data untuk dashboard (tanpa HTTP, mudah dites)."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ai
import core
import cv_index
import dash_settings as settings
import email_sync
import followup
import housekeeping
import interview_prep
import jobstreet_apply as jsa
import manual_list
import outcomes
import score
import tailor
import tracker

# hasil yang masih menunggu tindakan pengguna
ACTION_RESULTS = ("queued", "needs_review", "submit_unconfirmed", "external_site")
# hasil yang boleh dicoba ulang atas perintah pengguna. LinkedIn "queued" ikut, karena
# antreannya tidak bisa dikirim lagi begitu tab Review di Chrome tertutup
REQUEUE_RESULTS = {
    "jobstreet": ("needs_review", *core.RETRYABLE_RESULTS),
    "linkedin": ("queued", "needs_review"),
    **{p: ("queued", "needs_review", *core.RETRYABLE_RESULTS) for p in ("glints", "dealls", "kalibrr")},
}
PORTAL_NAMES = {"linkedin": "LinkedIn", "glints": "Glints", "dealls": "Dealls", "kalibrr": "Kalibrr"}
PAGE_SIZE = 50
MIN_MANUAL_SCORE = 58       # lamar manual makan waktu, jadi hanya yang skornya tinggi

# hasil terakhir per lowongan (draft surat bukan lamaran)
_LATEST = (
    "SELECT a.id, a.portal, a.job_id, a.applied_at, a.cv_path, a.result, a.evidence,"
    " j.title, j.company, j.location, j.score, j.status AS job_status, j.url AS job_url,"
    f" {outcomes.STAGE_COLS_SQL}, o.followups, o.followed_at, {outcomes.CRM_COLS_SQL}"
    " FROM applications a"
    " JOIN (SELECT MAX(id) AS id FROM applications WHERE result != 'draft'"
    "       GROUP BY portal, job_id) last ON last.id = a.id"
    " LEFT JOIN jobs j ON j.portal = a.portal AND j.job_id = a.job_id"
    " LEFT JOIN outcomes o ON o.portal = a.portal AND o.job_id = a.job_id"
)
# kabar setelah melamar: aksi tombol → (tahap, pesan)
OUTCOME_ACTIONS = {
    "no_reply": ("", "Dicatat: belum ada kabar"),
    **{k: (k, f"Dicatat: {v.lower()}") for k, v in outcomes.STAGES.items()},
}
FOLLOWUP_ACTIONS = ("followed_up", "undo_followup")


class ActionError(ValueError):
    """Aksi ditolak; pesannya aman ditampilkan ke pengguna."""


def _safe_job_url(row) -> str:
    return tracker.safe_url(manual_list.job_url(row))


def evidence_path(value: str | None) -> Path | None:
    """Path screenshot bukti, hanya kalau benar-benar PNG di dalam folder out/."""
    if not value or not str(value).lower().endswith(".png"):
        return None
    try:
        p = Path(value).resolve()
        if p.is_relative_to(core.OUT.resolve()) and p.is_file():
            return p
    except (OSError, ValueError):
        pass
    return None


def _application(row) -> dict:
    return {
        "id": row["id"], "portal": row["portal"], "job_id": row["job_id"],
        "title": row["title"] or "(tanpa judul)", "company": row["company"] or "",
        "location": row["location"] or "", "score": row["score"], "cv": row["cv_path"] or "",
        "time": tracker.wkt(row["applied_at"]), "result": row["result"],
        "label": tracker.TAMPIL.get(row["result"], row["result"]),
        "url": _safe_job_url(row), "shot": evidence_path(row["evidence"]) is not None,
        "can_requeue": row["result"] in REQUEUE_RESULTS.get(row["portal"], ()),
        "outcome": outcomes.current(row), "followups": row["followups"] or 0,
        "followed": tracker.wkt(row["followed_at"])[:10],
        "notes": row["notes"] or "", "recruiter": row["recruiter"] or "",
        "interview_at_sched": row["interview_at_sched"] or "",
        "salary_offered": row["salary_offered"] or "",
    }


# ------------------------------------------------------------------ setup
_PROFILE_LABELS = {
    "nama": "nama lengkap", "email": "email", "telepon": "nomor telepon", "target_roles": "posisi yang dicari",
    "skills": "skill", "tahun_pengalaman": "tahun pengalaman kerja", "level": "level",
}


def _missing_fields() -> list[str]:
    """Isian yang belum diisi, dengan nama yang sama seperti di formulir."""
    profile, screen = core.load_profile(), core.load_screen()
    out = []
    for key, label in _PROFILE_LABELS.items():
        val = profile.get(key)
        if (key in profile or key in ("nama", "email", "telepon")) \
                and (val in (None, "", []) or core.is_placeholder(val)):
            out.append(f"Profil: {label}")
    values = [screen.get(k) or f"GANTI: {k}" for k in ("expected_salary_text", "qualification_text")]
    if profile.get("tahun_pengalaman") not in (None, ""):
        # dipisah dari Profil hanya kalau di sana sudah terisi
        values.append(screen.get("years_experience_text") or "GANTI: lama pengalaman kerja")
    values += [r.get("value") for r in screen.get("rules") or [] if isinstance(r, dict)]
    for val in values:
        if core.is_placeholder(val):
            out.append("Jawaban lamaran: " + re.sub(r"^GANTI:\s*", "", str(val))[:80])
    return out


def problems() -> list[str]:
    """Masalah konfigurasi yang membuat bot menolak melamar."""
    try:
        details = core.validate_setup_details(core.load_profile(), core.load_screen(), core.load_config())
    except Exception as exc:  # noqa: BLE001
        return [f"File konfigurasi tidak bisa dibaca: {str(exc)[:200]}"]
    out = [m for k, m in details if k != "placeholder"]
    if len(out) < len(details) and os.environ.get("AUTOAPPLY_ALLOW_PLACEHOLDERS") != "1":
        out += _missing_fields() or [m for k, m in details if k == "placeholder"]
    return list(dict.fromkeys(out))


def cv_files(conn) -> list[dict]:
    indexed = {r["cv_key"]: r for r in conn.execute("SELECT cv_key, label, skills, chars FROM cvs")}
    names = [p.name for p in cv_index.cv_files()]
    out = []
    for name in names:
        r = indexed.get(name)
        try:
            skills = json.loads(r["skills"] or "[]") if r else []
        except ValueError:
            skills = []
        out.append({"name": name, "indexed": r is not None, "label": (r["label"] or "") if r else "",
                    "skills": skills})
    return out


def save_cv(name: str, data: bytes, overwrite: bool = False) -> str:
    name = re.split(r"[\\/]", name or "")[-1].strip()
    if not name or name.startswith(".") or re.search(r'[<>:"|?*\x00-\x1f]', name) or len(name) > 150:
        raise ActionError("Nama file tidak valid")
    if Path(name).suffix.lower() not in cv_index.CV_SUFFIXES or name.lower() == "readme.txt":
        raise ActionError("Format CV harus PDF, DOCX, TXT, atau MD")
    if not data:
        raise ActionError("File kosong")
    core.CV_DIR.mkdir(parents=True, exist_ok=True)
    path = core.CV_DIR / name
    if path.exists() and not overwrite:
        raise ActionError(f"{name} sudah ada")
    tmp = path.with_name(f".{name}.tmp")
    tmp.write_bytes(data)
    core.harden_file(tmp)
    os.replace(tmp, path)
    return name


# ------------------------------------------------------------------ ringkasan
def daily_submitted(conn, days: int = 14, now: datetime | None = None) -> list[dict]:
    today = (now or datetime.now(timezone.utc)).astimezone(tracker.WIB).date()
    counts = {(today - timedelta(days=i)).isoformat(): 0 for i in range(days - 1, -1, -1)}
    for (applied,) in conn.execute("SELECT applied_at FROM applications WHERE result='submitted'"):
        day = tracker.wkt(applied)[:10]
        if day in counts:
            counts[day] += 1
    return [{"day": d, "n": n} for d, n in counts.items()]


def load_or_empty(fn) -> dict:
    """Isi YAML, atau {} kalau filenya rusak (dilaporkan lewat problems())."""
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return {}


def overview(conn) -> dict:
    cfg = load_or_empty(core.load_config)
    min_score = core.min_score(cfg)
    one = lambda sql, *a: conn.execute(sql, a).fetchone()[0]  # noqa: E731
    ready = sum(not core.already_processed(conn, "jobstreet", r["job_id"]) for r in conn.execute(
        "SELECT job_id FROM jobs WHERE portal='jobstreet' AND status='scored' AND cv_id IS NOT NULL"
        " AND score >= ?", (min_score,)).fetchall())
    cap, used = core.daily_cap(cfg), core.submitted_last_24h(conn)
    cvs = cv_files(conn)
    return {
        "problems": problems(),
        "cv_total": len(cvs), "cv_indexed": sum(c["indexed"] for c in cvs),
        "quota": {"cap": cap, "used": used, "remaining": max(0, cap - used)},
        "jobs_total": one("SELECT COUNT(*) FROM jobs"),
        "jobs_matched": one("SELECT COUNT(*) FROM jobs WHERE status IN ('scored','applied')"
                            " AND cv_id IS NOT NULL AND score >= ?", min_score),
        "ready": ready,
        "submitted": one("SELECT COUNT(*) FROM (SELECT DISTINCT portal, job_id FROM applications"
                         " WHERE result='submitted')"),
        "actions": len(actions(conn)),
        "questions": len(open_questions()),
        "email_suggestions": len(email_sync.list_suggestions(conn)),
        "daily": daily_submitted(conn),
        "min_score": round(min_score),
    }


# ------------------------------------------------------------------ lowongan
def jobs(conn, status: str = "", portal: str = "", q: str = "", page: int = 0) -> dict:
    where, args = ["1=1"], []
    if status:
        where.append("status = ?")
        args.append(status)
    else:
        where.append("COALESCE(status,'') != 'archived'")
    if portal:
        where.append("portal = ?")
        args.append(portal)
    if q.strip():
        like = "%" + re.sub(r"([\\%_])", r"\\\1", q.strip()) + "%"
        where.append("(title LIKE ? ESCAPE '\\' OR company LIKE ? ESCAPE '\\')")
        args += [like, like]
    cond = " AND ".join(where)
    total = conn.execute(f"SELECT COUNT(*) FROM jobs WHERE {cond}", args).fetchone()[0]
    rows = conn.execute(
        "SELECT portal, job_id, title, company, location, salary, score, status, last_seen,"
        " url AS job_url FROM jobs"
        f" WHERE {cond} ORDER BY COALESCE(score, -1) DESC, last_seen DESC LIMIT ? OFFSET ?",
        (*args, PAGE_SIZE, max(0, page) * PAGE_SIZE)).fetchall()
    return {
        "total": total, "page": max(0, page), "page_size": PAGE_SIZE,
        "portals": [r[0] for r in conn.execute("SELECT DISTINCT portal FROM jobs ORDER BY portal")],
        "rows": [{**{k: r[k] for k in ("portal", "job_id", "title", "company", "location",
                                       "salary", "score", "status")},
                  "url": _safe_job_url(r), "seen": tracker.wkt(r["last_seen"])[:10]} for r in rows],
    }


def _letter_path(portal: str, job_id: str) -> Path:
    safe_id = re.sub(r"[^\w.-]+", "_", str(job_id))      # sama dengan coverletter.py
    return core.COVERLETTER_DIR / f"{portal}-{safe_id}.md"


def job_detail(conn, portal: str, job_id: str) -> dict | None:
    r = conn.execute("SELECT *, url AS job_url FROM jobs WHERE portal=? AND job_id=?",
                     (portal, job_id)).fetchone()
    if r is None:
        return None
    letter = _letter_path(portal, job_id)
    history = conn.execute("SELECT * FROM applications WHERE portal=? AND job_id=? ORDER BY id DESC",
                           (portal, job_id)).fetchall()
    cv = conn.execute("SELECT text FROM cvs WHERE cv_key=?", (r["cv_id"],)).fetchone()
    return {
        **{k: r[k] for k in ("portal", "job_id", "title", "company", "location", "salary", "score",
                             "status", "reason")},
        "cv": r["cv_id"] or "", "url": _safe_job_url(r),
        "description": r["description"] or r["snippet"] or "",
        "skills": tailor.SkillMatcher(load_or_empty(core.load_profile).get("skills")).compare(
            score.job_text(dict(r)), cv["text"] or "") if cv else None,
        "letter": letter.read_text(encoding="utf-8").split("---", 1)[-1].strip() if letter.exists() else "",
        "history": [{"id": h["id"], "time": tracker.wkt(h["applied_at"]),
                     "label": "Surat dibuat" if h["result"] == "draft"
                     else tracker.TAMPIL.get(h["result"], h["result"]),
                     "shot": evidence_path(h["evidence"]) is not None} for h in history],
    }


# ------------------------------------------------------------------ lamaran
def actions(conn) -> list[dict]:
    """Semua yang menunggu tindakan pengguna, yang paling mendesak dulu."""
    marks = ",".join("?" for _ in ACTION_RESULTS)
    rows = conn.execute(
        f"{_LATEST} WHERE a.result IN ({marks}) AND COALESCE(j.status,'') NOT IN ('archived','applied')",
        ACTION_RESULTS).fetchall()
    out = sorted((_application(r) for r in rows),
                 key=lambda a: (ACTION_RESULTS.index(a["result"]), -(a["score"] or 0)))
    seen = {(a["portal"], a["job_id"]) for a in out}
    min_manual = max(MIN_MANUAL_SCORE, core.min_score(load_or_empty(core.load_config)))
    for r in manual_list.pick_manual(conn, min_manual, limit=30):
        if (r["portal"], r["job_id"]) in seen:
            continue
        out.append({"id": None, "portal": r["portal"], "job_id": r["job_id"], "title": r["title"] or "",
                    "company": r["company"] or "", "location": r["location"] or "", "score": r["score"],
                    "cv": r["cv_id"] or "", "time": "", "result": "external_site",
                    "label": tracker.TAMPIL["external_site"], "url": _safe_job_url(r), "shot": False,
                    "can_requeue": False})
    return out


def applications(conn, kind: str = "") -> list[dict]:
    if kind == "submitted":
        where, args = "a.result = 'submitted'", []
    elif kind == "failed":
        where = "a.result IN (%s)" % ",".join("?" for _ in core.RETRYABLE_RESULTS)
        args = list(core.RETRYABLE_RESULTS)
    else:
        where, args = "1=1", []
    rows = conn.execute(f"{_LATEST} WHERE {where} ORDER BY a.applied_at DESC, a.id DESC LIMIT 500", args)
    return [_application(r) for r in rows.fetchall()]


def followups(conn, days: int = 7) -> list[dict]:
    profile = core.load_profile()
    lang = str(profile.get("cover_letter_language") or "id")
    out = []
    for r in followup.due_followups(followup.waiting(conn), days=days)[:50]:
        text = followup.template(r, lang)
        name, phone, email = (str(profile.get(k) or "") for k in ("nama", "telepon", "email"))
        if name and not core.is_placeholder(name):
            text = re.sub(r"\[(?:Nama Anda|Your name)\]", lambda _m: name, text)
            text = re.sub(r"\[(?:Telepon|Phone) / Email\]", lambda _m: f"{phone} / {email}", text)
        out.append({"portal": r["portal"], "job_id": r["job_id"], "title": r["title"] or "",
                    "company": r["company"] or "", "days": r["days_since_applied"], "text": text,
                    "followups": r["followups"]})
    return out


def job_action(conn, portal: str, job_id: str, action: str) -> str:
    """Ubah status satu lowongan atas perintah pengguna. Return pesan hasil."""
    row = conn.execute("SELECT * FROM jobs WHERE portal=? AND job_id=?", (portal, job_id)).fetchone()
    if row is None:
        raise ActionError("Lowongan tidak ditemukan")

    def set_status(value: str) -> None:
        conn.execute("UPDATE jobs SET status=? WHERE portal=? AND job_id=?", (value, portal, job_id))

    if action == "archive":
        if row["status"] == "applied":
            raise ActionError("Lowongan ini sudah dilamar")
        set_status("archived")
        msg = "Lowongan dilewati"
    elif action == "restore":
        if row["status"] != "archived":
            raise ActionError("Lowongan ini tidak sedang dilewati")
        set_status("new")      # dinilai ulang supaya filter tetap berlaku
        msg = "Dikembalikan. Lowongan dinilai ulang di proses berikutnya"
    elif action == "applied":
        if core.has_submitted(conn, portal, job_id):
            raise ActionError("Lowongan ini sudah tercatat terkirim")
        core.clear_results(conn, portal, job_id, ACTION_RESULTS)
        letter = _letter_path(portal, job_id)
        core.record_application(conn, portal, job_id, row["cv_id"] or "",
                                str(letter) if letter.exists() else "", "submitted", "manual")
        set_status("applied")
        msg = "Dicatat sebagai lamaran terkirim"
    elif action == "requeue":
        allowed = REQUEUE_RESULTS.get(portal, ())
        if core.has_submitted_or_unconfirmed(conn, portal, job_id) \
                or core.processed_result(conn, portal, job_id) not in allowed:
            raise ActionError("Lowongan ini tidak bisa diantrekan lagi")
        core.clear_results(conn, portal, job_id, allowed)
        msg = ("Masuk antrean lagi. Akan dicoba di proses lamar berikutnya" if portal == "jobstreet" else
               f"Masuk antrean lagi. Klik Siapkan {PORTAL_NAMES.get(portal, portal)} di Ringkasan untuk mengisi "
               "ulang formulirnya")
    elif action in OUTCOME_ACTIONS or action in FOLLOWUP_ACTIONS:
        if not core.has_submitted(conn, portal, job_id):
            raise ActionError("Lowongan ini belum tercatat terkirim")
        if action == "followed_up":
            outcomes.add_followup(conn, portal, job_id)
            msg = "Dicatat: sudah di-follow up"
        elif action == "undo_followup":
            outcomes.undo_followup(conn, portal, job_id)
            msg = "Catatan follow up dibatalkan"
        else:
            stage, msg = OUTCOME_ACTIONS[action]
            outcomes.set_stage(conn, portal, job_id, stage)
    else:
        raise ActionError("Aksi tidak dikenal")
    conn.commit()
    return msg


def is_queued(conn, job_id: str) -> bool:
    return core.processed_result(conn, "linkedin", job_id) == "queued"


# ------------------------------------------------------------------ pertanyaan
# nilai aturan yang dihitung bot, bukan jawaban harfiah
_COMPUTED = ("salary", "current_salary", "experience", "qualification", "bachelor", "skill")


def suggest_answer(conn, question: str) -> dict:
    """Saran AI untuk satu pertanyaan yang sedang menunggu; tidak menyimpan apa pun."""
    row = next((r for r in open_questions() if r["q"] == question), None)
    if row is None:
        raise ActionError("Pertanyaan ini sudah tidak menunggu jawaban. Muat ulang halaman.")
    if row["blocked"]:
        raise ActionError("Pertanyaan data pribadi atau topik legal tidak dikirim ke AI.")
    screen = core.load_screen()
    answers = {k: screen.get(k) for k in ("expected_salary_text", "years_experience_text", "qualification_text")}
    answers.update({str(r.get("match")): r.get("value") for r in screen.get("rules") or []
                    if isinstance(r, dict) and not str(r.get("value") or "").startswith(_COMPUTED)})
    answers = {k: v for k, v in answers.items() if v and not core.is_placeholder(v)}
    cvs = "\n\n".join(score.cv_texts(conn).values())
    return ai.suggest(conn, ai.options(core.load_config()), core.load_profile(), cvs, answers,
                      question, row["options"])


def open_questions() -> list[dict]:
    """Pertanyaan screening yang catatan terakhirnya belum terjawab & belum punya aturan."""
    path = core.OUT / "questions.jsonl"
    if not path.exists():
        return []
    latest: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        q = str(rec.get("q") or "").strip() if isinstance(rec, dict) else ""
        if not q:
            continue
        prev = latest.pop(q, None)
        bad = rec.get("status") in ("unresolved", "blocked", "error")
        latest[q] = {**rec, "q": q, "n": (prev["n"] if prev else 0) + (1 if bad else 0)}
    try:
        screen = core.load_screen()
    except Exception:  # noqa: BLE001
        screen = {}
    out = []
    for q, rec in latest.items():
        if rec.get("status") not in ("unresolved", "blocked", "error"):
            continue
        blocked = jsa.is_blocked(q, screen)
        tried = str(rec.get("answer") or "")
        now = "" if blocked else str(jsa.match_rule(q, screen) or "")
        # sudah ada aturan baru sejak pertanyaan ini macet → tidak perlu tindakan lagi
        if now and now != tried:
            continue
        opts = rec.get("options")
        out.append({"q": q, "n": rec["n"], "blocked": blocked, "tried": tried,
                    "options": [str(o) for o in opts if o] if isinstance(opts, list) else [],
                    "time": tracker.wkt(rec.get("ts")), "pattern": settings.suggest_pattern(q)})
    out.sort(key=lambda r: (r["blocked"], -r["n"]))
    return out


# ------------------------------------------------------------------ CRM, Kanban, Prep, Tailor, Email, Housekeeping
KANBAN_COLUMNS = (
    ("sent", "Terkirim", ("",)),
    ("replied", "Dibalas", ("replied",)),
    ("test", "Psikotes / Tes", ("test",)),
    ("interview", "Wawancara", ("hr_interview", "user_interview", "interview")),
    ("offer", "Offering", ("offer",)),
    ("accepted", "Diterima", ("accepted",)),
    ("closed", "Ditolak / Ghosted", ("rejected", "ghosted")),
)


def kanban_data(conn) -> dict:
    """Kelompokkan lamaran terkirim ke kolom Kanban CRM."""
    apps = applications(conn, "submitted")
    cols = []
    for cid, label, stages in KANBAN_COLUMNS:
        items = [a for a in apps if (a.get("outcome") or "") in stages]
        cols.append({"id": cid, "label": label, "stages": list(stages), "items": items})
    return {"columns": cols, "stages": [{"id": k, "label": v} for k, v in outcomes.STAGES.items()]}


def save_crm(conn, portal: str, job_id: str, body: dict) -> dict:
    row = conn.execute("SELECT 1 FROM jobs WHERE portal=? AND job_id=?", (portal, job_id)).fetchone()
    if row is None:
        raise ActionError("Lowongan tidak ditemukan")
    if not core.has_submitted(conn, portal, job_id):
        raise ActionError("Catatan CRM hanya untuk lamaran yang sudah terkirim")
    outcomes.set_crm(
        conn, portal, job_id,
        notes=body.get("notes") if "notes" in body else None,
        recruiter=body.get("recruiter") if "recruiter" in body else None,
        interview_at_sched=body.get("interview_at_sched") if "interview_at_sched" in body else None,
        salary_offered=body.get("salary_offered") if "salary_offered" in body else None,
    )
    if "stage" in body:
        st = str(body.get("stage") or "")
        if st and st not in outcomes.STAGES:
            raise ActionError("Tahap tidak dikenal")
        outcomes.set_stage(conn, portal, job_id, st)
    conn.commit()
    return outcomes.get_crm(conn, portal, job_id)


def interview_ics(conn, portal: str, job_id: str) -> tuple[str, str]:
    row = conn.execute("SELECT *, url AS job_url FROM jobs WHERE portal=? AND job_id=?",
                       (portal, job_id)).fetchone()
    if row is None:
        raise ActionError("Lowongan tidak ditemukan")
    crm = outcomes.get_crm(conn, portal, job_id)
    try:
        ics = outcomes.build_ics(dict(row), crm)
    except ValueError as exc:
        raise ActionError(str(exc)) from exc
    fname = re.sub(r"[^A-Za-z0-9_.-]+", "_", f"wawancara-{portal}-{job_id}.ics")
    return fname, ics


def make_tailored_cv(conn, portal: str, job_id: str) -> dict:
    try:
        return tailor.export_tailored_cv(conn, portal, job_id, profile=core.load_profile())
    except ValueError as exc:
        raise ActionError(str(exc)) from exc


def make_interview_prep(conn, portal: str, job_id: str, use_ai: bool = False) -> dict:
    try:
        return interview_prep.generate_prep(conn, portal, job_id, use_ai=use_ai)
    except ValueError as exc:
        raise ActionError(str(exc)) from exc


def email_suggestions(conn) -> list[dict]:
    return email_sync.list_suggestions(conn)


def handle_email_suggestion(conn, suggestion_id: int, accept: bool) -> str:
    try:
        return email_sync.apply_suggestion(conn, int(suggestion_id), accept=accept)
    except (ValueError, TypeError) as exc:
        raise ActionError(str(exc)) from exc


def run_housekeeping(conn, archive_days: int = 0, prune_days: int = 0) -> dict:
    archived = housekeeping.archive_stale(conn, archive_days) if archive_days > 0 else 0
    pruned = housekeeping.prune_screenshots(core.OUT, prune_days) if prune_days > 0 else []
    return {"archived": archived, "pruned": len(pruned)}

