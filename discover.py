#!/usr/bin/env python3
"""AutoApply discovery layer.

Menarik daftar lowongan dari portal publik (LinkedIn guest API, Dealls, Kalibrr,
Karirhub/Kemnaker, Himalayas) dan menyimpannya ke SQLite.

Pakai:
    python discover.py                 # ambil sesuai config.yaml
    python discover.py --dry-run       # print saja, tidak menulis DB
    python discover.py -k "data analyst" -l Jakarta
    python discover.py -p dealls -k "SEO"
"""
from __future__ import annotations

import argparse
import email.utils
import html
import random
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone

import requests

import core

HERE = core.HERE
DB_PATH = core.DB
SCHEMA = core.SCHEMA
clean = core.clean

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/html;q=0.9,*/*;q=0.8",
    "Accept-Language": "id-ID,id;q=0.9,en;q=0.8",
}


def now() -> str:
    return core.now_iso()


def _retry_after_seconds(resp) -> float | None:
    """Parse header Retry-After (detik atau HTTP-date); None kalau tidak ada/valid."""
    raw = (resp.headers.get("Retry-After") or "").strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            return None
        return max(0.0, (dt - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


def _truthy(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y")
    return bool(value)


def _get(url: str, params: dict | None = None, timeout: int = 25,
         max_attempts: int = 3, headers: dict | None = None) -> requests.Response | None:
    """GET dengan retry terbatas + backoff (429 tunggu 40-70s, 5xx/timeout pendek)."""
    last_exc = None
    hdrs = headers or HEADERS
    for attempt in range(1, max_attempts + 1):
        try:
            r = requests.get(url, params=params, headers=hdrs, timeout=timeout)
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < max_attempts:
                time.sleep(random.uniform(2, 5) * attempt)
            continue
        if r.status_code == 200:
            return r
        if r.status_code in (429, 500, 502, 503, 504):
            if attempt < max_attempts:
                if r.status_code == 429:
                    wait = _retry_after_seconds(r) or (
                        random.uniform(40, 70) if "linkedin.com" in url else random.uniform(5, 15))
                else:
                    wait = random.uniform(3, 8) * attempt
                wait = min(float(wait), 120.0)
                print(f"  ~ HTTP {r.status_code}, tunggu {wait:.0f}s ({attempt}/{max_attempts})",
                      file=sys.stderr)
                r.close()
                time.sleep(wait)
                continue
        print(f"  ! HTTP {r.status_code}", file=sys.stderr)
        return r
    if last_exc is not None:
        print(f"  ! error jaringan: {str(last_exc)[:80]}", file=sys.stderr)
    return None


# ---------------------------------------------------------------- Kalibrr
def fetch_kalibrr(keyword: str, location: str, pages: int, delay: float = 1.0) -> list[dict]:
    """Kalibrr KJS search API — publik, tidak butuh login."""
    out: list[dict] = []
    offset = 0
    limit = 30
    total: int | None = None
    for _page in range(pages):
        if total and offset >= total:
            break
        params = {"limit": limit, "offset": offset, "text": keyword}
        r = _get("https://www.kalibrr.com/kjs/job_board/search", params=params)
        payload = None
        if r is not None and r.status_code == 200:
            try:
                payload = r.json()
            except ValueError:
                print("  ! kalibrr: respons bukan JSON", file=sys.stderr)
        jobs = (payload or {}).get("jobs") if isinstance(payload, dict) else None
        if not isinstance(jobs, list) or not jobs:
            if delay > 0:
                time.sleep(delay)
            break
        if total is None:
            try:
                raw_total = int((payload or {}).get("count") or 0)
            except (TypeError, ValueError):
                raw_total = 0
            total = raw_total if raw_total > 0 else 0
        for j in jobs:
            if not isinstance(j, dict):
                continue
            jid = j.get("id")
            name = clean(j.get("name") or "")
            if jid in (None, "") or not name:
                continue
            g = j.get("google_location") or {}
            city = country = ""
            if isinstance(g, dict):
                ac = g.get("address_components") or {}
                if isinstance(ac, dict):
                    city = clean(ac.get("city") or ac.get("region") or "")
                    country = clean(ac.get("country") or "")
            else:
                city = clean(g)
            if country and not (core.phrase_in("indonesia", country)
                                or country.strip().lower() == "id"):
                continue
            if location and location.lower() not in ("indonesia", ""):
                if not core.phrase_in(location, city):
                    continue
            sal = ""
            if _truthy(j.get("salary_shown")) and j.get("base_salary"):
                try:
                    base = int(float(j["base_salary"]))
                    mx = int(float(j.get("maximum_salary") or 0)) or None
                    sal = f"{j.get('salary_currency', 'IDR')} {base}" + (f"-{mx}" if mx else "")
                except (TypeError, ValueError):
                    sal = ""
            out.append({
                "portal": "kalibrr",
                "job_id": str(jid),
                "title": name,
                "company": clean(j.get("company_name") or ""),
                "location": city,
                "url": f"https://www.kalibrr.com/c/{(j.get('company') or {}).get('code', '')}/jobs/{jid}",
                "salary": sal,
                "posted": clean(j.get("activation_date", ""))[:10],
                "keyword": keyword,
                "snippet": clean(j.get("description", ""))[:400],
            })
        offset += len(jobs)
        if delay > 0:
            time.sleep(delay)
    return out


# ---------------------------------------------------------------- LinkedIn
LI_TITLE = re.compile(r'<span class="sr-only">\s*(.*?)\s*</span>', re.S)
LI_COMPANY = re.compile(r'class="hidden-nested-link[^"]*"[^>]*>(.*?)</a>', re.S)
LI_TAG = re.compile(r"<[^>]+>")
LI_LOC = re.compile(r'class="job-search-card__location">\s*(.*?)\s*<', re.S)
LI_URL = re.compile(
    r'href=["\'](https://(?:[a-z]{2,3}\.)?(?:www\.)?linkedin\.com/jobs/view/[^"\'?]+)'
)
LI_ID = re.compile(r"(?:-|/)(\d{6,})$")
LI_POSTED = re.compile(r'<time\b[^>]*\bdatetime="(\d{4}-\d{2}-\d{2})')
LI_CARD_SPLIT = re.compile(r"<li[\s>]", re.I)


def _raw_linkedin_card_count(body: str) -> int:
    if not body or "base-search-card" not in body:
        return 0
    chunks = LI_CARD_SPLIT.split(body)[1:]
    n = sum(1 for c in chunks if "base-search-card" in c)
    return n or 1


def parse_linkedin_html(body: str) -> list[dict]:
    """Parse HTML guest API LinkedIn per kartu (field tidak bergeser antar kartu)."""
    out: list[dict] = []
    if not body or "base-search-card" not in body:
        return out
    chunks = LI_CARD_SPLIT.split(body)[1:]
    if not chunks:
        chunks = [body]
    for chunk in chunks:
        if "base-search-card" not in chunk:
            continue
        m_url = LI_URL.search(chunk)
        if not m_url:
            continue
        url = html.unescape(m_url.group(1))
        m_title = LI_TITLE.search(chunk)
        title = clean(m_title.group(1)) if m_title else ""
        if not title:
            continue
        m_comp = LI_COMPANY.search(chunk)
        company = clean(LI_TAG.sub(" ", m_comp.group(1))) if m_comp else ""
        m_loc = LI_LOC.search(chunk)
        loc = clean(m_loc.group(1)) if m_loc else ""
        m_posted = LI_POSTED.search(chunk)
        mid = LI_ID.search(url.rstrip("/"))
        job_id = mid.group(1) if mid else core.stable_id(url)
        out.append({
            "portal": "linkedin",
            "job_id": job_id,
            "title": title,
            "company": company,
            "location": loc,
            "url": url,
            "salary": "",
            "posted": m_posted.group(1) if m_posted else "",
            "keyword": "",
            "snippet": "",
        })
    return out


def fetch_linkedin(keyword: str, location: str, pages: int, delay: float = 20.0,
                   max_age_days: int = 0, easy_apply_only: bool = False) -> list[dict]:
    """LinkedIn guest job search API — tanpa login, hasil parsial.

    Jeda default 20s (+jitter) antar request sesuai batas aman guest API.
    Offset dimajukan berdasarkan jumlah kartu MENTAH (bukan hasil parse) supaya
    tidak bergeser saat ada kartu yang di-skip; start dibatasi 1000.

    Filter Easy Apply LinkedIn tidak selalu berfungsi, jadi tidak dipercaya sebagai
    bukti (tetap dicek `apply_linkedin.py --probe`), dan dilepas kalau hasilnya kosong.
    """
    filters = {}
    if max_age_days > 0:
        filters["f_TPR"] = f"r{max_age_days * 86400}"
    if easy_apply_only:
        filters["f_AL"] = "true"
    out: list[dict] = []
    start = 0
    seen: set[str] = set()
    for _page in range(pages):
        if start >= 1000:
            break
        while True:
            params = {"keywords": keyword, "location": location, "start": start, **filters}
            r = _get("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search",
                     params=params)
            answered = r is not None and r.status_code == 200
            body = r.text if answered else ""
            raw = _raw_linkedin_card_count(body)
            if raw or not answered or start or "f_AL" not in filters:
                break
            print("  ~ kosong dengan filter Easy Apply, dicoba tanpa filter itu")
            del filters["f_AL"]
            if delay > 0:
                time.sleep(delay + random.uniform(0, 3))
        items = parse_linkedin_html(body)
        if raw == 0 or (not items and raw == 0):
            if delay > 0:
                time.sleep(delay)
            break
        for it in items:
            if it["job_id"] in seen:
                continue
            seen.add(it["job_id"])
            it["keyword"] = keyword
            out.append(it)
        start += max(raw, len(items))
        if delay > 0:
            time.sleep(delay + random.uniform(0, 3))
        if raw == 0:
            break
    return out


# ---------------------------------------------------------------- Dealls
DEALLS_API = "https://api.sejutacita.id/v1/explore-job/job"
DEALLS_JOB_URL = "https://dealls.com/loker/{slug}~{company_slug}"
DEALLS_HEADERS = {**HEADERS, "Accept": "application/json, text/plain, */*"}


def parse_dealls_payload(payload: dict) -> list[dict]:
    """Parse respons API Dealls (data.docs) → daftar lowongan format internal."""
    data = (payload or {}).get("data") if isinstance(payload, dict) else {}
    if not isinstance(data, dict):
        data = {}
    docs = data.get("docs") or []
    if not isinstance(docs, list):
        return []
    out: list[dict] = []
    for j in docs:
        if not isinstance(j, dict):
            continue
        job_id = str(j.get("id") or "")
        role = clean(j.get("role") or "")
        if not job_id or not role:
            continue
        comp = j.get("company") if isinstance(j.get("company"), dict) else {}
        slug = str(j.get("slug") or "")
        comp_slug = str(comp.get("slug") or "")
        if slug and comp_slug:
            url = DEALLS_JOB_URL.format(slug=slug, company_slug=comp_slug)
        elif slug:
            url = f"https://dealls.com/loker/{slug}"
        else:
            continue
        city_obj = j.get("city") if isinstance(j.get("city"), dict) else {}
        city = city_obj.get("name") or ""
        workplace = str(j.get("workplaceType") or "")
        skills = [clean(s.get("name")) for s in (j.get("skills") or []) if isinstance(s, dict)]
        snippet = " ".join(x for x in (workplace, " ".join(skills)) if x)[:400]
        salary = ""
        sr = j.get("salaryRange") if isinstance(j.get("salaryRange"), dict) else {}
        if sr.get("start") or sr.get("end"):
            salary = f"IDR {sr.get('start') or ''}-{sr.get('end') or ''}"
        out.append({
            "portal": "dealls",
            "job_id": job_id,
            "title": role,
            "company": clean(comp.get("name") or ""),
            "location": clean(f"{city} ({workplace})" if workplace else city),
            "url": url,
            "salary": salary,
            "posted": str(j.get("publishedAt") or "")[:10],
            "keyword": "",
            "snippet": snippet,
        })
    return out


def fetch_dealls(keyword: str, location: str, pages: int, delay: float = 1.0) -> list[dict]:
    """Dealls — API JSON publik tanpa login (page mulai 1, maks 50)."""
    out: list[dict] = []
    for page in range(1, min(max(pages, 1), 50) + 1):
        params = {"page": page, "limit": 50, "sortBy": "desc", "sortDirection": "desc"}
        if keyword:
            params["search"] = keyword
        r = _get(DEALLS_API, params=params, headers=DEALLS_HEADERS)
        payload = None
        if r is not None and r.status_code == 200:
            try:
                payload = r.json()
            except ValueError:
                print("  ! dealls: respons bukan JSON", file=sys.stderr)
        items = parse_dealls_payload(payload) if isinstance(payload, dict) else []
        for it in items:
            it["keyword"] = keyword
            if location and location.lower() not in ("indonesia", ""):
                if not (core.phrase_in(location, it["location"])
                        or core.phrase_in("remote", it["location"])):
                    continue
            out.append(it)
        data = payload.get("data") if isinstance(payload, dict) else {}
        raw_pages = data.get("totalPages") if isinstance(data, dict) else None
        try:
            total_pages = int(raw_pages) if raw_pages is not None else None
        except (TypeError, ValueError):
            total_pages = None
        if delay > 0:
            time.sleep(delay)
        if not items:
            break
        if total_pages is not None:
            if page >= total_pages:
                break
        elif len(items) < 50:
            break
    return out


# ---------------------------------------------------------------- Karirhub (Kemnaker)
KARIRHUB_API = "https://api.kemnaker.go.id/karirhub/vacancy/v2/published-industrial-vacancies"
KARIRHUB_HEADERS = {**HEADERS, "Accept": "application/json"}


def _epoch_to_date(value) -> str:
    try:
        num = float(value)
        if num > 1e12:      # epoch milidetik
            num /= 1000.0
        return datetime.fromtimestamp(int(num), timezone.utc).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError, OverflowError):
        return str(value or "")[:10]


def parse_karirhub_payload(payload: dict) -> list[dict]:
    rows = payload.get("data") if isinstance(payload, dict) else []
    if not isinstance(rows, list):
        return []
    out: list[dict] = []
    for j in rows:
        if not isinstance(j, dict):
            continue
        job_id = str(j.get("job_id") or j.get("id") or "")
        title = clean(j.get("title") or "")
        if not job_id or not title:
            continue
        link = str(j.get("platform_link") or "").strip()
        if not link:
            continue     # tanpa link lamaran, lowongan tidak bisa ditindaklanjuti
        skills = [clean(s) for s in (j.get("skills") or []) if isinstance(s, str)]
        salary = ""
        if j.get("show_salary"):
            try:
                lo = int(float(j.get("min_salary_amount") or 0))
                hi = int(float(j.get("max_salary_amount") or 0))
                if lo or hi:
                    salary = f"IDR {lo}-{hi}"
            except (TypeError, ValueError):
                pass
        out.append({
            "portal": "karirhub",
            "job_id": job_id,
            "title": title,
            "company": clean(j.get("company_name") or ""),
            "location": clean(j.get("city_name") or ""),
            "url": link,
            "salary": salary,
            "posted": _epoch_to_date(j.get("published_at")),
            "keyword": "",
            "snippet": " ".join(skills)[:400],
        })
    return out


def fetch_karirhub(keyword: str, location: str, pages: int, delay: float = 1.0) -> list[dict]:
    """Karirhub (Kemnaker) — API publik agregator lowongan Indonesia."""
    out: list[dict] = []
    for page in range(1, pages + 1):
        params = {"page": page, "limit": 50}
        if keyword:
            params["keyword"] = keyword
        r = _get(KARIRHUB_API, params=params, headers=KARIRHUB_HEADERS)
        payload = None
        if r is not None and r.status_code == 200:
            try:
                payload = r.json()
            except ValueError:
                print("  ! karirhub: respons bukan JSON", file=sys.stderr)
        items = parse_karirhub_payload(payload) if isinstance(payload, dict) else []
        for it in items:
            it["keyword"] = keyword
            if location and location.lower() not in ("indonesia", "") and it["location"]:
                if not core.phrase_in(location, it["location"]):
                    continue
            out.append(it)
        meta = payload.get("meta") if isinstance(payload, dict) else {}
        if not isinstance(meta, dict):
            meta = {}
        try:
            last_page = int(meta.get("last_page") or page)
        except (TypeError, ValueError):
            last_page = page
        if delay > 0:
            time.sleep(delay)
        if not items or page >= last_page:
            break
    return out


# ---------------------------------------------------------------- Himalayas (remote)
HIMALAYAS_API = "https://himalayas.app/jobs/api/search"
HIMALAYAS_HEADERS = {**HEADERS, "Accept": "application/json"}
_TAG_RE = re.compile(r"<[^>]+>")


def parse_himalayas_payload(payload: dict) -> list[dict]:
    jobs = payload.get("jobs") if isinstance(payload, dict) else []
    if not isinstance(jobs, list):
        return []
    out: list[dict] = []
    for j in jobs:
        if not isinstance(j, dict):
            continue
        title = clean(j.get("title") or "")
        url = str(j.get("applicationLink") or j.get("guid") or "")
        if not title or not url:
            continue
        guid = str(j.get("guid") or url)
        job_id = guid.rstrip("/").rsplit("/", 1)[-1] or core.stable_id(url)
        loc_list = j.get("locationRestrictions") or []
        loc = ", ".join(str(x) for x in loc_list) if isinstance(loc_list, list) else str(loc_list)
        salary = ""
        mn, mx, cur = j.get("minSalary"), j.get("maxSalary"), j.get("currency") or ""
        if mn or mx:
            period = str(j.get("salaryPeriod") or "")
            salary = f"{cur} {mn or ''}-{mx or ''}/{period}".strip()
        desc = clean(_TAG_RE.sub(" ", html.unescape(str(j.get("description") or ""))))
        out.append({
            "portal": "himalayas",
            "job_id": job_id,
            "title": title,
            "company": clean(j.get("companyName") or ""),
            "location": loc,
            "url": url,
            "salary": salary,
            "posted": _epoch_to_date(j.get("pubDate")),
            "keyword": "",
            "snippet": desc[:400],
            "description": desc[:8000],
        })
    return out


def fetch_himalayas(keyword: str, location: str, pages: int, delay: float = 1.5) -> list[dict]:
    """Himalayas — API publik lowongan remote global (20/halaman)."""
    out: list[dict] = []
    for page in range(1, pages + 1):
        params = {"q": keyword or "", "page": page}
        r = _get(HIMALAYAS_API, params=params, headers=HIMALAYAS_HEADERS)
        payload = None
        if r is not None and r.status_code == 200:
            try:
                payload = r.json()
            except ValueError:
                print("  ! himalayas: respons bukan JSON", file=sys.stderr)
        items = parse_himalayas_payload(payload) if isinstance(payload, dict) else []
        want_loc = (location or "").strip().lower()
        for it in items:
            it["keyword"] = keyword
            if want_loc and want_loc not in ("", "remote", "worldwide"):
                loc_l = (it["location"] or "").lower()
                if loc_l and want_loc not in loc_l and not any(
                        k in loc_l for k in ("worldwide", "anywhere", "global", "remote")):
                    continue
            out.append(it)
        total = payload.get("totalCount") if isinstance(payload, dict) else 0
        limit = payload.get("limit") if isinstance(payload, dict) else 20
        try:
            total_i, limit_i = int(total or 0), int(limit or 20)
        except (TypeError, ValueError):
            total_i, limit_i = 0, 20
        if delay > 0:
            time.sleep(delay)
        if not items or (total_i and page * limit_i >= total_i):
            break
    return out


# ---------------------------------------------------------------- Glints
GLINTS_GQL = "https://glints.com/api/v2-alc/graphql"
_GLINTS_QUERY = """
query searchJobsV3($data: JobSearchConditionInput!) {
  searchJobsV3(data: $data) {
    jobsInPage {
      id
      title
      workArrangementOption
      type
      updatedAt
      company { name }
      city { name }
      country { name }
      salaries { salaryType salaryMode maxAmount minAmount CurrencyCode }
      skills { skill { name } }
    }
    hasMore
  }
}
"""


def parse_glints_payload(payload: dict | None, keyword: str = "") -> list[dict]:
    """Parse respons GraphQL searchJobsV3 Glints (atau fallback dict list) → daftar job."""
    if not isinstance(payload, dict):
        return []
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    node = data.get("searchJobsV3") if isinstance(data, dict) else None
    items = node.get("jobsInPage") if isinstance(node, dict) else data.get("jobs")
    if not isinstance(items, list):
        return []
    out: list[dict] = []
    for j in items:
        if not isinstance(j, dict):
            continue
        jid = str(j.get("id") or "").strip()
        title = clean(j.get("title") or "")
        if not jid or not title:
            continue
        comp_obj = j.get("company")
        company = clean(comp_obj.get("name") if isinstance(comp_obj, dict) else comp_obj or "")
        city = clean((j.get("city") or {}).get("name") if isinstance(j.get("city"), dict) else "")
        country = clean((j.get("country") or {}).get("name") if isinstance(j.get("country"), dict) else "")
        arr = clean(j.get("workArrangementOption") or "").replace("_", " ").lower()
        loc_parts = [p for p in (city, country) if p]
        if arr in ("remote", "hybrid", "onsite") and arr not in " ".join(loc_parts).lower():
            loc_parts.append(arr.title())
        location = ", ".join(loc_parts)
        salary = ""
        sals = j.get("salaries") or []
        if isinstance(sals, list) and sals and isinstance(sals[0], dict):
            s0 = sals[0]
            cur = clean(s0.get("CurrencyCode") or s0.get("currencyCode") or "IDR")
            mn, mx = s0.get("minAmount"), s0.get("maxAmount")
            if mn or mx:
                salary = f"{cur} {mn or ''}-{mx or ''}".strip()
        skills = [
            clean((sk.get("skill") or {}).get("name") if isinstance(sk, dict) else str(sk))
            for sk in (j.get("skills") or [])
        ]
        skills = [sk for sk in skills if sk]
        jtype = clean(j.get("type") or "").replace("_", "-").lower()
        snippet_parts = [p for p in (jtype, arr, ", ".join(skills[:12])) if p]
        out.append({
            "portal": "glints",
            "job_id": jid,
            "title": title,
            "company": company,
            "location": location,
            "url": f"https://glints.com/id/opportunities/jobs/{jid}",
            "salary": salary,
            "posted": str(j.get("updatedAt") or "")[:10],
            "keyword": keyword,
            "snippet": " | ".join(snippet_parts)[:400],
            "description": "",
        })
    return out


def fetch_glints(keyword: str, location: str, pages: int, delay: float = 1.5) -> list[dict]:
    """Glints — API GraphQL publik searchJobsV3 (tanpa login)."""
    out: list[dict] = []
    page_size = 30
    hdrs = {**HEADERS, "Content-Type": "application/json", "Origin": "https://glints.com",
            "Referer": "https://glints.com/id/opportunities/jobs/explore"}
    for page in range(pages):
        body = {
            "operationName": "searchJobsV3",
            "variables": {
                "data": {
                    "SearchTerm": keyword or "",
                    "CountryCode": "ID",
                    "limit": page_size,
                    "offset": page * page_size,
                    "includeExternalJobs": True,
                }
            },
            "query": _GLINTS_QUERY,
        }
        payload = None
        try:
            r = requests.post(GLINTS_GQL, json=body, headers=hdrs, timeout=25)
            if r.status_code == 200:
                payload = r.json()
            else:
                print(f"  ! glints HTTP {r.status_code}", file=sys.stderr)
        except (requests.RequestException, ValueError) as exc:
            print(f"  ! glints error: {str(exc)[:80]}", file=sys.stderr)
            break
        items = parse_glints_payload(payload, keyword=keyword)
        out.extend(items)
        payload = payload if isinstance(payload, dict) else {}
        if payload.get("errors"):       # GraphQL menjawab 200 walau kuerinya ditolak
            err = payload["errors"][0] if isinstance(payload["errors"], list) else payload["errors"]
            print(f"  ! glints menolak kueri: {str(err.get('message') if isinstance(err, dict) else err)[:120]}",
                  file=sys.stderr)
        node = (payload.get("data") or {}).get("searchJobsV3") or {}
        if delay > 0:
            time.sleep(delay)
        if not items or not node.get("hasMore"):
            break
    return out


FETCHERS = {
    "kalibrr": fetch_kalibrr,
    "linkedin": fetch_linkedin,
    "glints": fetch_glints,
    "dealls": fetch_dealls,
    "karirhub": fetch_karirhub,
    "himalayas": fetch_himalayas,
}


# ---------------------------------------------------------------- store
def excluded(title: str, cfg: dict) -> bool:
    t = title or ""
    if any(core.phrase_any_in(bad, t) for bad in (cfg.get("exclude_title") or [])):
        return True
    must = cfg.get("must_include_title") or []
    if must and not any(core.phrase_any_in(good, t) for good in must):
        return True
    return False


def upsert(conn: sqlite3.Connection, job: dict) -> str:
    """Insert/update atomik; field kosong tidak menimpa data lama."""
    ts = now()
    exists = conn.execute(
        "SELECT 1 FROM jobs WHERE portal=? AND job_id=?", (job["portal"], job["job_id"])
    ).fetchone() is not None
    conn.execute(
        "INSERT INTO jobs (portal, job_id, title, company, location, url, salary, posted,"
        " keyword, snippet, description, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(portal, job_id) DO UPDATE SET"
        " last_seen=excluded.last_seen,"
        " title=COALESCE(NULLIF(excluded.title,''), jobs.title),"
        " company=COALESCE(NULLIF(excluded.company,''), jobs.company),"
        " location=COALESCE(NULLIF(excluded.location,''), jobs.location),"
        " salary=COALESCE(NULLIF(excluded.salary,''), jobs.salary),"
        " url=COALESCE(NULLIF(excluded.url,''), jobs.url),"
        " posted=COALESCE(NULLIF(excluded.posted,''), jobs.posted),"
        " keyword=COALESCE(NULLIF(excluded.keyword,''), jobs.keyword),"
        " snippet=COALESCE(NULLIF(excluded.snippet,''), jobs.snippet),"
        " description=COALESCE(NULLIF(excluded.description,''), jobs.description)",
        (job["portal"], job["job_id"], job.get("title", ""), job.get("company", ""),
         job.get("location", ""), job.get("url", ""), job.get("salary", ""),
         job.get("posted", ""), job.get("keyword", ""), job.get("snippet", ""),
         job.get("description", ""), ts, ts),
    )
    return "dupe" if exists else "new"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-k", "--keyword", action="append", help="override keyword (bisa diulang)")
    ap.add_argument("-l", "--location", help="override lokasi")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("-p", "--portal", action="append", help="batasi portal (bisa diulang)")
    args = ap.parse_args()

    cfg = core.load_config()
    keywords = args.keyword or core.search_keywords(cfg, core.load_profile())
    location = args.location or cfg.get("location") or "Indonesia"
    try:
        pages = max(1, int(cfg.get("max_pages") or 1))
    except (TypeError, ValueError):
        print("config.yaml: max_pages harus angka", file=sys.stderr)
        return 2
    portals = args.portal or cfg.get("portals") or ["kalibrr"]
    if isinstance(portals, str):
        portals = [portals]
    try:
        li_delay = float(cfg.get("linkedin_request_delay", 20))
    except (TypeError, ValueError):
        print("config.yaml: linkedin_request_delay harus angka", file=sys.stderr)
        return 2

    conn = None if args.dry_run else core.connect()

    totals = {"new": 0, "dupe": 0, "filtered": 0}
    collected: list[dict] = []
    seen_dry: set[tuple[str, str]] = set()

    for portal in portals:
        fn = FETCHERS.get(portal)
        if not fn:
            print(f"  ! portal {portal} tidak punya fetcher", file=sys.stderr)
            continue
        portal_pages = pages
        if portal == "linkedin" and cfg.get("max_pages_linkedin"):
            portal_pages = int(cfg["max_pages_linkedin"])
        for kw in keywords:
            print(f"[{portal}] '{kw}' @ {location} ...", flush=True)
            try:
                if portal == "linkedin":
                    jobs = fn(kw, location, portal_pages, delay=li_delay,
                              max_age_days=core.max_age_days(cfg),
                              easy_apply_only=cfg.get("linkedin_easy_apply_only", True) is not False)
                else:
                    jobs = fn(kw, location, portal_pages)
            except Exception as exc:  # noqa: BLE001
                print(f"  ! {portal} '{kw}' gagal: {str(exc)[:90]}", file=sys.stderr)
                continue
            print(f"  {len(jobs)} hasil")
            for job in jobs:
                if excluded(job["title"], cfg):
                    totals["filtered"] += 1
                    continue
                if args.dry_run:
                    key = (job["portal"], job["job_id"])
                    if key in seen_dry:
                        totals["dupe"] += 1
                    else:
                        seen_dry.add(key)
                        totals["new"] += 1
                        collected.append(job)
                else:
                    totals[upsert(conn, job)] += 1
            if conn is not None:
                conn.commit()

    print("\n=== ringkasan ===")
    print(f"baru: {totals['new']} | duplikat: {totals['dupe']} | difilter: {totals['filtered']}")
    if args.dry_run:
        for j in collected[:15]:
            print(f"  - [{j['portal']}] {j['title'][:60]} | {j['company'][:28]} | {j['location'][:24]}")
    else:
        rows = conn.execute(
            "SELECT portal, COUNT(*) FROM jobs WHERE status='new' GROUP BY portal"
        ).fetchall()
        print("status=new di DB:", dict(rows))
        print("total lowongan tersimpan:", conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
