#!/usr/bin/env python3
"""Ambil deskripsi lowongan JobStreet lewat Chrome user (CDP), untuk matching + surat.

Kartu hasil pencarian tidak memuat deskripsi; halaman detail memuat JSON-LD
(JobPosting) yang bersih. Ambil yang belum punya deskripsi, urut skor tertinggi.

    .venv/bin/python jobstreet_detail.py --limit 30
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sqlite3
import sys
import time

from playwright.sync_api import sync_playwright

import discover as disc

JS_DETAIL = """
(() => {
  const clean = (s) => (s || "").replace(/<[^>]+>/g, " ").replace(/\\s+/g, " ").trim();
  let ld = null;
  document.querySelectorAll('script[type="application/ld+json"]').forEach((s) => {
    try {
      const d = JSON.parse(s.textContent);
      const arr = Array.isArray(d) ? d : [d];
      for (const x of arr) if (x && x['@type'] === 'JobPosting') ld = x;
    } catch (e) {}
  });
  const dom = document.querySelector("[data-automation='jobAdDetails']")
           || document.querySelector("div[class*='JobAdDetails']");
  const desc = ld ? clean(ld.description) : (dom ? dom.innerText.replace(/\\s+/g, " ").trim() : "");
  return JSON.stringify({
    title: document.title,
    head: document.body.innerText.slice(0, 300),
    challenge: /just a moment|tunggu sebentar|verify you are human/i.test(document.title),
    company: ld && ld.hiringOrganization ? ld.hiringOrganization.name : "",
    salary: ld && ld.baseSalary ? JSON.stringify(ld.baseSalary) : "",
    datePosted: ld ? ld.datePosted || "" : "",
    employmentType: ld && ld.employmentType ? String(ld.employmentType) : "",
    desc: desc.slice(0, 4000),
  });
})()
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=30)
    ap.add_argument("--cdp", default="http://127.0.0.1:9222")
    args = ap.parse_args()

    conn = sqlite3.connect(disc.DB_PATH)
    conn.executescript(disc.SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    if "description" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN description TEXT")
        conn.commit()

    rows = conn.execute(
        "SELECT job_id, url, title FROM jobs WHERE portal='jobstreet'"
        " AND (description IS NULL OR description='') AND status='scored'"
        " ORDER BY score DESC LIMIT ?",
        (args.limit,),
    ).fetchall()
    print(f"{len(rows)} lowongan JobStreet perlu detail")

    ok = blocked = 0
    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(args.cdp, timeout=20000)
        ctx = browser.contexts[0]
        for job_id, url, title in rows:
            page = ctx.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2500)
                data = json.loads(page.evaluate(JS_DETAIL))
            except Exception as exc:  # noqa: BLE001
                print(f"  ! {title[:40]}: {str(exc)[:70]}", file=sys.stderr)
                page.close()
                continue
            page.close()

            if data.get("challenge"):
                print("  x challenge Cloudflare — hentikan", file=sys.stderr)
                blocked = 1
                break

            desc = data.get("desc") or ""
            if len(desc) < 80:
                # lowongan sudah ditutup JobStreet <=> halaman "no longer advertised"
                gone = "no longer advertised" in (data.get("head") or "").lower()
                if gone:
                    conn.execute(
                        "UPDATE jobs SET status='archived' WHERE portal='jobstreet' AND job_id=?",
                        (job_id,),
                    )
                    conn.commit()
                    print(f"  x {title[:40]}: sudah ditutup (expired)")
                    continue
                print(f"  - {title[:40]}: deskripsi kosong")
                continue
            conn.execute(
                "UPDATE jobs SET description=?, snippet=?, posted=COALESCE(NULLIF(?,''),posted)"
                " WHERE portal='jobstreet' AND job_id=?",
                (desc, desc[:400], (data.get("datePosted") or "")[:10], job_id),
            )
            conn.commit()
            ok += 1
            print(f"  + {title[:44]} ({len(desc)} char)")
            time.sleep(random.uniform(1.8, 3.2))

    print(json.dumps({"ok": ok, "blocked": bool(blocked), "target": len(rows)}))
    return 2 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
