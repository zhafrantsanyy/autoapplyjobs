#!/usr/bin/env python3
"""Scrape JobStreet lewat Chrome milik user (CDP), bukan lewat IP VPS.

Alasan: JobStreet memblokir IP datacenter. Lewat browser user yang sudah login
dan memakai IP rumah, halaman terbuka normal (terbukti: 30 kartu/halaman).

    # di laptop: chrome --remote-debugging-port=9222 --user-data-dir=...
    #            ssh -i key -N -R 9222:127.0.0.1:9222 ubuntu@vps
    .venv/bin/python jobstreet_cdp.py --pages 2
    .venv/bin/python jobstreet_cdp.py -k "SEO" -k "AI engineer" --pages 1
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sqlite3
import sys
import time

import yaml
from playwright.sync_api import sync_playwright

import discover as disc

CDP_URL = "http://127.0.0.1:9222"

JS_CARDS = """
(() => {
  const out = [];
  document.querySelectorAll("article").forEach((c) => {
    const link = c.querySelector("a[href*='/job/']");
    if (!link) return;
    const txt = (el) => (el ? el.innerText.replace(/\\s+/g, " ").trim() : "");
    out.push({
      title: txt(c.querySelector("[data-automation='jobTitle']")) || txt(c.querySelector("h3")) || txt(c.querySelector("a")),
      company: txt(c.querySelector("[data-automation='jobCompany']")),
      location: txt(c.querySelector("[data-automation='jobLocation']")),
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


def build_url(keyword: str, page: int) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", keyword.lower()).strip("-")
    return f"https://id.jobstreet.com/{slug}-jobs" + (f"?page={page}" if page > 1 else "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-k", "--keyword", action="append")
    ap.add_argument("--pages", type=int, default=1)
    ap.add_argument("--cdp", default=CDP_URL)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cfg = yaml.safe_load((disc.CONFIG_PATH).read_text()) or {}
    keywords = args.keyword or cfg.get("keywords") or []
    pages = args.pages or int(cfg.get("jobstreet_pages") or 1)

    conn = None if args.dry_run else sqlite3.connect(disc.DB_PATH)
    if conn:
        conn.executescript(disc.SCHEMA)

    new = dupe = filtered = 0
    blocked = False

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(args.cdp, timeout=20000)
        ctx = browser.contexts[0]

        for kw in keywords:
            for pnum in range(1, pages + 1):
                url = build_url(kw, pnum)
                page = ctx.new_page()
                print(f"[jobstreet] {kw} hal {pnum} → {url}", flush=True)
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=60000)
                    page.wait_for_timeout(3500)
                    data = json.loads(page.evaluate(JS_CARDS))
                except Exception as exc:  # noqa: BLE001
                    print(f"  ! gagal: {str(exc)[:90]}", file=sys.stderr)
                    page.close()
                    continue

                if data.get("challenge"):
                    print("  x kena Cloudflare challenge — selesaikan captcha di jendela Chrome", file=sys.stderr)
                    blocked = True
                    page.close()
                    break

                cards = data.get("cards") or []
                print(f"  {len(cards)} kartu")
                for c in cards:
                    m = re.search(r"/job/(\d+)", c["url"])
                    job = {
                        "portal": "jobstreet",
                        "job_id": m.group(1) if m else c["url"][-12:],
                        "title": disc.clean(c["title"]),
                        "company": disc.clean(c["company"]),
                        "location": disc.clean(c["location"]),
                        "url": c["url"].split("?")[0],
                        "salary": disc.clean(c.get("salary", "")),
                        "posted": "",
                        "keyword": kw,
                        "snippet": "",
                    }
                    if disc.excluded(job["title"], cfg):
                        filtered += 1
                        continue
                    if conn:
                        if disc.upsert(conn, job) == "new":
                            new += 1
                        else:
                            dupe += 1
                page.close()
                time.sleep(random.uniform(2.0, 4.0))
            if blocked:
                break

    if conn:
        conn.commit()
        total = conn.execute("SELECT COUNT(*) FROM jobs WHERE portal='jobstreet'").fetchone()[0]
    else:
        total = 0

    print(json.dumps({"new": new, "dupe": dupe, "filtered": filtered,
                      "blocked": blocked, "jobstreet_total": total}))
    return 2 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
