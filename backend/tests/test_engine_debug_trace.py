"""Round-2 regressions: bugs 4/8 missed in the real browser.

Bug 4 root cause (proven from code + laptop evidence): the home
page's Checkout *anchor* classified CHECKOUT, double-clicking it
navigated to /checkout, second click timed out, and the dead-control
probe broke on page.url != snapshot.url — Apply Coupon never probed.

Bug 8 root cause (inferred, mechanism now deterministic): CDP
throttling session (offline=False) live while context.set_offline
toggled, so the "offline" search fetch succeeded and the UI looked
healthy. Fault injection at the route layer cannot be overridden
by network-condition emulation.
"""

import asyncio

import pytest
from pydantic import ValidationError

from app.engine.guardrails import ValidatedTarget, policy_for_mode
from app.engine.personas import (
    PersonaContext,
    probe_effect_changes,
    run_double_clicker,
    run_flaky_network,
)
from app.engine.runner import PageHandle
from app.engine.schemas import PersonaName, PersonaResult, ScanConfig, ScanMode

SAFE_DEMO = policy_for_mode(ScanMode.SAFE_LIVE, is_local_demo=True)
HOME = "http://localhost:3001/"


def _el(selector, tag, name, type_="button", href=""):
    return {
        "tag": tag, "selector": selector, "name": name, "text": name,
        "type": type_, "href": href, "visible": True, "disabled": False,
        "box": {"x": 0, "y": 0, "width": 120, "height": 40,
                "right": 120, "bottom": 40},
    }


def _snapshot(elements, fields=None, url=HOME):
    return {
        "url": url, "title": "BrokenStore", "lang": "en", "dir": "ltr",
        "viewport_width": 1440, "viewport_height": 900,
        "scroll_width": 1440, "client_width": 1440,
        "body_text_sample": "BrokenStore",
        "elements": elements, "fields": fields or [],
        "images": [], "text_samples": [],
    }


class _Locator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector

    @property
    def first(self):
        return self

    async def click(self, **_kw):
        self.page.clicked.append(self.selector)
        handler = self.page.click_handlers.get(self.selector)
        if handler:
            handler()

    async def fill(self, value, **_kw):
        self.page.filled[self.selector] = value

    async def scroll_into_view_if_needed(self, **_kw):
        self.page.scrolled.append(self.selector)


class _Page:
    def __init__(self, snapshot, body_text="BrokenStore Search Apply Coupon"):
        self.url = HOME
        self.snapshot = snapshot
        self.body_text = body_text
        self.clicked, self.filled, self.scrolled = [], {}, []
        self.click_handlers = {}

    async def wait_for_timeout(self, _ms):
        return None

    async def evaluate(self, js, *_args):
        if js.startswith("() => (document.body"):
            return self.body_text
        if js.startswith("() => ({"):
            return {"scrollY": 640, "nodes": 120, "bodyClass": "",
                    "expanded": 0}
        return self.snapshot

    def locator(self, selector):
        return _Locator(self, selector)

    async def reload(self, **_kw):
        return None


class _Handle:
    def __init__(self, page):
        self.page = page
        self.requests = []
        self.dialogs_seen = 0
        self.errors = []
        self.failed_requests = []
        self.fault_aborted_urls = []
        self.offline_calls = []
        self.fault_armed_with = None

    async def goto(self, url):
        self.page.url = url

    async def screenshot(self, _name, **_kw):
        return None

    async def close(self):
        return None

    def post_requests(self):
        return []

    async def set_offline(self, offline):
        self.offline_calls.append(offline)

    def arm_request_fault(self, resource_types=("xhr", "fetch")):
        self.fault_armed_with = resource_types

    def clear_request_fault(self):
        self.fault_armed_with = None

    async def clear_throttling(self):
        return None


class _Runner:
    def __init__(self, handle):
        self.handle = handle

    async def new_page(self, _viewport):
        return self.handle


def _ctx(handle):
    return PersonaContext(
        config=ScanConfig(target_url=HOME),
        policy=SAFE_DEMO,
        target=ValidatedTarget(
            url=HOME, scheme="http", hostname="localhost", port=3001,
            resolved_ips=("127.0.0.1",), is_local_demo=True),
        runner=_Runner(handle),
    )


# -- bug 4: navigation anchor must not strand the dead probe ---------------

def test_double_clicker_skips_checkout_anchor_and_probes_coupon():
    elements = [
        _el("#go-checkout", "a", "Checkout", type_="", href="/checkout"),
        _el("#signup-cta-1", "button", "Sign Up"),
        _el("#apply-coupon-btn", "button", "Apply Coupon"),
        _el("#proceed-checkout-btn", "a", "Proceed to Checkout",
            type_="", href="/checkout"),
    ]
    page = _Page(_snapshot(elements))
    # If the anchor were clicked it would navigate (the old bug).
    page.click_handlers["#go-checkout"] = lambda: setattr(
        page, "url", "http://localhost:3001/checkout")
    # Sign Up shows a dialog => observable effect, not dead.
    handle = _Handle(page)
    page.click_handlers["#signup-cta-1"] = lambda: setattr(
        handle, "dialogs_seen", handle.dialogs_seen + 1)

    result = asyncio.run(run_double_clicker(_ctx(handle)))

    assert "#go-checkout" not in page.clicked
    assert "#proceed-checkout-btn" not in page.clicked
    assert "#apply-coupon-btn" in page.clicked
    dead = [f for f in result.findings if "Dead control" in f.title]
    assert len(dead) == 1 and dead[0].selector == "#apply-coupon-btn"
    assert not any("timed out" in e or "Timeout" in e
                   for e in result.errors)
    # Trace explains itself.
    events = [d["event"] for d in result.debug]
    assert "double_click_skipped_navigation" in events
    coupon = next(d for d in result.debug
                  if d.get("selector") == "#apply-coupon-btn"
                  and d["event"] == "dead_probe_candidate")
    assert coupon["probed"] is True and coupon["dead"] is True
    assert coupon["classification"] == "safe"
    assert coupon["effect_changes"] == []


def test_probe_effect_changes_ignores_focus_jitter():
    before = {"url": HOME, "text_hash": "a", "dom_nodes": 10,
              "body_class": "", "expanded": 0, "dialogs": 0,
              "requests": 3, "scroll_y": 640}
    assert probe_effect_changes(before, {**before, "scroll_y": 648}) == []
    assert probe_effect_changes(
        before, {**before, "requests": 4}) == ["requests"]


# -- bug 8: fault injection makes the stuck search deterministic -----------

def _flaky_handle(after_click_text):
    elements = [_el("#search-btn", "button", "Search")]
    fields = [{
        "tag": "input", "selector": "#search-input", "type": "text",
        "label": "", "placeholder": "Search products...", "name": "",
        "visible": True, "required": False,
    }]
    page = _Page(_snapshot(elements, fields),
                 body_text="BrokenStore Search")
    handle = _Handle(page)

    def on_search():
        # The demo handler sets Searching... then fetch rejects
        # (fault-aborted): text never clears. Healthy variant shows
        # an error message instead.
        page.body_text = after_click_text
        handle.fault_aborted_urls.append(
            "http://localhost:3001/api/search")
    page.click_handlers["#search-btn"] = on_search
    return page, handle


def test_flaky_stuck_search_detected_with_fault_injection():
    page, handle = _flaky_handle("BrokenStore Searching...")
    result = asyncio.run(run_flaky_network(_ctx(handle)))
    assert handle.fault_armed_with is None  # cleared afterwards
    assert handle.offline_calls == [True, False]
    assert page.filled.get("#search-input")
    stuck = [f for f in result.findings if "stuck" in f.title]
    assert len(stuck) == 1
    assert stuck[0].evidence["network_fault_injected"] is True
    assert stuck[0].evidence["fault_aborted_urls"]
    observed = next(d for d in result.debug
                    if d["event"] == "flaky_offline_observed")
    assert observed["loading_present"] is True
    assert observed["fault_aborted_urls"]
    recovered = next(d for d in result.debug
                     if d["event"] == "flaky_recovered_observed")
    assert recovered["outcome"] == "stuck"


def test_flaky_healthy_error_ui_is_not_a_finding():
    _page, handle = _flaky_handle(
        "BrokenStore Something went wrong. Please try again.")
    result = asyncio.run(run_flaky_network(_ctx(handle)))
    assert result.findings == []
    recovered = next(d for d in result.debug
                     if d["event"] == "flaky_recovered_observed")
    assert recovered["outcome"] is None
    assert recovered["error_message_present"] is True


# -- runner fault matching + debug schema bounds ----------------------------

def test_page_handle_fault_matching():
    handle = PageHandle(runner=None, context=None, page=None,
                        viewport=None)
    assert not handle.fault_matches("fetch")
    handle.arm_request_fault()
    assert handle.fault_matches("fetch")
    assert handle.fault_matches("XHR")
    assert not handle.fault_matches("document")
    assert not handle.fault_matches("image")
    handle.clear_request_fault()
    assert not handle.fault_matches("fetch")


def test_persona_result_debug_is_bounded_json():
    ok = PersonaResult(persona=PersonaName.FLAKY_NETWORK,
                       debug=[{"event": "x", "n": 1}])
    assert ok.debug[0]["event"] == "x"
    with pytest.raises(ValidationError):
        PersonaResult(persona=PersonaName.FLAKY_NETWORK,
                      debug=[{"event": "x"}] * 101)
    with pytest.raises(ValidationError):
        PersonaResult(persona=PersonaName.FLAKY_NETWORK,
                      debug=[{"blob": "y" * 31_000}])
    with pytest.raises(ValidationError):
        PersonaResult(persona=PersonaName.FLAKY_NETWORK,
                      debug=[{"bad": object()}])
