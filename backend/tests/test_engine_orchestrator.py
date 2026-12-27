"""Orchestrator unit tests with fake runner/personas (no Chromium).

The real-browser path is covered by the runner integration test and,
end-to-end, by the Broken Store benchmark.
"""

import asyncio

import pytest

from app.engine.dom import PageSnapshot
from app.engine.guardrails import GuardrailConfig, PolicyViolation, policy_for_mode
from app.engine.orchestrator import (
    assign_persona_pages,
    dedupe_findings,
    extract_candidate_links,
    replay_url_for_finding,
    run_scan,
    select_for_verification,
    static_findings_from_snapshot,
    DiscoveredPage,
)
from app.engine.schemas import (
    DESKTOP,
    MOBILE,
    Finding,
    PersonaName,
    PersonaResult,
    ScanConfig,
    ScanMode,
    Severity,
)


def element(**overrides):
    base = {
        "tag": "button", "selector": "#btn", "name": "", "text": "",
        "role": "", "href": "", "type": "button",
        "box": {"x": 0, "y": 0, "width": 100, "height": 40, "right": 100, "bottom": 40},
        "visible": True, "disabled": False, "in_form": False,
        "form_action": "", "form_method": "",
        "aria_haspopup": "", "aria_expanded": "", "aria_controls": "",
    }
    base.update(overrides)
    return base


def snapshot_dict(url, *, elements=(), fields=(), text_samples=(), **overrides):
    data = {
        "url": url, "title": "Shop", "lang": "en", "dir": "ltr",
        "viewport_width": 1440, "viewport_height": 900,
        "scroll_width": 1440, "client_width": 1440,
        "body_text_sample": "Developer Gear Store " * 20,
        "h1_count": 1, "has_meta_viewport": True,
        "elements": list(elements), "fields": list(fields),
        "images": [], "text_samples": list(text_samples),
    }
    data.update(overrides)
    return data


ROOT_ELEMENTS = [
    element(tag="a", selector="#go-checkout", name="Checkout", text="Checkout",
            href="/checkout", type=""),
    element(tag="a", selector="#logout", name="Log out", text="Log out",
            href="/logout", type=""),
    element(tag="a", selector="#ext", name="Partner", text="Partner",
            href="https://other.example.org/page", type=""),
    element(selector="#signup-1", name="Sign Up", text="Sign Up"),
    element(selector="#signup-2", name="Sign Up", text="Sign Up"),
    element(selector="#vague", name="Click Here", text="Click Here"),
    element(selector="#apply-coupon-btn", name="Apply Coupon", text="Apply Coupon"),
]
ROOT_FIELDS = [{
    "tag": "input", "selector": "#qty-input", "type": "number",
    "name": "qty", "label": "Qty", "placeholder": "", "required": False,
    "visible": True, "min": "", "max": "", "pattern": "", "in_form": False,
}]
ROOT_TEXT = [{
    "selector": "#low-contrast-copy", "text": "Exclusive deals",
    "color": "rgb(201, 205, 212)", "background": "rgb(229, 231, 235)",
    "font_size_px": 14, "font_weight": 400,
    "box": {"x": 0, "y": 0, "width": 300, "height": 20, "right": 300, "bottom": 20},
}]
CHECKOUT_ELEMENTS = [
    element(selector="#place-order-btn", name="Place Order", text="Place Order"),
    element(tag="a", selector="#back", name="Back to Store", text="Back to Store",
            href="/", type=""),
]


class FakePage:
    def __init__(self, snapshots):
        self._snapshots = snapshots
        self.url = "about:blank"

    async def evaluate(self, _script):
        return self._snapshots[self.url]

    async def wait_for_timeout(self, _ms):
        return None


class FakeHandle:
    def __init__(self, snapshots, viewport):
        self.page = FakePage(snapshots)
        self.viewport = viewport
        self.requests = []
        self.dialogs_seen = 0

    async def goto(self, url, wait_until="domcontentloaded"):
        self.page.url = url
        return None

    async def close(self):
        return None


class FakeRunner:
    def __init__(self, snapshots):
        self._snapshots = snapshots
        self.request_count = 7

    async def new_page(self, viewport):
        return FakeHandle(self._snapshots, viewport)

    async def close(self):
        return None


def make_snapshots():
    return {
        "http://localhost:3001/": snapshot_dict(
            "http://localhost:3001/",
            elements=ROOT_ELEMENTS, fields=ROOT_FIELDS, text_samples=ROOT_TEXT,
        ),
        "http://localhost:3001/checkout": snapshot_dict(
            "http://localhost:3001/checkout", elements=CHECKOUT_ELEMENTS
        ),
    }


def finding(persona, title, page_url, selector=None, severity=Severity.HIGH):
    return Finding(
        persona=persona, title=title, severity=severity,
        page_url=page_url, selector=selector,
        repro_steps=[f"Open {page_url}", "Observe the bug"],
    )


async def fake_persona_runner(name, ctx):
    url = ctx.target.url
    findings = []
    if name is PersonaName.DOUBLE_CLICKER and url.endswith("/checkout"):
        findings.append(finding(
            name, "Double-click on 'Place Order' created duplicate submissions",
            url, "#place-order-btn", Severity.CRITICAL))
    elif name is PersonaName.DOUBLE_CLICKER:
        findings.append(finding(
            name, "Dead control: 'Apply Coupon' does nothing when clicked",
            url, "#apply-coupon-btn", Severity.MEDIUM))
    elif name is PersonaName.INPUT_FUZZER and url.endswith(":3001/"):
        findings.append(finding(
            name, "Negative quantity accepted and produces a negative total",
            url, "#qty-input"))
    elif name is PersonaName.RTL_BREAKER:
        findings.append(finding(
            name, "Horizontal overflow of 90px at 390px viewport",
            url, "#rtl-overflow-card"))
    elif name is PersonaName.FLAKY_NETWORK:
        findings.append(finding(
            name, "UI stuck in loading state after network failure "
                  "(no error message, no recovery)", url, "#search-btn"))
    elif name is PersonaName.IMPATIENT_NAV and url.endswith("/checkout"):
        findings.append(finding(
            name, "Corrupted state shown after rapid navigation ('NaN' visible)",
            url, None))
    return PersonaResult(persona=name, findings=findings)


def local_resolver(hostname, port):
    return ["127.0.0.1"]


def run_fake_scan(**overrides):
    snapshots = make_snapshots()
    config = overrides.pop("config", ScanConfig(
        target_url="http://localhost:3001/", max_pages=3))
    events = []
    outcome = asyncio.run(run_scan(
        config,
        guardrail_config=GuardrailConfig(allow_local_targets=True),
        progress=events.append,
        runner_factory=lambda c, p, root: FakeRunner(snapshots),
        persona_runner=overrides.pop("persona_runner", fake_persona_runner),
        resolver=local_resolver,
        **overrides,
    ))
    return outcome, events


def test_orchestrator_end_to_end_with_fakes():
    outcome, events = run_fake_scan()
    assert outcome.status == "completed"
    assert outcome.is_local_demo is True
    # BFS followed checkout, never logout/external.
    assert outcome.pages_visited == [
        "http://localhost:3001/", "http://localhost:3001/checkout"]
    titles = [f.title for f in outcome.verified_findings]
    # Static UX audit findings (bugs 5/6/7 shape).
    assert any("Duplicate CTA 'sign up'" in t for t in titles)
    assert any("Vague control label" in t and "Click Here" in t for t in titles)
    assert any("contrast" in t.lower() for t in titles)
    # Persona findings incl. checkout double-submit + dead coupon.
    assert any("duplicate submissions" in t for t in titles)
    assert any("Dead control" in t and "Coupon" in t for t in titles)
    assert any("Negative quantity" in t for t in titles)
    assert any("Corrupted state" in t for t in titles)
    assert all(f.verified_2_of_2 for f in outcome.verified_findings)
    # UX findings are honestly attributed, not dressed as personas.
    ux = [f for f in outcome.verified_findings if f.persona is PersonaName.UX_AUDITOR]
    assert len(ux) == 3
    # Phase 5: scores computed from verified findings, enriched
    # with citations/fixes, breakdown explains every point.
    assert outcome.health_score is not None and outcome.health_score < 100
    assert outcome.clarity_score is not None and outcome.clarity_score < 100
    assert outcome.score_breakdown["verified_findings_counted"] == len(
        outcome.verified_findings)
    assert all(f.rag_citation and f.fix_snippet
               for f in outcome.verified_findings)
    assert [e["stage"] for e in events][0] == "validating"
    assert events[-1]["stage"] == "done"


def test_dead_candidate_is_never_promoted_by_static_audit():
    snapshot = PageSnapshot.from_dict(snapshot_dict(
        "https://example.com/",
        elements=[element(selector="#apply-coupon-btn", name="Apply Coupon",
                          text="Apply Coupon")],
    ))
    assert static_findings_from_snapshot(
        snapshot, page_url="https://example.com/", viewport=DESKTOP) == []


def test_static_overflow_suppressed_when_rtl_breaker_owns_it():
    snapshot = PageSnapshot.from_dict(snapshot_dict(
        "https://example.com/", viewport_width=390, client_width=390,
        scroll_width=480, dir="rtl", lang="ar",
        body_text_sample="متجر",
    ))
    included = static_findings_from_snapshot(
        snapshot, page_url="https://example.com/", viewport=MOBILE,
        include_overflow=True)
    excluded = static_findings_from_snapshot(
        snapshot, page_url="https://example.com/", viewport=MOBILE,
        include_overflow=False)
    assert [f.evidence["kind"] for f in included] == ["overflow"]
    assert included[0].severity is Severity.HIGH
    assert excluded == []


def test_candidate_links_policy_gating():
    snapshot = PageSnapshot.from_dict(snapshot_dict(
        "https://example.com/", elements=ROOT_ELEMENTS))
    safe = policy_for_mode(ScanMode.SAFE_LIVE)
    safe_links = dict(extract_candidate_links(
        snapshot, base_url="https://example.com/", policy=safe))
    # Safe Live on a real site: no checkout wandering, no logout/external.
    assert safe_links == {}
    chaos = policy_for_mode(ScanMode.FULL_CHAOS, domain_verified=True)
    chaos_links = dict(extract_candidate_links(
        snapshot, base_url="https://example.com/", policy=chaos))
    assert chaos_links == {"https://example.com/checkout": 100}


def test_assign_persona_pages_prefers_checkout_for_double_clicker():
    root = DiscoveredPage(url="https://example.com/", depth=0,
                          snapshot=PageSnapshot(), has_form=True, has_submit=True)
    checkout = DiscoveredPage(url="https://example.com/checkout", depth=1,
                              snapshot=PageSnapshot(), has_form=True,
                              has_submit=True, is_checkout_like=True)
    chosen = assign_persona_pages(PersonaName.DOUBLE_CLICKER, [root, checkout])
    assert chosen[0].url.endswith("/checkout")
    assert assign_persona_pages(PersonaName.RTL_BREAKER, [root, checkout]) == [root]
    impatient = assign_persona_pages(PersonaName.IMPATIENT_NAV, [root, checkout])
    assert [p.url for p in impatient] == [root.url, checkout.url]


def test_dedupe_and_verification_cap():
    findings = [
        finding(PersonaName.UX_AUDITOR, "Low contrast text", "https://e.com/", "#a",
                Severity.LOW),
        finding(PersonaName.UX_AUDITOR, "Low contrast text", "https://e.com/", "#a",
                Severity.LOW),
        finding(PersonaName.DOUBLE_CLICKER, "Duplicate submissions", "https://e.com/",
                "#b", Severity.CRITICAL),
        finding(PersonaName.INPUT_FUZZER, "Negative total", "https://e.com/",
                "#c", Severity.HIGH),
    ]
    unique = dedupe_findings(findings)
    assert len(unique) == 3
    selected, overflow = select_for_verification(unique, cap=2)
    assert [f.severity for f in selected] == [Severity.CRITICAL, Severity.HIGH]
    assert len(overflow) == 1


def test_unreproducible_finding_is_discarded_with_reason():
    calls = {"n": 0}

    async def flaky_persona(name, ctx):
        calls["n"] += 1
        if calls["n"] == 1:
            return PersonaResult(persona=name, findings=[finding(
                name, "Dead control: 'Apply Coupon' does nothing when clicked",
                ctx.target.url, "#apply-coupon-btn")])
        return PersonaResult(persona=name, findings=[])

    config = ScanConfig(
        target_url="http://localhost:3001/", max_pages=1,
        personas=[PersonaName.DOUBLE_CLICKER], viewports=[DESKTOP])
    # Clean snapshot so the static audit adds nothing.
    snapshots = {"http://localhost:3001/": snapshot_dict("http://localhost:3001/")}
    outcome = asyncio.run(run_scan(
        config,
        guardrail_config=GuardrailConfig(allow_local_targets=True),
        runner_factory=lambda c, p, root: FakeRunner(snapshots),
        persona_runner=flaky_persona,
        resolver=local_resolver,
    ))
    assert outcome.verified_findings == []
    assert len(outcome.discarded) == 1
    assert "reproduced 0/2" in outcome.discarded[0].discarded_reason


def test_verification_cap_overflow_is_reported_not_silent():
    outcome, _events = run_fake_scan(max_verify=2)
    assert outcome.verification_overflow_count > 0
    assert any(
        "verification cap" in (d.discarded_reason or "")
        for d in outcome.discarded
    )
    assert len(outcome.verified_findings) <= 2


def test_is_local_demo_mismatch_is_refused():
    with pytest.raises(PolicyViolation):
        asyncio.run(run_scan(
            ScanConfig(target_url="http://localhost:3001/"),
            is_local_demo=False,  # validated target IS local demo
            guardrail_config=GuardrailConfig(allow_local_targets=True),
            runner_factory=lambda c, p, root: FakeRunner(make_snapshots()),
            persona_runner=fake_persona_runner,
            resolver=local_resolver,
        ))


# -- verifier replay URL selection (about:blank regression) ---------------

def _replay_finding(**overrides):
    data = dict(persona=PersonaName.IMPATIENT_NAV,
                title="Blank screen after rapid navigation",
                repro_steps=["Open", "Back", "Observe"])
    data.update(overrides)
    return Finding(**data)


def test_replay_url_uses_concrete_page_url():
    finding = _replay_finding(
        page_url="http://localhost:3001/checkout",
        evidence={"page_url": "http://localhost:3001/checkout"})
    assert replay_url_for_finding(
        finding, "http://localhost:3001/") == "http://localhost:3001/checkout"


def test_replay_url_never_about_blank_or_cross_origin():
    root = "http://localhost:3001/"
    for bad in ("about:blank", "about:", "chrome-error://chromewebdata/",
                "https://evil.example.com/checkout",
                "javascript:alert(1)", "", None):
        finding = _replay_finding(page_url=bad,
                                  evidence={"page_url": bad})
        assert replay_url_for_finding(finding, root) == root, bad


def test_replay_url_resolves_relative_path_same_origin():
    finding = _replay_finding(page_url="/checkout")
    assert replay_url_for_finding(
        finding, "http://localhost:3001/") == "http://localhost:3001/checkout"


def test_unavailable_credentials_limit_public_scan():
    outcome, _ = run_fake_scan(credentials_unavailable=True)
    assert outcome.coverage["level"] == "limited"
    assert outcome.coverage["blocked_reason"] == "credentials_unavailable"
    assert outcome.coverage["authenticated"] is False
    assert outcome.coverage["login_failed"]
    assert outcome.pages_visited
