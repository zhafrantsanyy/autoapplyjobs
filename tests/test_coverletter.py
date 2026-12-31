"""Tes unit coverletter.py."""
from __future__ import annotations

import coverletter as cl

SAMPLE_CV = """BUDI SANTOSO
Digital Marketing | SEO | AI Automation
EXPERIENCE
2022 - 2024
PT Maju Jaya
- Meningkatkan trafik organik 120% dalam 6 bulan dengan SEO on-page dan keyword research.
- Membangun workflow automation n8n dan API integration untuk laporan mingguan tim.
SKILLS
SEO | Google Ads | Python | SQL | Excel
EDUCATION
Universitas Indonesia
"""


def test_keywords_keeps_short_skills():
    kws = cl.keywords("Membutuhkan SQL, SEO, AI dan Google Analytics")
    assert "sql" in kws and "seo" in kws and "ai" in kws
    assert "analytics" in kws


def test_bullets_flush_headers_and_dates():
    bl = cl.bullets(SAMPLE_CV)
    assert any("Meningkatkan trafik organik" in b for b in bl)
    assert any("workflow automation" in b for b in bl)
    for b in bl:
        assert len(b) >= 60
        assert b.count("|") < 2
        assert not b.startswith("- Meningkatkan trafik organik 120%")
    assert not any("EXPERIENCE" in b for b in bl)
    assert not any("2022 - 2024" in b for b in bl)


def test_bullets_handles_broken_paragraph():
    cv = ("- Achieved a very significant and measurable result spanning multiple words "
          "until the sentence finally ends here. Second fragment continues after punctuation.")
    bl = cl.bullets(cv)
    assert len(bl) >= 1


def test_relevant_picks_overlap_and_fallback():
    job_text = "We need SEO specialist with n8n automation and python api experience"
    picks = cl.relevant(SAMPLE_CV, job_text)
    assert len(picks) >= 1
    assert any("trafik organik" in p or "workflow" in p for p in picks)
    # judul minim keyword → fallback tetap memberi minimal 1 bullet ber-metrik
    picks2 = cl.relevant(SAMPLE_CV, "Kosong")
    assert len(picks2) >= 1


def test_compose_handles_empty_profile_and_fields():
    body = cl.compose({}, {"title": "SEO Specialist", "company": None}, "SEO", ["Meningkatkan trafik 120%."])
    assert "SEO Specialist" in body
    assert "perusahaan Anda" in body
    assert "Saya Saya" not in body
    assert " tahun " not in body
    assert "Saya, dengan pengalaman di bidang SEO" in body


def test_compose_with_years_and_name():
    body = cl.compose({"nama": "Budi", "email": "b@x.id", "telepon": "+62", "tahun_pengalaman": 2},
                      {"title": "SEO", "company": "PT A"}, "SEO", [])
    assert "pengalaman sekitar 2 tahun" in body
    assert "Budi" in body and "b@x.id" in body
