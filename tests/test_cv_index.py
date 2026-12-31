"""Tes unit cv_index.py, tracker.py, manual_list.py."""
from __future__ import annotations

import sys
from pathlib import Path

import core
import cv_index
import manual_list
import tracker


def test_detect_word_boundaries():
    text = "Power  BI dan Node.js. Tidak SQLite, MySQL."
    skills = cv_index.detect(text, ["sql", "power bi", "node.js", "python", "mysql"])
    assert "sql" not in skills
    assert "power bi" in skills
    assert "node.js" in skills
    assert "python" not in skills
    assert "mysql" in skills


def test_guess_label():
    assert cv_index.guess_label(["data analyst"], "x.pdf") == "Data Analyst"
    assert cv_index.guess_label([], "cv-ai-automation.pdf") == "Cv Ai Automation"


def test_extract_text_txt(tmp_path):
    p = tmp_path / "cv.txt"
    p.write_text("héllo dunia", encoding="utf-8")
    assert cv_index.extract_text(p) == "héllo dunia"


def test_wkt_utc_to_wib():
    assert tracker.wkt("2026-12-31T03:00:00+00:00") == "2026-12-31 10:00"
    assert tracker.wkt("2026-12-31T03:00:00Z") == "2026-12-31 10:00"
    assert tracker.wkt(None) == ""
    assert tracker.wkt("bukan-tanggal") == "bukan-tanggal"


def test_safe_text_and_hyperlink():
    assert tracker.safe_text("=SUM(A1)") == "'=SUM(A1)"
    assert tracker.safe_text("+62812") == "'+62812"
    assert tracker.safe_text("PT Maju") == "PT Maju"
    assert tracker.safe_text(None) == ""
    assert tracker.hyperlink_formula('https://x/"a"') == '=HYPERLINK("https://x/%22a%22","Buka")'
    assert tracker.hyperlink_formula("") == ""


def test_status_maps_cover_tracked_results():
    for r in tracker.TRACKED_RESULTS:
        assert r in tracker.TAMPIL
        assert r in tracker.TAHAP


def test_is_real_company():
    assert manual_list.is_real_company("PT Bank Mandiri") is True
    assert manual_list.is_real_company("Tokopedia") is True
    assert manual_list.is_real_company(None) is False
    assert manual_list.is_real_company("ab") is False
    assert manual_list.is_real_company("Private  Advertiser") is False
    assert manual_list.is_real_company("Glints") is False


def test_scan_skips_readme_and_forgets_deleted_files(tmp_path, monkeypatch):
    """README.txt di folder cv/ dulu ikut terindeks dan bisa terkirim sebagai CV."""
    monkeypatch.setattr(core, "DB", tmp_path / "jobs.db")
    monkeypatch.setattr(cv_index, "CV_DIR", tmp_path)
    monkeypatch.setattr(cv_index, "OVERRIDES", tmp_path / "cvs.yaml")
    monkeypatch.setattr(sys, "argv", ["cv_index.py", "--scan"])
    for name in ("README.txt", "cv-a.txt", "cv-b.txt"):
        (tmp_path / name).write_text("pengalaman seo " * 30, encoding="utf-8")
    conn = core.connect()
    conn.execute("INSERT INTO cvs (cv_key, path) VALUES ('README.txt', 'x')")
    conn.commit()
    keys = lambda: [r[0] for r in conn.execute("SELECT cv_key FROM cvs ORDER BY cv_key")]  # noqa: E731
    assert cv_index.main() == 0
    assert keys() == ["cv-a.txt", "cv-b.txt"]
    (tmp_path / "cv-a.txt").unlink()
    assert cv_index.main() == 0
    assert keys() == ["cv-b.txt"]


def test_extract_text_pdf(tmp_path):
    smoke = (Path(__file__).parent.parent / "packaging" / "smoke_test.py").read_text(encoding="utf-8")
    ns: dict = {}
    exec(smoke[smoke.index("def pdf("):smoke.index("def is_down(")], ns)  # noqa: S102  # PDF kecil yang sama dengan uji installer
    p = tmp_path / "cv.pdf"
    p.write_bytes(ns["pdf"]("Pemasangan infus untuk pasien rawat inap"))
    text = cv_index.extract_text(p)
    assert text.count("Pemasangan infus untuk pasien rawat inap") == 8 and "\r" not in text
