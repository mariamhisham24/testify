"""Arabic PDF report tests (2026-12-26 redesign + localization).

The Arabic report must be a genuinely Arabic document: localized
chrome, verdict, coverage, score explanations, fix-first and
finding labels, translated finding titles for known engine
templates, and correct shaping/RTL segment order. The English
report keeps its wording and structure.
"""

from __future__ import annotations

import unicodedata

import pytest

from app.report import i18n
from app.report.pdf import (
    _breakdown_lines,
    _shape_rtl_fallback,
    generate_report_pdf,
    shape_arabic,
)


def _finding(**over):
    base = {
        "id": "bug-1",
        "persona": "double_clicker",
        "title": "Double-click on 'Place Order' created duplicate "
                 "submissions",
        "severity": "critical",
        "category": "functional",
        "viewport": "1440px",
        "page_url": "https://example.com/checkout",
        "selector": "#place-order-btn",
        "repro_steps": ["Open checkout",
                        "Double-click 'Place Order'"],
        "evidence": {"kind": "duplicate_submission",
                     "duplicate_post_count": 2},
        "rag_citation": "Idempotency standard",
        "citation_source": "standard",
        "fix_snippet": "button.disabled = true;",
        "screenshot_path": None,
        "verified_2_of_2": True,
        "instance_count": 1,
    }
    base.update(over)
    return base


def _report(lang):
    findings = [
        _finding(),
        _finding(
            id="bug-2", persona="ux_auditor", severity="medium",
            category="ux",
            title="Dead control: 'Apply Coupon' does nothing when "
                  "clicked",
            selector="#apply-coupon-btn",
            evidence={"kind": "dead_control"}),
    ]
    return {
        "scan_id": "scan-1",
        "lang": lang,
        "target_url": "https://example.com/",
        "mode": "safe_live",
        "status": "completed",
        "generated_at": "2026-12-26T13:00:00+00:00",
        "health_score": 26,
        "clarity_score": 78,
        "score_breakdown": {
            "health": {"deductions": {
                "functional": {"findings": 3, "deduction": 41.6,
                               "cap": 60}},
                "total_deduction": 74},
            "clarity": {"deductions": {
                "ux": {"findings": 3, "deduction": 14.2, "cap": 50}},
                "total_deduction": 22},
            "load": {"breaking_point_vus": 10, "max_vus_tested": 15,
                     "health_deduction": 25},
        },
        "summary_verdict": "Verified bugs found; load held to 10 VU.",
        "coverage": {"level": "limited", "pages_audited": 3,
                     "pages_attempted": 4, "elements_seen": 128,
                     "blocked_reason": "some_pages_unreachable"},
        "pages_visited": ["https://example.com/",
                          "https://example.com/checkout"],
        "candidates_found": 10,
        "discarded_count": 2,
        "load": {
            "verdict": "Held steady up to 10 concurrent users; "
                       "errors crossed 5% at 15 concurrent users "
                       "(67% errors). Test aborted early to protect "
                       "the target after errors passed 25%.",
            "breaking_point_vus": 10, "p95_latency_ms": 812,
            "error_rate": 0.667,
            "steps": [{"vus": 15, "requests": 60,
                       "error_rate": 0.667, "p95_ms": 812,
                       "aborted": True}],
        },
        "findings": findings,
        "counts": {"total": 2, "instances": 2,
                   "functional_groups": 1, "functional_instances": 1,
                   "ux_groups": 1, "ux_instances": 1,
                   "by_severity": {"critical": 1, "medium": 1},
                   "by_persona": {"double_clicker": 1,
                                  "ux_auditor": 1}},
        "persona_outcomes": [
            {"persona": "flaky_network", "pages_count": 2,
             "verified_findings": 0,
             "reason": "Search exercised under network failure; "
                       "UI recovered or showed an error state"},
        ],
        "triage": {"records": [{
            "finding_title": findings[0]["title"],
            "user_impact": "Customers can be charged or ordered "
                           "twice."}]},
        "unverified_suggestions": [{
            "title": "Hero feels crowded", "detail": "Vision note",
            "severity": "info", "verified": False}],
    }


def _pdf_text(tmp_path, lang):
    pypdf = pytest.importorskip("pypdf")
    pytest.importorskip("reportlab")
    path = tmp_path / f"report-{lang}.pdf"
    info = generate_report_pdf(_report(lang), path,
                               storage_root=tmp_path,
                               annotate_dir=tmp_path / "ann")
    text = "\n".join(
        page.extract_text() or ""
        for page in pypdf.PdfReader(str(path)).pages)
    return info, text


def _logical(text: str) -> str:
    """Reconstruct logical-order Arabic from extracted visual text:
    NFKC unshapes presentation forms; reversing token order and
    each token's characters undoes the visual RTL layout (phrases
    asserted here avoid lam-alef ligatures)."""
    normalized = unicodedata.normalize("NFKC", text)
    lines = []
    for line in normalized.splitlines():
        tokens = line.split()
        lines.append(" ".join(t[::-1] for t in reversed(tokens)))
    return "\n".join(lines)


# ------------------------------------------------------------------ i18n

def test_string_tables_have_identical_keys():
    assert set(i18n._STRINGS["en"]) == set(i18n._STRINGS["ar"])


def test_normalize_lang():
    assert i18n.normalize_lang("ar") == "ar"
    assert i18n.normalize_lang("ar-EG") == "ar"
    assert i18n.normalize_lang("AR") == "ar"
    assert i18n.normalize_lang("en") == "en"
    assert i18n.normalize_lang(None) == "en"
    assert i18n.normalize_lang("fr") == "en"


@pytest.mark.parametrize("title,expected_part", [
    ("Double-click on 'Place Order' created duplicate submissions",
     "النقر المزدوج"),
    ("Dead control: 'Apply Coupon' does nothing when clicked",
     "عنصر تحكم معطّل"),
    ("Negative quantity accepted and produces a negative total",
     "كمية سالبة"),
    ("Horizontal overflow of 84px at 390px viewport", "تجاوز أفقي"),
    ("Text contrast 2.85:1 below WCAG 4.5:1 minimum", "تباين النص"),
    ("Broken internal link: /returns returns HTTP 404",
     "رابط داخلي مكسور"),
    ("Missing security headers: X-Frame-Options, "
     "Content-Security-Policy", "ترويسات أمان مفقودة"),
    ("Image without alt attribute", "صورة دون نص بديل"),
    ("Search query is reflected as raw HTML (markup injection / "
     "XSS hole)", "HTML خام"),
    ("Keyboard focus trap: Tab cannot move past '#menu'", "مصيدة"),
])
def test_finding_title_translation(title, expected_part):
    translated = i18n.translate_finding_title(title)
    assert translated is not None
    assert expected_part in translated


def test_finding_title_keeps_label_and_group_suffix():
    translated = i18n.translate_finding_title(
        "Text contrast 2.85:1 below WCAG 4.5:1 minimum"
        " — 6 instances on 3 page(s)")
    assert "2.85:1" in translated
    assert "6 حالة في 3 صفحة" in translated
    dead = i18n.translate_finding_title(
        "Dead control: 'Apply Coupon' does nothing when clicked")
    assert "Apply Coupon" in dead  # label verbatim


def test_unknown_title_falls_back_to_original():
    assert i18n.translate_finding_title(
        "Hero section feels crowded on mobile") is None
    assert i18n.localized_title(
        "ar", "Hero section feels crowded") == \
        "Hero section feels crowded"
    assert i18n.localized_title(
        "en", "Dead control: 'X' does nothing when clicked") == \
        "Dead control: 'X' does nothing when clicked"


def test_persona_reason_load_verdict_and_impact_translation():
    assert "البحث" in i18n.persona_reason_ar(
        "Search exercised under network failure; UI recovered or "
        "showed an error state")
    assert i18n.persona_reason_ar("Something unheard of") is None
    verdict = i18n.load_verdict_ar(
        "Held steady up to 10 concurrent users; errors crossed 5% "
        "at 15 concurrent users (67% errors). Test aborted early "
        "to protect the target after errors passed 25%.")
    assert verdict is not None and "مستخدم متزامن" in verdict
    assert "مرتين" in i18n.user_impact_ar(
        "Customers can be charged or ordered twice.")


def test_breakdown_lines_localized_and_english_unchanged():
    breakdown = {"health": {"deductions": {
        "functional": {"findings": 3, "deduction": 41.6,
                       "cap": 60}}}}
    english = _breakdown_lines(breakdown)
    assert english == [
        "Health −41.6 from Functional (3 verified findings, "
        "diminishing returns, cap 60)"]
    arabic = _breakdown_lines(breakdown, lang="ar")
    assert "الصحة" in arabic[0] and "٤١٫٦" in arabic[0]
    assert "وظيفية" in arabic[0]


# ---------------------------------------------------------------- shaping

def test_shape_arabic_dominant_segment_order():
    title = i18n.translate_finding_title(
        "Double-click on 'Place Order' created duplicate "
        "submissions")
    shaped = shape_arabic(title)
    # Latin label survives; Arabic is presentation-form shaped.
    assert "Place Order" in shaped
    assert any("\ufe70" <= ch <= "\ufeff" for ch in shaped)
    # Visual order: the label sits between the two Arabic segments,
    # with the sentence's last word at the visual left edge.
    assert shaped.index("Place Order") > 0
    fallback = _shape_rtl_fallback(title)
    assert "Place Order" in fallback
    assert any("\ufe70" <= ch <= "\ufeff" for ch in fallback)


def test_shape_english_with_arabic_label_keeps_ltr_order():
    shaped = shape_arabic("Button 'اشتري الآن' is dead")
    assert shaped.startswith("Button ")
    assert shaped.endswith(" is dead")


# --------------------------------------------------------------------- pdf

def test_arabic_pdf_is_genuinely_arabic(tmp_path):
    info, text = _pdf_text(tmp_path, "ar")
    assert info["pages"] > 1
    logical = _logical(text)
    normalized = unicodedata.normalize("NFKC", text)
    for phrase in (
            "تقرير الفحص",          # cover kicker
            "مشكلة حرجة واحدة",     # verdict headline
            "الصحة", "الوضوح", "التغطية", "المشاكل الموثقة",
            "هذه الدرجات",          # why these scores
            "مجموعات المشاكل الموثقة",
            "النقر المزدوج",        # translated finding title
            "إثبات المشكلة",        # proof heading
            "الدليل",               # evidence heading
            "ملخص الفحص",
            "حكم الحمل",
    ):
        # Extractors differ on RTL token order; accept the phrase
        # in logical reconstruction or as its visual (reversed)
        # form in the shaped text.
        assert (phrase in normalized or phrase in logical
                or phrase[::-1] in normalized), phrase
    # English chrome must not leak into the Arabic report.
    for english in ("Fix these first", "Why these scores",
                    "Coverage: LIMITED", "Verified issue groups",
                    "Scan summary", "Proof of concept — reproduced"):
        assert english not in text, english
    # Evidence/repro record stays verbatim (labelled in Arabic).
    assert "Open checkout" in text
    assert "duplicate_submission" in text
    assert "Place Order" in text


def test_english_pdf_unchanged_wording(tmp_path):
    info, text = _pdf_text(tmp_path, "en")
    assert info["pages"] > 1
    for needle in (
            "SCAN REPORT",
            "1 critical problem needs fixing first",
            "HEALTH", "CLARITY", "COVERAGE", "VERIFIED ISSUES",
            "Why these scores",
            "Fix these first",
            "Coverage: LIMITED — read scores with care",
            "Double-click on 'Place Order' created duplicate "
            "submissions",
            "Proof of concept — reproduced 2/2",
            "Scan summary",
            "Load verdict",
            "Page 1",
    ):
        assert needle in text, needle
    # No Arabic chrome in the English report.
    assert "التغطية" not in _logical(text)


def test_router_accepts_lang_param():
    import inspect

    from app.report.router import download_report_pdf

    params = inspect.signature(download_report_pdf).parameters
    assert "lang" in params
    assert params["lang"].default == "en"


def test_arabic_indic_digits_everywhere_in_chrome():
    # 2026-12-27 decision: one number system in Arabic mode.
    assert i18n.ar_digits("26/100 · 2/2 · 41.6 · 67%") == \
        "٢٦/١٠٠ · ٢/٢ · ٤١٫٦ · ٦٧٪"
    # Technical metric name and URLs stay Latin.
    assert i18n.ar_digits("p95 812 https://example.com/2") == \
        "p95 ٨١٢ https://example.com/2"
    strings = i18n.strings_for("ar")
    assert "٢/٢" in strings.t("footer")
    assert i18n.mode_label("ar", "safe_live").startswith("Safe Live")
    assert i18n.mode_label("en", "safe_live") == "Safe Live"
    assert i18n.persona_label("en", "double_clicker") == \
        "Double Clicker"
    assert i18n.status_label("en", "completed") == "Completed"
