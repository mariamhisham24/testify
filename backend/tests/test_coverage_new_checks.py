"""Coverage honesty + new Safe-Live checks + credits=4.

Born from a blocked-site scan that reported 0 bugs / Health 100: a bot
wall must read as blocked coverage with withheld scores, never as a
perfect site. New checks (console/page errors, failed same-origin
assets, mobile tap targets, missing h1, missing meta viewport) are
Verified 2/2 compatible: they reproduce on a fresh page load.
"""

import asyncio
from types import SimpleNamespace

from app.db.models import User
from app.engine.coverage import (
    PageCoverageFacts,
    compute_coverage,
    coverage_verdict_text,
    detect_blocked_reason,
)
from app.engine.dom import PageSnapshot, analyze_snapshot
from app.engine.enrich import template_for
from app.engine.guardrails import GuardrailConfig
from app.engine.orchestrator import run_scan, static_findings_from_snapshot
from app.engine.runtime_checks import (
    console_error_findings,
    failed_asset_findings,
)
from app.engine.schemas import DESKTOP, MOBILE, PersonaName, PersonaResult, ScanConfig, Severity
from app.report.data import report_from_scan
from app.report.exports import combined_issues_markdown, json_export
from app.report.pdf import generate_report_pdf
from app.scans.service import serialize_scan


# ---------------------------------------------------------------------------
# Blocked detection
# ---------------------------------------------------------------------------

def test_http_bot_wall_statuses_block():
    for status in (401, 403, 429, 503):
        assert detect_blocked_reason(
            http_status=status, requested_url="https://shop.example/",
            final_url="https://shop.example/", title="Shop",
            body_text="x" * 3000, elements_seen=80) == f"http_{status}"


def test_bot_wall_captcha_text_blocks():
    reason = detect_blocked_reason(
        http_status=200, requested_url="https://shop.example.test/",
        final_url="https://shop.example.test/",
        title="Example Shop",
        body_text="Enter the characters you see below. Sorry, we just "
                  "need to make sure you're not a robot.",
        elements_seen=3)
    assert reason == "captcha_or_bot_check"


def test_arabic_bot_wall_blocks():
    reason = detect_blocked_reason(
        http_status=200, requested_url="https://shop.example/",
        final_url="https://shop.example/", title="تحقق",
        body_text="أثبت أنك لست روبوت للمتابعة", elements_seen=2)
    assert reason == "captcha_or_bot_check"


def test_sign_in_redirect_blocks_but_requested_login_does_not():
    assert detect_blocked_reason(
        http_status=200, requested_url="https://shop.example/",
        final_url="https://shop.example/ap/signin?openid=1",
        title="Sign in", body_text="Sign in " * 40,
        elements_seen=12) == "sign_in_redirect"
    assert detect_blocked_reason(
        http_status=200, requested_url="https://shop.example/login",
        final_url="https://shop.example/login",
        title="Login to Shop", body_text="Welcome back, sign in to "
        "your account to see orders, addresses and payment methods. " * 10,
        elements_seen=20) is None


def test_rich_page_mentioning_captcha_and_robots_is_not_blocked():
    # A store selling robot vacuums with a captcha on its login form
    # is a real page, not a wall.
    assert detect_blocked_reason(
        http_status=200, requested_url="https://shop.example/",
        final_url="https://shop.example/", title="Robot Vacuum Store",
        body_text=("Best robot vacuum deals. Our captcha-protected "
                   "checkout keeps bots out. " * 60),
        elements_seen=120) is None


def test_near_empty_page_blocks_and_normal_page_passes():
    assert detect_blocked_reason(
        http_status=200, requested_url="https://x.example/",
        final_url="https://x.example/", title="", body_text="",
        elements_seen=0) == "near_empty_page"
    assert detect_blocked_reason(
        http_status=200, requested_url="https://x.example/",
        final_url="https://x.example/", title="Shop",
        body_text="Products and prices " * 100,
        elements_seen=60) is None
    # Minimal checkout (back link + Place Order, short text) is a
    # real page, not a wall — regression: benchmark checkout was
    # falsely blocked as near_empty, hiding double-submit bugs.
    assert detect_blocked_reason(
        http_status=200, requested_url="https://x.example/checkout",
        final_url="https://x.example/checkout",
        title="Checkout — Shop",
        body_text="Back to Store Checkout Items: 1 Total: $10 Place Order",
        elements_seen=2) is None
    assert detect_blocked_reason(
        http_status=200, requested_url="https://x.example/",
        final_url="https://x.example/", title="",
        body_text="Please wait", elements_seen=1) == "near_empty_page"


# ---------------------------------------------------------------------------
# Coverage computation + verdict text
# ---------------------------------------------------------------------------

def _facts(url, audited=True, elements=20, blocked=None, partial=None):
    return PageCoverageFacts(
        url=url, audited=audited, elements_seen=elements if audited else 0,
        blocked_reason=blocked, partial_blocked_reason=partial)


def test_coverage_full_limited_blocked():
    full = compute_coverage([_facts("https://x/"), _facts("https://x/a")])
    assert full["level"] == "full" and full["blocked_reason"] is None
    assert full["pages_audited"] == 2 and full["elements_seen"] == 40

    limited = compute_coverage([
        _facts("https://x/"),
        _facts("https://x/a", audited=False, blocked="http_403"),
    ])
    assert limited["level"] == "limited"
    assert limited["pages_audited"] == 1 and limited["pages_attempted"] == 2
    assert limited["blocked_reason"] == "http_403"
    assert limited["blocked_pages"] == [
        {"url": "https://x/a", "reason": "http_403"}]

    partial = compute_coverage([_facts("https://x/", partial="http_429")])
    assert partial["level"] == "limited"

    few = compute_coverage([_facts("https://x/", elements=3)])
    assert few["level"] == "limited"
    assert few["blocked_reason"] == "few_interactive_elements"

    blocked = compute_coverage([
        _facts("https://x/", audited=False, blocked="captcha_or_bot_check")])
    assert blocked["level"] == "blocked"
    assert blocked["pages_audited"] == 0


def test_coverage_verdict_text_plain_language():
    assert coverage_verdict_text({"level": "full"}) is None
    blocked_text = coverage_verdict_text(compute_coverage([
        _facts("https://x/", audited=False, blocked="captcha_or_bot_check")]))
    assert "couldn't fully check" in blocked_text
    assert "only 0 of 1 page(s)" in blocked_text
    assert "withheld" in blocked_text
    limited_text = coverage_verdict_text(compute_coverage([
        _facts("https://x/"),
        _facts("https://x/a", audited=False, blocked="http_403")]))
    assert "only 1 of 2 page(s)" in limited_text
    assert "Scores reflect only what we could see" in limited_text
    assert "HTTP 403" in limited_text


# ---------------------------------------------------------------------------
# New static checks (dom + conversion)
# ---------------------------------------------------------------------------

def _snapshot(**overrides):
    data = {
        "url": "https://shop.example/", "title": "Shop", "lang": "en",
        "dir": "ltr", "viewport_width": 390, "viewport_height": 844,
        "scroll_width": 390, "client_width": 390,
        "body_text_sample": "Welcome to our store, browse products. " * 5,
        "h1_count": 1, "has_meta_viewport": True,
        "elements": [], "fields": [], "images": [], "text_samples": [],
    }
    data.update(overrides)
    return PageSnapshot.from_dict(data)


def _el(**overrides):
    base = {
        "tag": "button", "selector": "#buy", "name": "Buy", "text": "Buy",
        "role": "", "href": "", "type": "button", "visible": True,
        "disabled": False, "display": "inline-block", "in_text_block": False,
        "box": {"x": 0, "y": 0, "width": 90, "height": 44,
                "right": 90, "bottom": 44},
    }
    base.update(overrides)
    return base


def test_missing_h1_and_meta_viewport():
    kinds = {i.kind for i in analyze_snapshot(
        _snapshot(h1_count=0, has_meta_viewport=False))}
    assert {"missing_h1", "missing_meta_viewport"} <= kinds
    # Unknown (pre-existing snapshot shape) stays silent, never guesses.
    data = _snapshot()
    unknown = PageSnapshot.from_dict({
        "url": "https://shop.example/", "viewport_width": 390,
        "body_text_sample": data.body_text_sample, "elements": []})
    kinds = {i.kind for i in analyze_snapshot(unknown)}
    assert "missing_h1" not in kinds
    assert "missing_meta_viewport" not in kinds


def test_small_tap_target_aggregated_mobile_only():
    small = _el(box={"x": 0, "y": 0, "width": 90, "height": 32,
                     "right": 90, "bottom": 32})
    inline_link = _el(
        tag="a", selector="#terms", name="terms", text="terms",
        href="/terms", type="", display="inline", in_text_block=True,
        box={"x": 0, "y": 60, "width": 40, "height": 16,
             "right": 40, "bottom": 76})
    checkbox = _el(
        tag="input", selector="#agree", name="Agree", text="",
        type="checkbox",
        box={"x": 0, "y": 90, "width": 14, "height": 14,
             "right": 14, "bottom": 104})
    snap = _snapshot(elements=[small, inline_link, checkbox])
    issues = [i for i in analyze_snapshot(snap)
              if i.kind == "small_tap_target"]
    assert len(issues) == 1
    assert issues[0].evidence["count"] == 1  # link + checkbox exempt
    # Desktop width: no tap-target judgement.
    desktop = _snapshot(viewport_width=1440, client_width=1440,
                        scroll_width=1440, elements=[small])
    assert not [i for i in analyze_snapshot(desktop)
                if i.kind == "small_tap_target"]


def test_static_conversion_mobile_only_kinds_and_severities():
    snap = _snapshot(
        h1_count=0, has_meta_viewport=False,
        elements=[_el(box={"x": 0, "y": 0, "width": 90, "height": 32,
                           "right": 90, "bottom": 32})])
    mobile = static_findings_from_snapshot(
        snap, page_url="https://shop.example/", viewport=MOBILE)
    by_kind = {f.evidence["kind"]: f for f in mobile}
    assert by_kind["missing_h1"].severity is Severity.LOW
    assert by_kind["missing_meta_viewport"].severity is Severity.MEDIUM
    assert by_kind["small_tap_target"].severity is Severity.LOW
    assert all(f.persona is PersonaName.UX_AUDITOR for f in mobile)
    assert all(template_for(f) is not None for f in mobile)
    desktop = static_findings_from_snapshot(
        snap, page_url="https://shop.example/", viewport=DESKTOP)
    desktop_kinds = {f.evidence["kind"] for f in desktop}
    assert "missing_meta_viewport" not in desktop_kinds
    assert "small_tap_target" not in desktop_kinds
    assert "missing_h1" in desktop_kinds


# ---------------------------------------------------------------------------
# Runtime checks
# ---------------------------------------------------------------------------

def test_console_and_pageerror_findings():
    records = [
        SimpleNamespace(level="pageerror", text="TypeError: x is not a function"),
        SimpleNamespace(level="pageerror", text="TypeError: x is not a function"),
        SimpleNamespace(level="error", text="Failed to load resource: 404"),
        SimpleNamespace(level="error", text="ResizeObserver loop limit exceeded"),
        SimpleNamespace(level="error", text="API key missing for maps widget"),
        SimpleNamespace(level="warning", text="deprecated thing"),
    ]
    findings = console_error_findings(
        records, page_url="https://shop.example/", viewport=DESKTOP)
    by_kind = {f.evidence["kind"]: f for f in findings}
    assert by_kind["uncaught_js_error"].severity is Severity.MEDIUM
    assert by_kind["uncaught_js_error"].evidence["messages"] == [
        "TypeError: x is not a function"]  # deduped
    assert by_kind["console_error"].severity is Severity.LOW
    assert by_kind["console_error"].evidence["messages"] == [
        "API key missing for maps widget"]  # benign/resource excluded
    assert all(template_for(f) is not None for f in findings)


def test_failed_asset_findings_same_origin_only():
    def rec(url, rtype, status=None, failure="", blocked=False):
        return SimpleNamespace(url=url, resource_type=rtype, status=status,
                               failure=failure, blocked=blocked)
    records = [
        rec("https://shop.example/app.js", "script", 404),
        rec("https://shop.example/hero.jpg", "image", 500),
        rec("https://shop.example/favicon.ico", "image", 404),
        rec("https://tracker.example/pixel.png", "image", 404),
        rec("https://shop.example/api/cart", "xhr", 500),
        rec("https://shop.example/blocked.css", "stylesheet", 403, blocked=True),
        rec("https://shop.example/ok.png", "image", 200),
        rec("https://shop.example/app.js", "script", 404),  # dupe path
    ]
    findings = failed_asset_findings(
        records, page_url="https://shop.example/", viewport=DESKTOP)
    assert len(findings) == 1
    finding = findings[0]
    assert finding.severity is Severity.MEDIUM  # script among failures
    assert finding.evidence["total_failed"] == 2
    paths = {a["path"] for a in finding.evidence["assets"]}
    assert paths == {"/app.js", "/hero.jpg"}
    assert template_for(finding) is not None

    image_only = failed_asset_findings(
        [rec("https://shop.example/hero.jpg", "image", 404)],
        page_url="https://shop.example/", viewport=DESKTOP)
    assert image_only[0].severity is Severity.LOW


# ---------------------------------------------------------------------------
# Orchestrator integration with fakes: blocked root withholds scores
# ---------------------------------------------------------------------------

class _FakePage:
    def __init__(self, snapshots):
        self._snapshots = snapshots
        self.url = "about:blank"

    async def evaluate(self, _script):
        return self._snapshots[self.url]

    async def wait_for_timeout(self, _ms):
        return None


class _FakeHandle:
    def __init__(self, snapshots, viewport):
        self.page = _FakePage(snapshots)
        self.viewport = viewport
        self.requests = []
        self.console = []

    async def goto(self, url, wait_until="domcontentloaded"):
        self.page.url = url
        return SimpleNamespace(status=200, url=url)

    async def screenshot(self, _name):
        return None

    async def close(self):
        return None


class _FakeRunner:
    def __init__(self, snapshots):
        self._snapshots = snapshots
        self.request_count = 3

    async def new_page(self, viewport):
        return _FakeHandle(self._snapshots, viewport)

    async def close(self):
        return None


async def _empty_persona(name, _ctx):
    return PersonaResult(persona=name)


def _snap_dict(url, **overrides):
    data = {
        "url": url, "title": "Shop", "lang": "en", "dir": "ltr",
        "viewport_width": 1440, "viewport_height": 900,
        "scroll_width": 1440, "client_width": 1440,
        "body_text_sample": "Developer Gear Store products prices " * 30,
        "h1_count": 1, "has_meta_viewport": True,
        "elements": [
            {"tag": "a", "selector": f"#l{i}", "name": f"Link {i}",
             "text": f"Link {i}", "href": "/about" if i == 0 else "",
             "type": "", "visible": True, "display": "inline-block",
             "box": {"x": 0, "y": i * 50, "width": 120, "height": 44,
                     "right": 120, "bottom": i * 50 + 44}}
            for i in range(10)
        ],
        "fields": [], "images": [], "text_samples": [],
    }
    data.update(overrides)
    return data


def _run(snapshots, target="https://shop.example/"):
    return asyncio.run(run_scan(
        ScanConfig(target_url=target, max_pages=3),
        guardrail_config=GuardrailConfig(allow_local_targets=False),
        runner_factory=lambda c, p, root: _FakeRunner(snapshots),
        persona_runner=_empty_persona,
        resolver=lambda host, port: ["93.184.216.34"],
    ))


def test_blocked_root_withholds_scores_never_100():
    captcha = _snap_dict(
        "https://shop.example.test/", title="Example Shop",
        body_text_sample="Enter the characters you see below. Sorry, "
                         "we just need to make sure you're not a robot.",
        elements=[{"tag": "input", "selector": "#captchacharacters",
                   "name": "", "text": "", "type": "text", "visible": True,
                   "box": {"x": 0, "y": 0, "width": 200, "height": 40,
                           "right": 200, "bottom": 40}}])
    outcome = _run({"https://shop.example.test/": captcha},
                   target="https://shop.example.test/")
    assert outcome.coverage["level"] == "blocked"
    assert outcome.coverage["blocked_reason"] == "captcha_or_bot_check"
    assert outcome.coverage["pages_audited"] == 0
    assert outcome.health_score is None
    assert outcome.clarity_score is None
    assert outcome.score_breakdown["withheld"] is True
    assert "couldn't fully check" in outcome.summary_verdict
    assert outcome.verified_findings == []
    assert outcome.pages_visited == []
    assert outcome.summary_dict()["coverage"]["level"] == "blocked"


def test_limited_coverage_keeps_scores_with_flag():
    root = _snap_dict("https://shop.example/")
    blocked_page = _snap_dict(
        "https://shop.example/about", title="Just a moment...",
        body_text_sample="Checking your browser before accessing.",
        elements=[])
    outcome = _run({
        "https://shop.example/": root,
        "https://shop.example/about": blocked_page,
    })
    assert outcome.coverage["level"] == "limited"
    assert outcome.coverage["pages_audited"] == 1
    assert outcome.coverage["pages_attempted"] == 2
    assert outcome.health_score is not None
    assert "couldn't fully check" in outcome.summary_verdict
    assert "Scores reflect only what we could see" in outcome.summary_verdict


# ---------------------------------------------------------------------------
# API / report surfacing + credits
# ---------------------------------------------------------------------------

def test_serialize_scan_coverage_from_trace():
    coverage = {"level": "blocked", "pages_audited": 0,
                "pages_attempted": 1, "elements_seen": 0,
                "blocked_reason": "captcha_or_bot_check",
                "blocked_pages": [{"url": "https://x/", "reason": "captcha_or_bot_check"}]}
    scan = SimpleNamespace(
        id="s1", target_url="https://x/", mode="safe_live",
        status="completed", checks_config={}, health_score=None,
        clarity_score=None, breaking_point_vus=None, p95_latency_ms=None,
        error_rate=None, summary_verdict="blocked verdict",
        trace_logs=[{"type": "outcome", "coverage": coverage}],
        created_at=None, completed_at=None, bugs=[])
    data = serialize_scan(scan, include_bugs=True)
    assert data["coverage"] == coverage
    assert data["health_score"] is None
    # Pre-coverage scans: null, never invented "full".
    scan.trace_logs = []
    assert serialize_scan(scan)["coverage"] is None


def test_report_and_pdf_with_null_scores_and_blocked_coverage(tmp_path):
    coverage = {"level": "blocked", "pages_audited": 0,
                "pages_attempted": 1, "elements_seen": 0,
                "blocked_reason": "captcha_or_bot_check",
                "blocked_pages": [{"url": "https://shop.example.test/",
                                   "reason": "captcha_or_bot_check"}]}
    scan = SimpleNamespace(
        id="s1", target_url="https://shop.example.test/", mode="safe_live",
        status="completed", health_score=None, clarity_score=None,
        breaking_point_vus=None, p95_latency_ms=None, error_rate=None,
        summary_verdict="We couldn't fully check this site.",
        trace_logs=[{"type": "outcome", "coverage": coverage,
                     "score_breakdown": {"withheld": True,
                                         "withheld_reason": "captcha_or_bot_check"},
                     "pages_visited": [], "duration_ms": 1000,
                     "request_count": 5, "candidates_found": 0,
                     "discarded_count": 0}],
        created_at=None, completed_at=None, bugs=[])
    report = report_from_scan(scan)
    assert report["coverage"]["level"] == "blocked"
    assert report["health_score"] is None
    exported = json_export(report)
    assert exported["coverage"]["blocked_reason"] == "captcha_or_bot_check"
    issues = combined_issues_markdown(report)
    assert "withheld" in issues and "Coverage:** blocked" in issues
    result = generate_report_pdf(report, tmp_path / "blocked.pdf")
    assert result["pages"] >= 1 and result["size_bytes"] > 1000


def test_credits_default_is_four():
    assert User.__table__.c.credits_remaining.default.arg == 4


def test_consent_and_redirect_interstitials_block():
    assert detect_blocked_reason(
        http_status=200, requested_url="https://www.google.com/aclk?x=1",
        final_url="https://consent.google.com/",
        title="Before you continue to Google",
        body_text="We use cookies and data to deliver and maintain "
                  "Google services. Accept all / Reject all.",
        elements_seen=8) == "consent_wall"
    assert detect_blocked_reason(
        http_status=200, requested_url="https://www.google.com/aclk?x=1",
        final_url="https://www.google.com/url?q=shop",
        title="Redirect Notice",
        body_text="The previous page is sending you to a page. "
                  "If you do not want to visit that page, return.",
        elements_seen=2) == "redirect_interstitial"


def test_cross_site_redirect_is_limited_with_final_url():
    facts = _facts("https://www.google.com/aclk")
    facts.final_url = "https://shop.example.test/"
    coverage = compute_coverage([facts])
    assert coverage["level"] == "limited"
    assert coverage["blocked_reason"] == "redirected_to_another_site"
    assert coverage["final_url"] == "https://shop.example.test/"
    assert "different site" in coverage_verdict_text(coverage)
    # www -> apex is the same site, not a disclosure event.
    same = _facts("https://www.shop.example/")
    same.final_url = "https://shop.example/"
    assert compute_coverage([same])["level"] == "full"


def test_persona_errors_surface_in_outcome():
    async def crashing_persona(name, _ctx):
        return PersonaResult(
            persona=name, errors=["persona error: TimeoutError: goto"])
    outcome = asyncio.run(run_scan(
        ScanConfig(target_url="https://shop.example/", max_pages=1),
        guardrail_config=GuardrailConfig(allow_local_targets=False),
        runner_factory=lambda c, p, root: _FakeRunner(
            {"https://shop.example/": _snap_dict("https://shop.example/")}),
        persona_runner=crashing_persona,
        resolver=lambda host, port: ["93.184.216.34"],
    ))
    assert any("double_clicker: persona error" in e
               for e in outcome.errors)
    assert outcome.summary_dict()["errors"] == outcome.errors


def test_alt_text_criterion_passes_when_no_alt_finding():
    from app.requirements.core import Criterion, evaluate_coverage
    cov = evaluate_coverage(
        [Criterion(id="REQ-1",
                   text="Every product image must have alt text.",
                   kind="functional",
                   source_quote="Every product image must have alt text.")],
        verified_findings=[],
        persona_outcomes=[{"persona": "ux_auditor"}],
        pages_visited=["https://shop.example/"])
    assert cov["criteria"][0]["status"] == "pass"
    assert cov["counts"]["pass"] == 1
