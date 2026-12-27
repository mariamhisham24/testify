"""Round 5 regressions (2026-12-26): bidi block-isolate, fixture
CSP, self-inflicted error attribution, requirement mapping,
report weight/cover, duplicate-CTA action kinds."""

from __future__ import annotations

from types import SimpleNamespace

from PIL import Image

from app.engine.coverage import detect_blocked_reason
from app.engine.dom import (
    BidiCandidate, BoundingBox, InteractiveElement, PageSnapshot,
    analyze_snapshot, duplicate_cta_groups)
from app.engine.personas import _meaningful_error_texts
from app.report.pdf import _dedupe_summary, generate_report_pdf
from app.requirements.core import evaluate_coverage, extract_criteria
from fixtures.run_matrix import SECURITY_HEADERS
from fixtures.sites import SITES


def _snapshot(**overrides) -> PageSnapshot:
    base = dict(
        url="http://localhost:3001/", title="t", lang="ar", dir="rtl",
        viewport_width=390, viewport_height=844, scroll_width=390,
        body_text_sample="متجر",
        elements=(), bidi_candidates=(),
    )
    base.update(overrides)
    return PageSnapshot(**base)


def _bidi_kinds(cand: BidiCandidate) -> set[str]:
    snap = _snapshot(bidi_candidates=(cand,))
    return {i.kind for i in analyze_snapshot(snap)}


# 1) Bug 15: Chrome computes unicode-bidi: isolate for block boxes.
def test_bidi_block_isolate_still_fires():
    # Exact demo shape: <p id="support-phone"> in RTL, computed
    # direction rtl + unicode-bidi isolate + display block.
    cand = BidiCandidate(
        "#support-phone", "Support: +20 100 123 4567", "phone",
        "rtl", "isolate", tag="p", display="block")
    assert "bidi_number" in _bidi_kinds(cand)
    # Number-only block paragraph in RTL also reverses groups.
    cand2 = BidiCandidate(
        "#phone", "+20 100 123 4567", "phone",
        "rtl", "isolate", tag="p", display="block")
    assert "bidi_number" in _bidi_kinds(cand2)


def test_bidi_proper_isolation_stays_silent():
    # <span dir="ltr">+20 ...</span> (clean/RTL fixtures).
    assert "bidi_number" not in _bidi_kinds(BidiCandidate(
        "span", "+20 100 123 4567", "phone",
        "ltr", "isolate", tag="span", display="inline"))
    # <bdi>+20 ...</bdi>
    assert "bidi_number" not in _bidi_kinds(BidiCandidate(
        "bdi", "+20 100 123 4567", "phone",
        "rtl", "isolate", tag="bdi", display="inline"))
    # Inline isolate around a whole sentence does NOT isolate the
    # number inside it.
    assert "bidi_number" in _bidi_kinds(BidiCandidate(
        "span", "اتصل بنا على +20 100 123 4567 الآن", "phone",
        "rtl", "isolate", tag="span", display="inline"))


# 2) Fixture CSP must not block the fixtures' own inline CSS/JS,
#    and the SPA shell (2 elements, short text) is not "blocked".
def test_fixture_csp_allows_own_inline_code():
    csp = SECURITY_HEADERS["Content-Security-Policy"]
    assert "script-src 'unsafe-inline'" in csp
    assert "style-src 'unsafe-inline'" in csp
    assert "clean" in SITES and "spa" in SITES


def test_spa_rendered_page_not_blocked():
    assert detect_blocked_reason(
        http_status=200, requested_url="http://127.0.0.1/",
        final_url="http://127.0.0.1/", title="SPA Fixture",
        body_text=("SPA Fixture Home Rendered by JavaScript after "
                   "load. About this app Counter Increase counter "
                   "Count 0"),
        elements_seen=2) is None
    # The un-rendered shell (CSP-blocked script) IS near-empty:
    # that was the honest signal pointing at the fixture CSP.
    assert detect_blocked_reason(
        http_status=200, requested_url="http://127.0.0.1/",
        final_url="http://127.0.0.1/", title="SPA Fixture",
        body_text="", elements_seen=0) == "near_empty_page"


def test_browser_network_noise_not_page_error():
    records = [
        SimpleNamespace(text="Failed to load resource: the server "
                             "responded with a status of 500"),
        SimpleNamespace(text="Failed to load resource: "
                             "net::ERR_INTERNET_DISCONNECTED"),
        SimpleNamespace(text="ResizeObserver loop limit exceeded"),
        SimpleNamespace(text="TypeError: data.error is undefined"),
    ]
    assert _meaningful_error_texts(records) == [
        "TypeError: data.error is undefined"]


# 3) Requirement mapping: corrupted state must not fail REQ-2.
PRD = """# Broken Store PRD
- Customers must never create duplicate orders by double submit.
- The checkout total must show before placing the order.
- Refunds must be processed within 3 business days.
"""


def test_coverage_req2_pass_despite_corrupted_state_finding():
    criteria, meta = extract_criteria(PRD, settings=SimpleNamespace())
    result = evaluate_coverage(
        criteria,
        verified_findings=[
            {"title": "Corrupted state shown after rapid navigation "
                      "('NaN' visible to the user)",
             "persona": "impatient_nav",
             "evidence": {"kind": "corrupted_state"}},
            {"title": "Double-click created duplicate submissions",
             "persona": "double_clicker",
             "evidence": {"kind": "duplicate_submission"}},
        ],
        persona_outcomes=[{"persona": "double_clicker"},
                          {"persona": "impatient_nav"},
                          {"persona": "ux_auditor"}],
        pages_visited=["http://localhost:3001/",
                       "http://localhost:3001/checkout"],
        extraction_meta=meta)
    statuses = {c["id"]: c["status"] for c in result["criteria"]}
    assert statuses == {"REQ-1": "fail", "REQ-2": "pass",
                        "REQ-3": "not_tested"}
    assert result["counts"] == {"pass": 1, "fail": 1,
                                "not_tested": 1}
    # Honest extraction labelling: which half is missing.
    assert meta["method"] == "deterministic_fallback"
    assert meta["llm_model_configured"] is False
    assert meta["groq_key_configured"] is False


def test_coverage_req2_fails_on_negative_total():
    criteria, _meta = extract_criteria(PRD, settings=SimpleNamespace())
    result = evaluate_coverage(
        criteria,
        verified_findings=[
            {"title": "Negative quantity accepted and produces a "
                      "negative total",
             "persona": "input_fuzzer",
             "evidence": {"kind": "negative_quantity"}}],
        persona_outcomes=[{"persona": "input_fuzzer"}],
        pages_visited=["http://localhost:3001/checkout"])
    req2 = next(c for c in result["criteria"] if c["id"] == "REQ-2")
    assert req2["status"] == "fail"


# 5) Duplicate CTA: header sign-in link vs login submit button.
def _el(**kw) -> InteractiveElement:
    base = dict(tag="button", selector="#x", name="Sign in",
                text="Sign in", type="button", display="block",
                region="main", visible=True,
                box=BoundingBox(x=0, y=100, width=120, height=44,
                                right=120, bottom=144))
    base.update(kw)
    return InteractiveElement(**base)


def test_duplicate_cta_link_vs_submit_not_grouped():
    header_link = _el(tag="a", selector="header a", href="/login",
                      type="", region="header",
                      box=BoundingBox(x=0, y=10, width=80, height=36,
                                      right=80, bottom=46))
    submit = _el(tag="button", selector="#login-submit",
                 type="submit", region="main")
    assert duplicate_cta_groups([header_link, submit],
                                viewport_height=900) == []


def test_duplicate_cta_same_action_still_grouped():
    a = _el(selector="#signup-cta-1", name="Sign Up", text="Sign Up",
            region="header",
            box=BoundingBox(x=0, y=10, width=100, height=40,
                            right=100, bottom=50))
    b = _el(selector="#signup-cta-2", name="Sign Up", text="Sign Up",
            region="main",
            box=BoundingBox(x=0, y=200, width=100, height=40,
                            right=100, bottom=240))
    groups = duplicate_cta_groups([a, b], viewport_height=900)
    assert len(groups) == 1 and len(groups[0][1]) == 2


# 4) Report: cover labels, dedupe, screenshot cap + weight.
def test_dedupe_summary_drops_repeated_lines():
    verdict = (
        "23 verified issue group(s) across 2 page(s). "
        "Health 26/100, Clarity 78/100. "
        "Health reflects functional checks on audited pages only. "
        "We couldn't fully check this site — scores reflect only "
        "what we could see.")
    out = _dedupe_summary(verdict, coverage_level="limited")
    assert "Health reflects" not in out
    assert "couldn't fully check" not in out
    assert "23 verified" in out


def _report(tmp_path, n_findings=23):
    shot = tmp_path / "shot.png"
    Image.new("RGB", (1440, 900), (200, 210, 220)).save(shot)
    severities = ["critical", "high", "medium", "low"]
    findings = [{
        "id": f"bug-{i}", "title": f"Finding number {i} is broken",
        "persona": "double_clicker", "severity": severities[i % 4],
        "category": "functional", "viewport": "1440px",
        "page_url": "http://localhost:3001/",
        "selector": f"#el-{i}",
        "repro_steps": ["Open the page", "Click the control",
                        "Observe the failure"],
        "evidence": {"kind": "dead_control", "detail": "x" * 80},
        "fix_snippet": "button.disabled = true; // guard",
        "screenshot_path": str(shot),
    } for i in range(n_findings)]
    return {
        "target_url": "http://localhost:3001/", "mode": "safe_live",
        "status": "completed", "health_score": 26,
        "clarity_score": 78,
        "coverage": {"level": "limited", "pages_audited": 2,
                     "pages_attempted": 4, "elements_seen": 60,
                     "blocked_reason": "discovery_capped",
                     "discovery_capped": True, "queued_pages": 2},
        "counts": {"total": n_findings, "instances": n_findings,
                   "by_severity": {"high": 6}, "by_persona": {}},
        "summary_verdict": (
            f"{n_findings} verified issue group(s). "
            "Health reflects functional checks on audited pages only."),
        "pages_visited": ["http://localhost:3001/"],
        "findings": findings,
    }


def test_pdf_weight_pages_and_labels(tmp_path):
    pypdf = __import__("pytest").importorskip("pypdf")
    info = generate_report_pdf(
        _report(tmp_path), tmp_path / "report.pdf",
        storage_root=tmp_path, annotate_dir=tmp_path / "ann")
    assert info["annotated_screenshots"] <= 8
    assert info["screenshots_omitted"] == 23 - info[
        "annotated_screenshots"]
    assert info["size_bytes"] < 1_500_000
    assert info["pages"] < 18
    text = "\n".join(
        page.extract_text() or ""
        for page in pypdf.PdfReader(
            str(tmp_path / "report.pdf")).pages)
    assert "VERIFIED ISSUES / 100" not in text
    assert "COVERAGE / 100" not in text
    # 2026-12-26 redesign: score cards show label, big number,
    # bar, then "/ 100" as the card detail line.
    assert "HEALTH" in text and "/ 100" in text
    assert text.count(
        "Health reflects functional checks on audited pages only") == 1


def test_pdf_arabic_lang_verdict(tmp_path):
    pypdf = __import__("pytest").importorskip("pypdf")
    report = _report(tmp_path, n_findings=2)
    report["lang"] = "ar"
    info = generate_report_pdf(
        report, tmp_path / "report-ar.pdf",
        storage_root=tmp_path, annotate_dir=tmp_path / "ann-ar")
    assert info["pages"] >= 1
    text = "\n".join(
        page.extract_text() or ""
        for page in pypdf.PdfReader(
            str(tmp_path / "report-ar.pdf")).pages)
    # Shaped Arabic extracts as presentation forms; at minimum
    # Arabic codepoints must be present (not dropped/replaced).
    assert any("؀" <= ch <= "ۿ" or "ﭐ" <= ch <= "﻿"
               for ch in text)
