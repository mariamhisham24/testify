"""2026-12-26 strengthening round: storage discipline, new checks,
security auditor, requirement coverage, SARIF/CI exports."""

from __future__ import annotations

import asyncio
import io
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from app.engine.dom import (
    BidiCandidate, DuplicateId, HeadingInfo, PageSnapshot,
    TruncatedText, analyze_snapshot)
from app.engine.runner import PageHandle, _compress_evidence
from app.engine.security_checks import security_findings
from app.report.exports import ci_summary, sarif_export
from app.requirements.core import (
    evaluate_coverage, extract_criteria,
    extract_criteria_deterministic)


def _snapshot(**overrides) -> PageSnapshot:
    base = dict(
        url="http://localhost:3001/", title="t", lang="en", dir="ltr",
        viewport_width=1440, viewport_height=900, scroll_width=1440,
        body_text_sample="hello world this is a page",
        elements=(), headings=(), duplicate_ids=(), truncated=(),
        bidi_candidates=(),
    )
    base.update(overrides)
    return PageSnapshot(**base)


def test_dom_new_kinds():
    snap = _snapshot(
        headings=(HeadingInfo(1, "h1", "Title"),
                  HeadingInfo(3, "h3", "Skipped")),
        duplicate_ids=(DuplicateId("promo", 2, ("#promo", "#promo")),),
        truncated=(TruncatedText("#strip", "Long clipped promo text",
                                 300, 150),),
    )
    kinds = {i.kind for i in analyze_snapshot(snap)}
    assert {"heading_order", "duplicate_id", "truncated_text"} <= kinds


def test_bidi_only_when_rtl_without_isolation():
    cand = BidiCandidate("#phone", "Support: +20 100 123 4567",
                         "phone", "rtl", "normal")
    rtl = _snapshot(dir="rtl", lang="ar", bidi_candidates=(cand,))
    assert "bidi_number" in {i.kind for i in analyze_snapshot(rtl)}
    isolated = BidiCandidate("#phone", "+20 100 123 4567", "phone",
                             "ltr", "isolate")
    rtl_ok = _snapshot(dir="rtl", lang="ar",
                       bidi_candidates=(isolated,))
    assert "bidi_number" not in {
        i.kind for i in analyze_snapshot(rtl_ok)}


def test_evidence_compression_caps_size():
    img = Image.new("RGB", (2400, 1600), (200, 30, 30))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95)
    out = _compress_evidence(buf.getvalue())
    assert len(out) <= 350_000
    with Image.open(io.BytesIO(out)) as check:
        assert check.width <= 1100


def test_screenshot_dedupes_by_hash(tmp_path):
    img = Image.new("RGB", (800, 600), (10, 120, 200))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    raw = buf.getvalue()

    class FakePage:
        async def screenshot(self, **_kw):
            return raw

    runner = SimpleNamespace(storage_dir=tmp_path)
    handle = PageHandle(runner=runner, context=None, page=FakePage(),
                        viewport=SimpleNamespace(name="desktop"))
    first = asyncio.run(handle.screenshot("audit-desktop"))
    second = asyncio.run(handle.screenshot("audit-mobile"))
    assert first == second
    files = list(tmp_path.glob("evidence-*.jpg"))
    assert len(files) == 1


def test_security_findings_passive():
    findings = security_findings(
        page_url="https://example.com/",
        headers={},
        set_cookies=["session=abc; Path=/"],
        resource_urls=["http://cdn.example.com/x.js"],
        script_texts={"/config.js": 'api_key: "abcdefghijklmnopqrstuv"'},
    )
    kinds = {f.evidence["kind"] for f in findings}
    assert kinds == {"missing_security_headers", "cookie_flags",
                     "mixed_content", "exposed_secret"}
    # Secret value never recorded anywhere in the finding.
    blob = json.dumps([f.model_dump(mode="json") for f in findings])
    assert "abcdefghijklmnopqrstuv" not in blob
    assert all(f.persona.value == "security_auditor" for f in findings)


def test_security_clean_headers_no_findings():
    findings = security_findings(
        page_url="https://example.com/",
        headers={
            "content-security-policy": "default-src 'self'",
            "x-content-type-options": "nosniff",
            "referrer-policy": "no-referrer",
            "strict-transport-security": "max-age=31536000",
            "x-frame-options": "DENY",
        },
        set_cookies=["session=abc; Path=/; HttpOnly; Secure; "
                     "SameSite=Lax"],
        resource_urls=["https://cdn.example.com/x.js"],
        script_texts={"/app.js": "console.log('hi')"},
    )
    assert findings == []


PRD = """# Store PRD
- Customers must never create duplicate orders by double submit.
- The checkout total must show before placing the order.
- Refunds must be processed within 3 business days.
Some prose without requirements.
"""


def test_requirement_extraction_deterministic():
    criteria = extract_criteria_deterministic(PRD)
    assert len(criteria) == 3
    assert criteria[0].id == "REQ-1"


def test_requirement_coverage_fail_pass_not_tested():
    criteria, meta = extract_criteria(PRD, settings=SimpleNamespace())
    assert meta["method"] == "deterministic_fallback"
    result = evaluate_coverage(
        criteria,
        verified_findings=[{
            "title": "Double-click created duplicate submissions",
            "persona": "double_clicker",
            "evidence": {"kind": "duplicate_submission"},
        }],
        persona_outcomes=[{"persona": "double_clicker"},
                          {"persona": "impatient_nav"}],
        pages_visited=["http://localhost:3001/",
                       "http://localhost:3001/checkout"],
        extraction_meta=meta,
    )
    statuses = {c["id"]: c["status"] for c in result["criteria"]}
    assert statuses == {"REQ-1": "fail", "REQ-2": "pass",
                        "REQ-3": "not_tested"}
    assert result["counts"] == {"pass": 1, "fail": 1, "not_tested": 1}


def test_requirement_extraction_groq_structured_and_fallback():
    def fake_client(_payload):
        return {"choices": [{"message": {"content": json.dumps({
            "criteria": [{
                "id": "X", "text": "Orders must not duplicate",
                "kind": "functional", "source_quote": "must not",
            }]})}}]}

    settings = SimpleNamespace(GROQ_API_KEY="present",
                               LLM_MODEL="test-model")
    criteria, meta = extract_criteria(
        PRD, settings=settings, client=fake_client)
    assert meta["method"] == "groq_structured_output"
    assert criteria[0].id == "REQ-1"

    def broken_client(_payload):
        raise RuntimeError("down")

    criteria, meta = extract_criteria(
        PRD, settings=settings, client=broken_client)
    assert meta["method"] == "deterministic_fallback"
    assert len(criteria) == 3


def test_sarif_and_ci_summary():
    report = {
        "target_url": "https://example.com/",
        "health_score": 40, "clarity_score": 70,
        "coverage": {"level": "full"},
        "findings": [{
            "title": "Missing security headers: CSP",
            "persona": "security_auditor", "severity": "high",
            "category": "security", "page_url": "https://example.com/",
            "repro_steps": ["Open the page", "Inspect headers"],
            "evidence": {"kind": "missing_security_headers",
                         "knowledge_pack": "security-headers-cookies"},
            "verified_2_of_2": True, "instance_count": 1,
        }],
        "requirement_coverage": {"counts": {"pass": 1, "fail": 1,
                                            "not_tested": 1}},
    }
    sarif = sarif_export(report)
    assert sarif["version"] == "2.1.0"
    result = sarif["runs"][0]["results"][0]
    assert result["level"] == "error"
    assert "Proof of concept" in result["message"]["text"]
    summary = ci_summary(report)
    assert summary["passed"] is False
    assert len(summary["reasons"]) == 2
    blocked = ci_summary({**report, "findings": [],
                          "coverage": {"level": "blocked"},
                          "requirement_coverage": None})
    assert blocked["passed"] is False


def test_retention_sweeps_legacy_report_cache(tmp_path):
    from app.retention import cleanup_old_artifacts

    old = tmp_path / "reports" / "scan-old"
    old.mkdir(parents=True)
    (old / "report.pdf").write_bytes(b"x" * 10)
    fresh = tmp_path / "reports" / "scan-new"
    fresh.mkdir(parents=True)
    (fresh / "report.pdf").write_bytes(b"x" * 10)
    past = time.time() - 40 * 86400
    os.utime(old, (past, past))
    settings = SimpleNamespace(
        SCAN_STORAGE_DIR=str(tmp_path),
        ARTIFACT_RETENTION_DAYS=30,
        LIVE_FRAME_RETENTION_HOURS=24,
        EMAIL_OUTBOX_DIR=str(tmp_path / "outbox"),
    )
    result = cleanup_old_artifacts(settings)
    assert not old.exists()
    assert fresh.exists()
    assert result.get("report_cache_dirs", 0) >= 1


def test_pdf_generated_as_bytes_no_cache(tmp_path):
    from app.report.pdf import generate_report_pdf_bytes

    report = {
        "target_url": "http://localhost:3001/", "mode": "safe_live",
        "status": "completed", "health_score": 50,
        "clarity_score": 60, "summary_verdict": "ok",
        "coverage": {"level": "full", "pages_audited": 1,
                     "pages_discovered": 1},
        "pages_visited": ["http://localhost:3001/"],
        "findings": [], "counts": {"total": 0, "instances": 0},
        "persona_outcomes": [], "unverified_suggestions": [],
        "requirement_coverage": {
            "criteria": [{
                "id": "REQ-1", "text": "No duplicate orders",
                "kind": "functional", "status": "fail",
                "check": "double-submit probe",
                "evidence": "Verified 2/2 finding: duplicate",
            }],
            "counts": {"pass": 0, "fail": 1, "not_tested": 0},
            "total": 1, "extraction_method": "deterministic_fallback",
        },
    }
    pdf_bytes, _info = generate_report_pdf_bytes(
        report, storage_root=str(tmp_path))
    assert pdf_bytes.startswith(b"%PDF")
    assert list(tmp_path.rglob("*.pdf")) == []


def test_hybrid_rank_rewrite_and_provenance():
    from app.rag.advanced import hybrid_rank, rewrite_query

    expanded, added = rewrite_query("cookie flags missing")
    assert "httponly" in added
    candidates = [
        {"title": "Generic page speed", "content": "load faster",
         "score": 0.80},
        {"title": "Knowledge pack: security headers, cookies",
         "content": "HttpOnly SameSite Secure cookie flags",
         "score": 0.55},
    ]
    ranked = hybrid_rank("cookie flags missing", candidates)
    assert ranked[0]["title"].startswith("Knowledge pack")
    assert ranked[0]["retrieval"]["method"] == \
        "hybrid_vector_bm25_rerank"
    assert "httponly" in ranked[0]["matched_terms"]


def test_retrieval_evaluation_metrics():
    from app.rag.advanced import evaluate_retrieval

    result = evaluate_retrieval(
        [{"query": "a", "expected_title_contains": "alpha"},
         {"query": "b", "expected_title_contains": "beta"}],
        lambda q: [{"title": "Alpha chunk"}, {"title": "Beta chunk"}],
        k=3)
    assert result["hit@3"] == 1.0
    assert result["mrr"] == 0.75


def test_triage_deterministic_and_groq_retry():
    from app.triage.core import triage_finding, triage_findings

    finding = {
        "title": "Cookie 'session' missing flags (no HttpOnly)",
        "persona": "security_auditor", "severity": "medium",
        "evidence": {"kind": "cookie_flags"},
        "repro_steps": ["Open", "Inspect"],
    }
    record = triage_finding(finding, settings=SimpleNamespace())
    assert record.method == "deterministic_fallback"
    assert "HttpOnly" in record.fix_guidance

    calls = {"n": 0}

    def flaky_client(_payload):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"choices": [{"message": {"content": "{}"}}]}
        return {"choices": [{"message": {"content": json.dumps({
            "finding_title": "x", "severity": "high",
            "root_cause_hypothesis": "flags not set",
            "user_impact": "session theft risk",
            "fix_guidance": "set HttpOnly and SameSite",
            "confidence": 0.9})}}]}

    settings = SimpleNamespace(GROQ_API_KEY="present",
                               LLM_MODEL="test-model")
    record = triage_finding(finding, settings=settings,
                            client=flaky_client)
    assert record.method == "groq_structured_output"
    assert record.severity == "high"
    assert calls["n"] == 2  # validation retry happened

    summary = triage_findings([finding], settings=SimpleNamespace())
    assert summary["severity_agreement"]["rate"] == 1.0


def test_regression_compare_new_fixed_still():
    from app.scans.regression import compare_scans

    current = [
        {"persona": "ux_auditor", "title": "Low contrast — 2 instances"},
        {"persona": "double_clicker", "title": "Duplicate orders"},
    ]
    previous = [
        {"persona": "ux_auditor", "title": "Low contrast — 5 instances"},
        {"persona": "rtl_breaker", "title": "Overflow 251px"},
    ]
    result = compare_scans(current, previous,
                           previous_scan_id="prev-1")
    assert result["counts"] == {"new": 1, "fixed": 1,
                                "still_broken": 1}


def test_scoring_handles_security_category():
    from app.engine.schemas import (
        Finding, FindingCategory, PersonaName, Severity)
    from app.engine.scoring import compute_scores

    finding = Finding(
        persona=PersonaName.SECURITY_AUDITOR,
        title="Missing security headers: CSP",
        severity=Severity.MEDIUM,
        category=FindingCategory.SECURITY,
        page_url="http://localhost:3001/",
        repro_steps=["Open", "Inspect headers"],
        evidence={"kind": "missing_security_headers"},
        verified_2_of_2=True)
    scores = compute_scores([finding])
    assert scores.health_score < 100
