"""Verifier signature logic + persona policy gating (fakes, no browser)."""

import asyncio

from app.engine.classify import classify_control
from app.engine.guardrails import (
    ScanAction,
    ValidatedTarget,
    policy_for_mode,
)
from app.engine.dom import FormField, InteractiveElement
from app.engine.personas import (
    PersonaContext,
    classify_flaky_outcome,
    decide_click,
    probe_had_effect,
    run_double_clicker,
    run_persona,
    select_search_control,
    select_search_field,
)
from app.engine.schemas import (
    Finding,
    FindingCategory,
    PersonaName,
    PersonaResult,
    ScanConfig,
    ScanMode,
)
from app.engine.verifier import finding_signature, verify_finding


def make_finding(**overrides) -> Finding:
    data = dict(
        persona=PersonaName.RTL_BREAKER,
        title="Horizontal overflow of 480px at 390px viewport",
        category=FindingCategory.RTL,
        selector="#rtl-overflow-card",
        repro_steps=["Open page", "Observe overflow"],
    )
    data.update(overrides)
    return Finding(**data)


# -- verifier --------------------------------------------------------------

def test_signature_folds_numbers_and_case():
    a = make_finding()
    b = make_finding(title="horizontal overflow of 512px at 390px viewport")
    assert finding_signature(a) == finding_signature(b)


def test_signature_distinguishes_selector_and_persona():
    a = make_finding()
    assert finding_signature(a) != finding_signature(
        make_finding(selector="#other"))
    assert finding_signature(a) != finding_signature(
        make_finding(persona=PersonaName.DOUBLE_CLICKER))


def test_verify_two_of_two_marks_verified():
    finding = make_finding()

    async def replay(_f):
        return [make_finding(title="Horizontal overflow of 512px at 390px viewport")]

    outcome = asyncio.run(verify_finding(finding, replay))
    assert outcome.verified and outcome.reproductions == 2
    assert outcome.finding.verified_2_of_2 is True
    assert outcome.discarded_reason is None


def test_verify_one_of_two_discards_with_reason():
    finding = make_finding()
    calls = {"n": 0}

    async def replay(_f):
        calls["n"] += 1
        return [make_finding()] if calls["n"] == 1 else []

    outcome = asyncio.run(verify_finding(finding, replay))
    assert not outcome.verified and outcome.reproductions == 1
    assert outcome.finding.verified_2_of_2 is False
    assert "1/2" in (outcome.discarded_reason or "")


def test_verify_replay_crash_is_non_reproduction_not_exception():
    finding = make_finding()

    async def replay(_f):
        raise RuntimeError("browser died")

    outcome = asyncio.run(verify_finding(finding, replay))
    assert not outcome.verified and outcome.reproductions == 0
    assert outcome.replay_errors and "browser died" in outcome.replay_errors[0]


# -- policy gating ---------------------------------------------------------

SAFE_PUBLIC = policy_for_mode(ScanMode.SAFE_LIVE)
SAFE_DEMO = policy_for_mode(ScanMode.SAFE_LIVE, is_local_demo=True)
CHAOS = policy_for_mode(ScanMode.FULL_CHAOS, domain_verified=True)


def test_double_click_submit_gating():
    place_order = classify_control(text="Place Order", tag="button",
                                   type_attr="button")
    assert not decide_click(place_order, SAFE_PUBLIC, double=True).allowed
    assert decide_click(place_order, SAFE_DEMO, double=True).allowed
    assert decide_click(place_order, CHAOS, double=True).allowed


def test_payment_never_allowed_anywhere():
    pay = classify_control(text="Pay now", tag="button")
    for policy in (SAFE_PUBLIC, SAFE_DEMO, CHAOS):
        decision = decide_click(pay, policy, double=True)
        assert not decision.allowed
        assert decision.action is ScanAction.COMPLETE_REAL_PAYMENT


def test_ambiguous_not_clicked_in_safe_live():
    vague = classify_control(text="Click Here", tag="button", type_attr="button")
    assert not decide_click(vague, SAFE_PUBLIC).allowed
    assert not decide_click(vague, SAFE_DEMO).allowed


def test_fuzz_submit_refuses_checkout_and_payment():
    checkout = classify_control(text="Place Order", tag="button",
                                type_attr="button")
    assert not decide_click(checkout, CHAOS, fuzz_submit=True).allowed
    submit = classify_control(text="Send feedback", tag="button",
                              type_attr="submit", form_action="/feedback",
                              form_method="post")
    assert not decide_click(submit, SAFE_PUBLIC, fuzz_submit=True).allowed
    assert decide_click(submit, CHAOS, fuzz_submit=True).allowed


def test_safe_controls_allowed_in_safe_live():
    search = classify_control(text="Search", tag="button", type_attr="button")
    assert decide_click(search, SAFE_PUBLIC).allowed
    nav = classify_control(text="Products", href="/products", tag="a")
    assert decide_click(nav, SAFE_PUBLIC).allowed


# -- persona crash / timeout isolation -------------------------------------

def fake_ctx() -> PersonaContext:
    return PersonaContext(
        config=ScanConfig(target_url="https://example.com/",
                          page_timeout_ms=1_000,
                          persona_timeout_ms=5_000),
        policy=SAFE_PUBLIC,
        target=ValidatedTarget(
            url="https://example.com/", scheme="https",
            hostname="example.com", port=443,
            resolved_ips=("93.184.216.34",)),
        runner=None,
    )


def test_persona_crash_becomes_error_entry():
    async def boom(_ctx):
        raise ValueError("kaboom")

    result = asyncio.run(run_persona(
        PersonaName.RTL_BREAKER, fake_ctx(), fn=boom))
    assert result.findings == []
    assert result.errors and "could not finish" in result.errors[0] and "kaboom" not in result.errors[0]


def test_persona_timeout_becomes_error_entry():
    async def slow(_ctx):
        await asyncio.sleep(30)
        return PersonaResult(persona=PersonaName.RTL_BREAKER)

    ctx = fake_ctx()
    ctx.config = ScanConfig(target_url="https://example.com/",
                            persona_timeout_ms=5_000,
                            page_timeout_ms=1_000)
    # Shrink the effective wait by monkeypatching config value post-hoc
    # is blocked by validation floors; instead assert the wrapper uses
    # wait_for by giving it a tiny timeout via object.__setattr__.
    object.__setattr__(ctx.config, "persona_timeout_ms", 50)
    result = asyncio.run(run_persona(PersonaName.RTL_BREAKER, ctx, fn=slow))
    assert result.errors and "timed out" in result.errors[0]


# -- double clicker must not submit on a real Safe Live target -------------

class _FakeLocator:
    @property
    def first(self):
        return self

    async def click(self, **_kw):
        raise AssertionError("persona clicked a control it must not click")


class _FakePage:
    url = "https://shop.example.com/checkout"

    async def wait_for_timeout(self, _ms):
        return None

    async def evaluate(self, _js, *_args):
        return {
            "url": self.url, "title": "Checkout", "lang": "en", "dir": "ltr",
            "viewport_width": 1440, "viewport_height": 900,
            "scroll_width": 1440, "client_width": 1440,
            "body_text_sample": "Checkout Place Order",
            "elements": [
                {"tag": "button", "selector": "#place-order-btn",
                 "name": "Place Order", "text": "Place Order",
                 "type": "button", "visible": True, "disabled": False,
                 "box": {"x": 0, "y": 0, "width": 120, "height": 40,
                         "right": 120, "bottom": 40}},
                {"tag": "button", "selector": "#pay-btn",
                 "name": "Pay now", "text": "Pay now",
                 "type": "button", "visible": True, "disabled": False,
                 "box": {"x": 0, "y": 50, "width": 120, "height": 40,
                         "right": 120, "bottom": 90}},
            ],
            "fields": [], "images": [], "text_samples": [],
        }

    def locator(self, _selector):
        return _FakeLocator()


class _FakeHandle:
    def __init__(self):
        self.page = _FakePage()
        self.requests = []
        self.dialogs_seen = 0

    async def goto(self, _url):
        return None

    async def screenshot(self, _name, **_kw):
        return None

    async def close(self):
        return None

    def post_requests(self):
        return []


class _FakeRunner:
    async def new_page(self, _viewport):
        return _FakeHandle()


def test_double_clicker_safe_live_public_never_submits():
    ctx = PersonaContext(
        config=ScanConfig(target_url="https://shop.example.com/checkout"),
        policy=SAFE_PUBLIC,
        target=ValidatedTarget(
            url="https://shop.example.com/checkout", scheme="https",
            hostname="shop.example.com", port=443,
            resolved_ips=("93.184.216.34",)),
        runner=_FakeRunner(),
    )
    result = asyncio.run(run_double_clicker(ctx))
    assert result.findings == []
    assert any("restricted" in e and "did not double-click" in e
               for e in result.errors)


# -- dead-control probe (bug 4 regression) --------------------------------

def _probe_state(**overrides):
    base = {"url": "http://localhost:3001/", "text_hash": "abc",
            "scroll_y": 0, "dom_nodes": 120, "body_class": "",
            "expanded": 0, "dialogs": 0, "requests": 3}
    base.update(overrides)
    return base


def test_probe_scroll_jitter_is_not_an_effect_but_page_scroll_is():
    # State is captured after scroll-into-view, so the dead Apply
    # Coupon shows no change at all; small jitter is not an effect,
    # but a control that scrolls the page (e.g. "scroll to products")
    # demonstrably did something and must not be called dead.
    assert not probe_had_effect(_probe_state(scroll_y=640),
                                _probe_state(scroll_y=648))
    assert probe_had_effect(_probe_state(scroll_y=640),
                            _probe_state(scroll_y=120))


def test_probe_real_effects_count():
    assert probe_had_effect(_probe_state(), _probe_state(text_hash="def"))
    assert probe_had_effect(_probe_state(), _probe_state(requests=4))
    assert probe_had_effect(
        _probe_state(), _probe_state(url="http://localhost:3001/checkout"))
    assert probe_had_effect(_probe_state(), _probe_state(dialogs=1))
    assert probe_had_effect(_probe_state(), _probe_state(expanded=1))


def test_coupon_probe_allowed_safe_live_but_danger_never():
    coupon = classify_control(text="Apply Coupon", tag="button",
                              type_attr="button")
    assert decide_click(coupon, SAFE_PUBLIC).allowed
    for label in ("Delete item", "Pay now", "Click Here", "Mystery"):
        control = classify_control(text=label, tag="button",
                                   type_attr="button")
        assert not decide_click(control, SAFE_PUBLIC).allowed, label


# -- flaky network search selection + outcome (bug 8 regression) ----------

def _el(**overrides):
    base = dict(tag="button", selector="#btn", name="", text="",
                type="button", visible=True, disabled=False)
    base.update(overrides)
    return InteractiveElement(**base)


def test_search_control_is_button_not_input():
    # The input's placeholder becomes its accessible name and it comes
    # first in DOM order; clicking it triggers nothing (bug 8 miss).
    elements = [
        _el(tag="input", selector="#search-input", type="text",
            name="Search products...", text=""),
        _el(tag="button", selector="#search-btn", name="Search",
            text="Search"),
    ]
    chosen = select_search_control(elements, SAFE_PUBLIC)
    assert chosen is not None and chosen.selector == "#search-btn"


def test_search_field_prefers_search_hint():
    fields = [
        FormField(tag="input", selector="#coupon-input", type="text",
                  placeholder="Coupon code"),
        FormField(tag="input", selector="#search-input", type="text",
                  placeholder="Search products..."),
    ]
    chosen = select_search_field(fields)
    assert chosen is not None and chosen.selector == "#search-input"


def test_flaky_outcome_stuck_vs_healthy():
    stuck = "Developer Gear Store Searching... Obsidian Keyboard"
    assert classify_flaky_outcome(
        stuck, stuck, has_new_errors=True) == "stuck"
    # Completed search: results rendered, loading cleared.
    assert classify_flaky_outcome(
        stuck, 'Found 2 item(s) for "keyboard"',
        has_new_errors=False) is None
    # Error UI shown: healthy handling even with console noise.
    assert classify_flaky_outcome(
        stuck, "Something went wrong. Please try again.",
        has_new_errors=True) is None
    # No loading, unhandled error only.
    assert classify_flaky_outcome(
        "Store", "Store", has_new_errors=True) == "unhandled"
    assert classify_flaky_outcome(
        "Store", "Store", has_new_errors=False) is None
