#!/usr/bin/env python3
"""Scrape JobStreet lewat Chrome milik user (CDP), bukan lewat IP VPS.

Alasan: JobStreet memblokir IP datacenter. Lewat browser user yang sudah login
dan memakai IP rumah, halaman terbuka normal (terbukti: 30 kartu/halaman).

    # di laptop: chrome --remote-debugging-port=9222 --user-data-dir=...
    .venv/bin/python jobstreet_cdp.py --pages 2
    .venv/bin/python jobstreet_cdp.py -k "SEO" -k "AI engineer" --pages 1
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright

import core
import discover as disc

CDP_URL = "http://127.0.0.1:9222"

JS_CARDS = """
(() => {
  const out = [];
  document.querySelectorAll("article").forEach((c) => {
    const link = c.querySelector("a[href*='/job/']");
    if (!link) return;
    const txt = (el) => (el ? el.innerText.replace(/\\s+/g, " ").trim() : "");
    const loc = c.querySelector("[data-automation='jobLocation'], [data-automation='jobCardLocation']");
    out.push({
      title: txt(c.querySelector("[data-automation='jobTitle']")) || txt(c.querySelector("h3")) || txt(c.querySelector("a")),
      company: txt(c.querySelector("[data-automation='jobCompany']")),
      location: txt(loc),
      salary: txt(c.querySelector("[data-automation='jobSalary']")),
      url: link.href
    });
  });
  return JSON.stringify({
    title: document.title,
    challenge: /just a moment|tunggu sebentar|verify you are human/i.test(document.title),
    count: out.length, cards: out
  });
})()
"""


DATE_RANGES = (1, 3, 7, 14, 31)      # pilihan "tanggal tayang" di situs JobStreet


def build_url(keyword: str, page: int, max_age_days: int = 0) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", keyword.lower()).strip("-")
    query = {}
    if max_age_days > 0:
        days = next((d for d in DATE_RANGES if d >= max_age_days), None)
        if days:
            query["daterange"] = days
    if page > 1:
        query["page"] = page
    return f"https://id.jobstreet.com/{slug}-jobs" + (f"?{urlencode(query)}" if query else "")


def _load_page(page, url: str) -> dict:
    """Buka halaman dan tunggu interstitial Cloudflare self-clear (maks ~30s)."""
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(3500)
    data = json.loads(page.evaluate(JS_CARDS))
    if data.get("challenge"):
        for _ in range(2):
            time.sleep(15)
            try:
                page.reload(wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(3500)
                data = json.loads(page.evaluate(JS_CARDS))
            except Exception:  # noqa: BLE001
                break
            if not data.get("challenge"):
                break
    return data


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-k", "--keyword", action="append")
    ap.add_argument("--pages", type=int, default=None)
    ap.add_argument("--cdp", default=CDP_URL)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cfg = core.load_config()
    keywords = args.keyword or core.search_keywords(cfg, core.load_profile())
    pages = args.pages if args.pages is not None else int(cfg.get("jobstreet_pages") or 1)

    conn = None if args.dry_run else core.connect()

    new = dupe = filtered = 0
    blocked = False
    seen: set[tuple[str, str]] = set()

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(args.cdp, timeout=20000)
        if not browser.contexts:
            print("Chrome tidak punya context/tab — buka Chrome bot dulu",
                  file=sys.stderr)
            return 1

        for kw in keywords:
            for pnum in range(1, pages + 1):
                url = build_url(kw, pnum, core.max_age_days(cfg))
                page = None
                print(f"[jobstreet] {kw} hal {pnum} → {url}", flush=True)
                try:
                    page = core.open_tab(browser)
                    data = _load_page(page, url)
                except Exception as exc:  # noqa: BLE001
                    print(f"  ! gagal: {str(exc)[:90]}", file=sys.stderr)
                    data = {}

                if data.get("challenge"):
                    print("  x kena Cloudflare challenge — selesaikan captcha di jendela Chrome "
                          "(tab dibiarkan terbuka)", file=sys.stderr)
                    core.show_tab(page)
                    blocked = True
                    break
                if page is not None:
                    try:
                        page.close()
                    except Exception:  # noqa: BLE001
                        pass

                cards = data.get("cards") or []
                print(f"  {len(cards)} kartu")
                for c in cards:
                    m = re.search(r"/job/(\d+)", c.get("url", ""))
                    job_id = m.group(1) if m else core.stable_id(c.get("url", ""))
                    job = {
                        "portal": "jobstreet",
                        "job_id": job_id,
                        "title": disc.clean(c.get("title")),
                        "company": disc.clean(c.get("company")),
                        "location": disc.clean(c.get("location")),
                        "url": (c.get("url") or "").split("?")[0],
                        "salary": disc.clean(c.get("salary", "")),
                        "posted": "",
                        "keyword": kw,
                        "snippet": "",
                    }
                    if disc.excluded(job["title"], cfg):
                        filtered += 1
                        continue
                    if conn is not None:
                        if disc.upsert(conn, job) == "new":
                            new += 1
                        else:
                            dupe += 1
                    elif (job["portal"], job_id) not in seen:
                        seen.add((job["portal"], job_id))
                        new += 1
                    else:
                        dupe += 1
                if conn is not None:
                    conn.commit()
                time.sleep(random.uniform(2.0, 4.0))
            if blocked:
                break

    if conn is not None:
        total = conn.execute("SELECT COUNT(*) FROM jobs WHERE portal='jobstreet'").fetchone()[0]
    else:
        total = 0

    print(json.dumps({"new": new, "dupe": dupe, "filtered": filtered,
                      "blocked": blocked, "jobstreet_total": total}))
    return 2 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
