"""Phase 6 report tests: annotation, data assembly, exports, PDF, API.

API part uses the same SQLite + TestClient pattern as
test_scans_domains_api (JSONB compiled to JSON; pgvector table not
created). Postgres/Neon integration is not proven here.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@compiles(JSONB, "sqlite")
def _jsonb_as_json(_type, _compiler, **_kw):
    return "JSON"


from app.auth.security import get_current_user  # noqa: E402
from app.db.database import Base, get_db  # noqa: E402
from app.db.models import Bug, Scan, User  # noqa: E402
from app.report import router as report_router  # noqa: E402
from app.report.annotate import annotate_screenshot, label_for_finding  # noqa: E402
from app.report.data import report_from_scan, sanitize_evidence, sanitize_url  # noqa: E402
from app.report.exports import (  # noqa: E402
    combined_issues_markdown,
    github_issue_markdown,
    json_export,
    playwright_script,
)
from app.report.pdf import generate_report_pdf  # noqa: E402


def _png(path, size=(800, 600), color=(240, 240, 240)):
    Image.new("RGB", size, color).save(path)
    return path


def _finding(**over):
    base = {
        "id": "bug-1",
        "persona": "ux_auditor",
        "title": "Dead control: 'Apply Coupon' does nothing when clicked",
        "severity": "medium",
        "category": "ux",
        "viewport": "1440px",
        "page_url": "https://example.com/checkout?token=secret123",
        "selector": "#apply-coupon-btn",
        "repro_steps": ["Open checkout", "Click 'Apply Coupon'"],
        "evidence": {"kind": "dead_control",
                     "bbox": {"x": 100, "y": 150, "width": 180, "height": 44}},
        "rag_citation": "Nielsen heuristic 1: visibility of system status",
        "fix_snippet": "button.addEventListener('click', applyCoupon);",
        "screenshot_path": None,
        "verified_2_of_2": True,
    }
    base.update(over)
    return base


def _report(tmp_path, findings=None):
    shot = _png(tmp_path / "shot.png", size=(1440, 900))
    items = findings if findings is not None else [
        _finding(screenshot_path=str(shot)),
        _finding(
            id="bug-2", persona="double_clicker", severity="critical",
            category="functional",
            title="Double-click on 'Place Order' created duplicate submissions",
            selector="#place-order-btn",
            evidence={"duplicate_post_count": 2},
            screenshot_path=str(shot),
        ),
    ]
    return {
        "scan_id": "scan-1",
        "target_url": "https://example.com/",
        "mode": "safe_live",
        "status": "completed",
        "generated_at": "2026-12-24T21:00:00+00:00",
        "health_score": 26,
        "clarity_score": 78,
        "score_breakdown": {
            "health": {"deductions": {
                "functional": {"findings": 3, "deduction": 41.6, "cap": 60}},
                "total_deduction": 74},
            "clarity": {"deductions": {
                "ux": {"findings": 3, "deduction": 14.2, "cap": 50}},
                "total_deduction": 22},
            "load": {"breaking_point_vus": 10, "max_vus_tested": 15,
                     "health_deduction": 25},
        },
        "summary_verdict": "Verified bugs found; load held to 10 VU.",
        "pages_visited": ["https://example.com/"],
        "candidates_found": 10,
        "discarded_count": 0,
        "load": {
            "verdict": "Held steady up to 10 concurrent users.",
            "breaking_point_vus": 10,
            "p95_latency_ms": 812,
            "error_rate": 0.667,
            "steps": [{"vus": 15, "requests": 60, "error_rate": 0.667,
                       "p95_ms": 812, "aborted": True}],
        },
        "findings": items,
        "counts": {"total": len(items),
                   "by_severity": {"critical": 1, "medium": 1},
                   "by_persona": {"double_clicker": 1, "ux_auditor": 1}},
        "unverified_suggestions": [{
            "title": "Hero feels crowded", "detail": "Vision note",
            "severity": "info", "source": "vision_llm_unverified",
            "verified": False,
        }],
    }


# ---------------------------------------------------------------- annotate

def test_annotate_draws_box_at_bbox_and_never_overwrites(tmp_path):
    src = _png(tmp_path / "a.png")
    before = src.read_bytes()
    out = annotate_screenshot(
        src, tmp_path / "out.png", label="DEAD BUTTON", severity="medium",
        bbox={"x": 100, "y": 150, "width": 180, "height": 44},
        viewport_width=800)
    assert out is not None and out.exists()
    assert src.read_bytes() == before  # original untouched
    with Image.open(out) as img:
        # Amber (245,158,11) border pixel on the box top edge.
        assert img.getpixel((150, 150)) == (245, 158, 11)
        # Interior stays clean.
        assert img.getpixel((190, 172)) == (240, 240, 240)


def test_annotate_scales_for_device_pixel_ratio(tmp_path):
    # Screenshot is 2x the CSS viewport: bbox must double.
    src = _png(tmp_path / "a.png", size=(1600, 1200))
    out = annotate_screenshot(
        src, tmp_path / "out.png", label="OVERFLOW", severity="high",
        bbox={"x": 100, "y": 150, "width": 180, "height": 44},
        viewport_width=800)
    with Image.open(out) as img:
        assert img.getpixel((300, 300)) == (239, 68, 68)


def test_annotate_banner_fallback_without_or_offframe_bbox(tmp_path):
    src = _png(tmp_path / "a.png")
    for bbox in (None, {"x": 10, "y": 5000, "width": 100, "height": 40},
                 {"x": "x", "y": 1, "width": 10, "height": 10}):
        out = annotate_screenshot(
            src, tmp_path / "out.png", label="LOW CONTRAST",
            severity="high", bbox=bbox, viewport_width=800)
        with Image.open(out) as img:
            assert img.getpixel((400, 5)) == (239, 68, 68)  # banner strip


def test_annotate_missing_or_corrupt_source_returns_none(tmp_path):
    assert annotate_screenshot(
        tmp_path / "nope.png", tmp_path / "o.png", label="X") is None
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not a png")
    assert annotate_screenshot(bad, tmp_path / "o.png", label="X") is None


def test_label_for_finding_kinds_and_titles():
    assert label_for_finding(_finding()) == "DEAD BUTTON"
    assert label_for_finding(_finding(
        evidence={}, title="Double-click on 'Place Order' created "
        "duplicate submissions")) == "DOUBLE SUBMIT"
    assert label_for_finding(_finding(
        evidence={"kind": "duplicate_cta"}, title="Duplicate CTA")) == "REDUNDANT CTA"
    assert label_for_finding(_finding(
        evidence={}, title="Horizontal overflow of 251px")) == "OVERFLOW"


# -------------------------------------------------------------------- data

def test_sanitize_url_and_evidence_strip_secrets():
    assert sanitize_url("https://example.com/x?token=abc#frag") == \
        "https://example.com/x"
    cleaned = sanitize_evidence({
        "api_key": "sk-live-123",
        "nested": {"authorization": "Bearer abc", "count": 2},
        "url": "https://example.com/a?session=zzz",
    })
    assert cleaned["api_key"] == "[redacted]"
    assert cleaned["nested"]["authorization"] == "[redacted]"
    assert cleaned["nested"]["count"] == 2
    assert "zzz" not in cleaned["url"]


def test_report_from_scan_joins_trace_evidence():
    scan = SimpleNamespace(
        id="s1", target_url="https://example.com/?utm=1", mode="safe_live",
        status="completed", health_score=26, clarity_score=78,
        breaking_point_vus=10, p95_latency_ms=812.0, error_rate=0.667,
        summary_verdict="verdict",
        created_at=datetime(2026, 12, 24, tzinfo=timezone.utc),
        completed_at=datetime(2026, 12, 24, 21, tzinfo=timezone.utc),
        trace_logs=[
            {"type": "bug_evidence", "persona": "ux_auditor",
             "title": "Dead control: 'Apply Coupon' does nothing when clicked",
             "page_url": "https://example.com/checkout?token=x",
             "selector": "#apply-coupon-btn",
             "evidence": {"kind": "dead_control",
                          "bbox": {"x": 1, "y": 2, "width": 3, "height": 4}}},
            {"type": "outcome", "score_breakdown": {"health": {}},
             "pages_visited": ["https://example.com/"],
             "candidates_found": 10, "discarded_count": 0,
             "load_result": {"breaking_point_vus": 10,
                             "peak_p95_ms": 812,
                             "overall_error_rate": 0.667,
                             "verdict": "Held to 10 VU", "steps": []}},
            {"type": "vision",
             "unverified_suggestions": [{"title": "Crowded hero",
                                         "detail": "note"}]},
        ],
        bugs=[SimpleNamespace(
            id="bug-1", persona="ux_auditor",
            title="Dead control: 'Apply Coupon' does nothing when clicked",
            severity="medium", category="ux", viewport="1440px",
            repro_steps=["Open", "Click"], screenshot_path="/storage/a.png",
            annotated_screenshot_path=None, rag_citation="Nielsen 1",
            fix_snippet="fix();", verified_2_of_2=True)],
    )
    report = report_from_scan(scan)
    finding = report["findings"][0]
    assert finding["selector"] == "#apply-coupon-btn"
    assert finding["page_url"] == "https://example.com/checkout"
    assert finding["evidence"]["bbox"]["width"] == 3
    assert report["load"]["breaking_point_vus"] == 10
    assert report["load"]["p95_latency_ms"] == 812
    assert report["unverified_suggestions"][0]["verified"] is False
    assert report["target_url"] == "https://example.com/"


# ----------------------------------------------------------------- exports

def test_playwright_script_is_honest_skeleton():
    script = playwright_script(_finding())
    assert "from '@playwright/test'" in script
    assert "example.com/checkout" in script
    assert "secret123" not in script  # query tokens never exported
    assert "#apply-coupon-btn" in script
    assert "TODO(assertion)" in script
    assert "throw new Error('TODO" in script

    double = playwright_script(_finding(
        persona="double_clicker", selector="#place-order-btn",
        title="Double-click on 'Place Order' created duplicate submissions",
        evidence={}))
    assert ".dblclick()" in double

    fuzz = playwright_script(_finding(
        persona="input_fuzzer", selector="#qty-input",
        title="Negative quantity accepted", evidence={"payload": "-5"}))
    assert '.fill("-5")' in fuzz


def test_github_issues_and_json_export(tmp_path):
    report = _report(tmp_path)
    issue = github_issue_markdown(report["findings"][0])
    assert "Verified 2/2" in issue or "verified 2/2" in issue
    assert "`severity:medium`" in issue
    assert "Steps to reproduce" in issue
    combined = combined_issues_markdown(report)
    assert "Health score:** 26/100" in combined
    assert "Unverified AI suggestions" in combined
    exported = json_export(report)
    assert exported["export_format"] == "testify-scan-json-v1"
    # Server paths reduced to file names in customer JSON.
    assert "/" not in exported["findings"][0]["screenshot_path"]
    assert exported["findings"][0]["screenshot_path"].endswith(".png")


# --------------------------------------------------------------------- pdf

def test_pdf_generation_pages_text_and_arabic(tmp_path):
    pytest.importorskip("reportlab")
    pypdf = pytest.importorskip("pypdf")
    report = _report(tmp_path, findings=[
        _finding(screenshot_path=str(_png(tmp_path / "s1.png",
                                          size=(1440, 900)))),
        _finding(id="bug-2", title="زر معطل لا يعمل عند الضغط عليه",
                 evidence={"kind": "dead_control"},
                 screenshot_path=str(_png(tmp_path / "s2.png",
                                          size=(1440, 900)))),
    ])
    info = generate_report_pdf(
        report, tmp_path / "report.pdf",
        storage_root=tmp_path, annotate_dir=tmp_path / "ann")
    assert info["pages"] and info["pages"] > 1
    assert info["size_bytes"] > 10_000
    assert info["annotated_screenshots"] == 2
    text = "\n".join(
        page.extract_text() or ""
        for page in pypdf.PdfReader(str(tmp_path / "report.pdf")).pages)
    # 2026-12-26 redesign: logo is an image (no TESTIFY text),
    # verdict headline + score cards + fix-first structure.
    for needle in ("SCAN REPORT", "26", "78", "Verified 2/2",
                   "Apply Coupon", "breaking point 10",
                   "Fix these first", "Why these scores",
                   "Unverified AI suggestions", "Page 1",
                   "Generated by Testify"):
        assert needle in text, needle


def test_pdf_skips_traversal_screenshot(tmp_path):
    pytest.importorskip("reportlab")
    secret = tmp_path / "secret.png"
    _png(secret, color=(255, 0, 0))
    storage = tmp_path / "storage"
    storage.mkdir()
    report = _report(tmp_path, findings=[
        _finding(screenshot_path=str(secret))])  # outside storage root
    info = generate_report_pdf(
        report, tmp_path / "report.pdf",
        storage_root=storage, annotate_dir=tmp_path / "ann")
    assert info["annotated_screenshots"] == 0
    assert info["pages"] >= 1


# --------------------------------------------------------------------- api

@pytest.fixture()
def api(tmp_path, monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(
        engine, tables=[User.__table__, Scan.__table__, Bug.__table__])
    Session = sessionmaker(bind=engine, autoflush=False)
    db = Session()
    alice = User(email="alice@example.com", full_name="Alice",
                 password_hash="x", plan="free", credits_remaining=2)
    bob = User(email="bob@example.com", full_name="Bob",
               password_hash="x", plan="free", credits_remaining=2)
    db.add_all([alice, bob])
    db.commit()

    storage = tmp_path / "storage"
    (storage / "scan-a").mkdir(parents=True)
    shot = _png(storage / "scan-a" / "shot.png", size=(1440, 900))
    secret = _png(tmp_path / "secret.png", color=(255, 0, 0))

    scan = Scan(
        user_id=alice.id, target_url="https://example.com/",
        mode="safe_live", status="completed", health_score=26,
        clarity_score=78, breaking_point_vus=10, p95_latency_ms=812.0,
        error_rate=0.667, summary_verdict="verdict",
        completed_at=datetime(2026, 12, 24, 21, tzinfo=timezone.utc),
        trace_logs=[
            {"type": "bug_evidence", "persona": "ux_auditor",
             "title": "Dead control: 'Apply Coupon' does nothing when clicked",
             "page_url": "https://example.com/checkout",
             "selector": "#apply-coupon-btn",
             "evidence": {"kind": "dead_control",
                          "bbox": {"x": 100, "y": 150,
                                   "width": 180, "height": 44}}},
            {"type": "outcome", "score_breakdown": {},
             "pages_visited": ["https://example.com/"],
             "candidates_found": 1, "discarded_count": 0,
             "load_result": None},
        ],
    )
    running = Scan(user_id=alice.id, target_url="https://example.com/",
                   mode="safe_live", status="running", trace_logs=[])
    db.add_all([scan, running])
    db.commit()
    bug = Bug(
        scan_id=scan.id, persona="ux_auditor",
        title="Dead control: 'Apply Coupon' does nothing when clicked",
        severity="medium", category="ux", verified_2_of_2=True,
        viewport="1440px", repro_steps=["Open checkout", "Click coupon"],
        screenshot_path=str(shot), rag_citation="Nielsen heuristic 1",
        fix_snippet="wire the handler")
    traversal_bug = Bug(
        scan_id=scan.id, persona="ux_auditor",
        title="Traversal attempt finding", severity="low", category="ux",
        verified_2_of_2=True, viewport="1440px",
        repro_steps=["Open"], screenshot_path=str(secret))
    db.add_all([bug, traversal_bug])
    db.commit()
    ids = {"alice": alice.id, "bob": bob.id, "scan": scan.id,
           "running": running.id, "bug": bug.id}
    db.close()

    monkeypatch.setattr(
        report_router, "default_settings",
        SimpleNamespace(SCAN_STORAGE_DIR=str(storage)))

    app = FastAPI()
    app.include_router(report_router.router)

    def override_db():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    def override_user(x_test_user: str = Header(default="alice")):
        session = Session()
        try:
            user = session.query(User).filter(
                User.id == ids[x_test_user]).first()
            if user is None:
                raise HTTPException(status_code=401, detail="unknown")
            session.expunge(user)
            return user
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    return TestClient(app), ids, storage


def test_report_api_owner_downloads_no_disk_cache(api):
    client, ids, storage = api
    pdf = client.get(f"/api/scans/{ids['scan']}/report.pdf")
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content[:4] == b"%PDF"
    # 2026-12-26: PDFs stream on demand; nothing is cached on disk.
    cached = list((storage / "reports" / ids["scan"]).glob("report-*.pdf")) \
        if (storage / "reports" / ids["scan"]).exists() else []
    assert cached == []
    again = client.get(f"/api/scans/{ids['scan']}/report.pdf")
    assert again.status_code == 200
    assert again.content[:4] == b"%PDF"  # regenerated on demand

    exported = client.get(f"/api/scans/{ids['scan']}/export.json")
    assert exported.status_code == 200
    assert exported.json()["health_score"] == 26
    assert exported.json()["findings"][0]["selector"] == "#apply-coupon-btn"

    issues = client.get(f"/api/scans/{ids['scan']}/issues.md")
    assert issues.status_code == 200
    assert "Apply Coupon" in issues.text

    script = client.get(
        f"/api/scans/{ids['scan']}/bugs/{ids['bug']}/playwright.ts")
    assert script.status_code == 200
    assert "#apply-coupon-btn" in script.text
    assert "TODO(assertion)" in script.text


def test_report_api_tenant_isolation_and_states(api):
    client, ids, _storage = api
    for suffix in ("report.pdf", "export.json", "issues.md",
                   f"bugs/{ids['bug']}/playwright.ts",
                   f"bugs/{ids['bug']}/issue.md"):
        response = client.get(
            f"/api/scans/{ids['scan']}/{suffix}",
            headers={"x-test-user": "bob"})
        assert response.status_code == 404, suffix
    assert client.get(
        f"/api/scans/{ids['scan']}/bugs/nope/playwright.ts"
    ).status_code == 404
    assert client.get(
        f"/api/scans/{ids['running']}/report.pdf").status_code == 409
    assert client.get("/api/scans/missing/report.pdf").status_code == 404


def test_breakdown_survives_sanitizer_depth_and_truncated_values():
    from app.report.pdf import _breakdown_lines

    breakdown = {"health": {"deductions": {
        "functional": {"findings": 3, "deduction": 41.5, "cap": 60}},
        "total_deduction": 41.5}}
    sanitized = sanitize_evidence(breakdown, max_depth=6)
    assert sanitized["health"]["deductions"]["functional"]["cap"] == 60
    lines = _breakdown_lines(sanitized)
    assert any("41.5" in line and "cap 60" in line for line in lines)
    legacy = {"health": {"deductions": {"functional": {
        "findings": "[truncated]", "deduction": 10,
        "cap": "[truncated]"}}}}
    assert _breakdown_lines(legacy)
