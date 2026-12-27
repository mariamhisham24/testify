"""Entry-gate tests: country/language/cookie/continue gates.

Pure detection/choice over HTML fixtures parsed into snapshots, the
runner executor against a fake page (click order, stacking,
unpassable), and orchestrator/persona wiring with fakes: gate passed
=> real pages audited + repro step 0; gate unpassable => limited
coverage (entry_gate), personas capped, duplicates deduped.
"""

import asyncio
from html.parser import HTMLParser

from app.engine.classify import ActionClass, classify_gate_control
from app.engine.coverage import (
    PageCoverageFacts,
    compute_coverage,
    coverage_verdict_text,
)
from app.engine.dom import PageSnapshot, extract_snapshot
from app.engine.gates import (
    detect_gate,
    persona_work_capped,
    snapshot_fingerprint,
)
from app.engine.guardrails import (
    GuardrailConfig,
    ScanAction,
    ValidatedTarget,
    policy_for_mode,
)
from app.engine.orchestrator import run_scan
from app.engine.personas import PersonaContext, run_persona
from app.engine.runner import pass_entry_gate
from app.engine.schemas import (
    DESKTOP,
    Finding,
    PersonaName,
    PersonaResult,
    ScanConfig,
    ScanMode,
    Severity,
)

SAFE_PUBLIC = policy_for_mode(ScanMode.SAFE_LIVE)


# ---------------------------------------------------------------------------
# HTML fixture -> snapshot (no browser, no extra deps)
# ---------------------------------------------------------------------------

class _FixtureParser(HTMLParser):
    _INTERACTIVE = ("a", "button", "input", "select")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements = []
        self.fields = []
        self.body_parts = []
        self._stack = []  # (tag, attrs, text_parts, element_dict|None)
        self._form = None
        self._counts = {}

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "form":
            self._form = attr
        element = None
        if tag in self._INTERACTIVE:
            self._counts[tag] = self._counts.get(tag, 0) + 1
            selector = f"#{attr['id']}" if attr.get("id") else \
                f"{tag}:nth-of-type({self._counts[tag]})"
            element = {
                "tag": tag, "selector": selector,
                "name": attr.get("aria-label", ""), "text": "",
                "role": attr.get("role", ""), "href": attr.get("href", ""),
                "type": attr.get("type", "button" if tag == "button" else ""),
                "visible": "hidden" not in attr
                and "display:none" not in attr.get("style", "").replace(" ", ""),
                "disabled": "disabled" in attr,
                "in_form": self._form is not None,
                "form_action": (self._form or {}).get("action", ""),
                "form_method": (self._form or {}).get("method", ""),
                "box": {"x": 0, "y": 0, "width": 100, "height": 40,
                        "right": 100, "bottom": 40},
            }
            self.elements.append(element)
            if tag in ("input", "select"):
                self.fields.append({
                    "tag": tag, "selector": selector,
                    "type": attr.get("type", "text"),
                    "name": attr.get("name", ""),
                    "label": attr.get("aria-label", ""),
                    "visible": element["visible"],
                    "in_form": element["in_form"],
                })
        self._stack.append((tag, attr, [], element))

    def handle_data(self, data):
        if data.strip():
            self.body_parts.append(data.strip())
        for _tag, _attr, parts, _el in self._stack:
            parts.append(data)

    def handle_endtag(self, tag):
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i][0] == tag:
                _tag, _attr, parts, element = self._stack.pop(i)
                if element is not None:
                    text = " ".join("".join(parts).split())
                    element["text"] = text
                    if not element["name"]:
                        element["name"] = text
                break
        if tag == "form":
            self._form = None


def snapshot_from_html(html, url="https://shop.example/"):
    parser = _FixtureParser()
    parser.feed(html)
    return PageSnapshot.from_dict({
        "url": url, "title": "Shop", "lang": "en", "dir": "ltr",
        "viewport_width": 1440, "viewport_height": 900,
        "scroll_width": 1440, "client_width": 1440,
        "body_text_sample": " ".join(parser.body_parts),
        "h1_count": 1, "has_meta_viewport": True,
        "elements": parser.elements, "fields": parser.fields,
        "images": [], "text_samples": [],
    })


def el(selector, name, **overrides):
    base = {
        "tag": "button", "selector": selector, "name": name, "text": name,
        "role": "", "href": "", "type": "button", "visible": True,
        "disabled": False, "in_form": False, "form_action": "",
        "form_method": "",
        "box": {"x": 0, "y": 0, "width": 100, "height": 40,
                "right": 100, "bottom": 40},
    }
    base.update(overrides)
    return base


def snap(body, elements, **overrides):
    data = {
        "url": "https://shop.example/", "title": "Shop", "lang": "en",
        "dir": "ltr", "viewport_width": 1440, "viewport_height": 900,
        "scroll_width": 1440, "client_width": 1440,
        "body_text_sample": body, "h1_count": 1,
        "has_meta_viewport": True, "elements": elements,
        "fields": [], "images": [], "text_samples": [],
    }
    data.update(overrides)
    return PageSnapshot.from_dict(data)


COUNTRY_MODAL_HTML = """
<html><body>
  <div role="dialog">
    <h2>Select your country</h2>
    <button id="sa">Saudi Arabia</button>
    <button id="eg">Egypt</button>
    <button id="continue">Continue</button>
  </div>
  <main><h1>Store</h1><a href="/products">Products</a></main>
</body></html>
"""

COUNTRY_PAGE_AR_HTML = """
<html><body>
  <h1>اختر الدولة</h1>
  <form action="/set-country" method="post">
    <button id="sa" type="submit">السعودية</button>
    <button id="eg" type="submit">مصر</button>
    <button id="go" type="submit">متابعة</button>
  </form>
</body></html>
"""

COOKIE_HTML = """
<html><body>
  <div><p>We use cookies to improve your experience.</p>
  <button id="reject">Reject all</button>
  <button id="accept">Accept all cookies</button></div>
  <main><h1>Store</h1></main>
</body></html>
"""


# ---------------------------------------------------------------------------
# Detection + choice (pure)
# ---------------------------------------------------------------------------

def test_country_modal_prefers_egypt_over_document_order():
    plan = detect_gate(snapshot_from_html(COUNTRY_MODAL_HTML))
    assert plan is not None and plan.kind == "country" and plan.passable
    assert plan.option_label == "Egypt" and plan.option_selector == "#eg"
    assert plan.confirm_label == "Continue"
    assert plan.confirm_selector == "#continue"
    assert plan.repro_step == "Chose country: Egypt"


def test_country_page_arabic_prefers_masr_and_arabic_confirm():
    plan = detect_gate(snapshot_from_html(COUNTRY_PAGE_AR_HTML))
    assert plan is not None and plan.kind == "country"
    assert plan.option_label == "مصر" and plan.option_selector == "#eg"
    assert plan.confirm_label == "متابعة"
    assert plan.repro_step == "Chose country: مصر"


def test_language_gate_prefers_arabic():
    plan = detect_gate(snap(
        "اختر اللغة English العربية متابعة",
        [el("#en", "English"), el("#ar", "العربية"), el("#go", "متابعة")]))
    assert plan.kind == "language"
    assert plan.option_label == "العربية"
    assert plan.repro_step == "Chose language: العربية"


def test_first_enabled_option_when_no_egypt_or_arabic():
    plan = detect_gate(snap(
        "Select your country Egypt Saudi Arabia UAE Continue",
        [el("#eg", "Egypt", disabled=True),
         el("#sa", "Saudi Arabia"), el("#ae", "UAE"),
         el("#go", "Continue")]))
    # Egypt disabled -> first enabled in document order.
    assert plan.option_selector == "#sa"


def test_cookie_banner_en_and_ar():
    plan = detect_gate(snapshot_from_html(COOKIE_HTML))
    assert plan.kind == "cookie" and plan.option_selector == "#accept"
    assert plan.repro_step == "Accepted cookies"

    plan_ar = detect_gate(snap(
        "نستخدم ملفات تعريف الارتباط لتحسين تجربتك قبول رفض",
        [el("#r", "رفض"), el("#a", "قبول")]))
    assert plan_ar.kind == "cookie" and plan_ar.option_selector == "#a"


def test_continue_gate_thin_page_only():
    plan = detect_gate(snap("Welcome to our store", [el("#enter", "Enter site")]))
    assert plan.kind == "continue" and plan.option_selector == "#enter"

    rich = [el(f"#p{i}", f"Product {i}", tag="a", href=f"/p{i}")
            for i in range(30)] + [el("#c", "Continue")]
    assert detect_gate(snap("Products and offers " * 40, rich)) is None


def test_footer_country_switcher_on_rich_page_is_not_a_gate():
    rich = [el(f"#p{i}", f"Product {i}", tag="a", href=f"/p{i}")
            for i in range(60)]
    rich += [el("#eg", "Egypt", tag="a", href="/eg"),
             el("#sa", "Saudi Arabia", tag="a", href="/sa")]
    assert detect_gate(snap("Sale new arrivals " * 60, rich)) is None


def test_select_dropdown_gate_candidates_egypt_first():
    plan = detect_gate(snapshot_from_html("""
      <html><body><h2>Select your country</h2>
      <select id="country" aria-label="Country">
        <option value="sa">Saudi Arabia</option>
        <option value="eg">Egypt</option>
      </select>
      <button id="go">Continue</button></body></html>"""))
    assert plan.kind == "country" and plan.option_tag == "select"
    assert plan.option_selector == "#country"
    assert plan.option_candidates[:2] == ("Egypt", "مصر")
    assert plan.confirm_selector == "#go"


def test_hidden_radio_country_option_is_planned():
    plan = detect_gate(snap(
        "اختر الدولة مصر السعودية",
        [el("#eg", "مصر", tag="input", type="radio", visible=False),
         el("#sa", "السعودية", tag="input", type="radio", visible=False)]))
    assert plan.option_selector == "#eg"


def test_locale_query_href_option():
    plan = detect_gate(snap(
        "Select your country",
        [el("#sa", "SA store", tag="a", href="/?country=SA"),
         el("#eg", "EG store", tag="a", href="/?country=EG")]))
    assert plan.option_selector == "#eg"


def test_captcha_and_password_pages_are_never_gates():
    assert detect_gate(snap(
        "Verify you are human Select your country Egypt Continue",
        [el("#eg", "Egypt"), el("#c", "Continue")])) is None
    assert detect_gate(snap(
        "Select your country Egypt Continue",
        [el("#eg", "Egypt"), el("#c", "Continue")],
        fields=[{"tag": "input", "selector": "#pw", "type": "password",
                 "name": "pw", "label": "Password", "visible": True}])) is None


# ---------------------------------------------------------------------------
# Safety: never login / checkout / payment / destructive
# ---------------------------------------------------------------------------

def test_gate_classification_refuses_dangerous_controls():
    for label, kwargs in [
        ("Log in", dict(tag="a", href="/login")),
        ("تسجيل الدخول", dict(tag="button")),
        ("Checkout", dict(tag="a", href="/checkout")),
        ("Continue to checkout", dict(tag="button")),
        ("Pay now", dict(tag="button")),
        ("Delete account", dict(tag="button")),
        ("Subscribe", dict(tag="button", type_attr="submit",
                           form_method="post")),
        ("Enter your email", dict(tag="button")),
    ]:
        result = classify_gate_control(
            text=label, gate_kind="country", known_option=True, **kwargs)
        assert result.action_class is not ActionClass.GATE, label
    # The gate exception itself: submit-type country + confirm are
    # GATE (-> CLICK_CTA, allowed in Safe Live), not SUBMIT.
    for label in ("مصر", "Continue", "متابعة", "Accept all cookies"):
        result = classify_gate_control(
            text=label, tag="button", type_attr="submit",
            form_action="/set-country", form_method="post",
            gate_kind="country", known_option=True)
        assert result.action_class is ActionClass.GATE, label
        assert result.scan_action is ScanAction.CLICK_CTA
        SAFE_PUBLIC.assert_action_allowed(result.scan_action)


def test_gate_with_only_login_checkout_options_is_unpassable():
    plan = detect_gate(snap(
        "Select your country Log in Checkout Pay now",
        [el("#login", "Log in", tag="a", href="/login"),
         el("#co", "Checkout", tag="a", href="/checkout"),
         el("#pay", "Pay now")]))
    assert plan is not None and not plan.passable
    assert plan.option_selector is None and plan.confirm_selector is None


def test_confirm_is_never_a_login_or_checkout_button():
    plan = detect_gate(snap(
        "Select your country Egypt Log in Checkout",
        [el("#eg", "Egypt"),
         el("#login", "Log in", tag="a", href="/login"),
         el("#co", "Checkout", tag="a", href="/checkout")]))
    assert plan.option_selector == "#eg"
    assert plan.confirm_selector is None


def test_cookie_banner_without_accept_is_unpassable_not_clicked():
    rich = [el(f"#p{i}", f"Product {i}", tag="a", href=f"/p{i}")
            for i in range(50)]
    plan = detect_gate(snap(
        "We use cookies to improve your experience. " + "Sale " * 100,
        rich + [el("#r", "Reject all"), el("#m", "Manage preferences")]))
    assert plan.kind == "cookie" and not plan.passable
    assert plan.option_selector is None


# ---------------------------------------------------------------------------
# Coverage + fingerprint + cap (pure)
# ---------------------------------------------------------------------------

def test_unpassable_gate_coverage_is_limited_entry_gate():
    coverage = compute_coverage([PageCoverageFacts(
        url="https://shop.example/", audited=True, elements_seen=4,
        entry_gate_detected=True, entry_gate_passed=False)])
    assert coverage["level"] == "limited"
    assert coverage["blocked_reason"] == "entry_gate"
    assert coverage["entry_gate"] == {
        "detected": True, "passed": False, "steps": []}
    verdict = coverage_verdict_text(coverage)
    assert "entry gate" in verdict and "could not pass" in verdict


def test_passed_gate_coverage_reflects_real_pages():
    coverage = compute_coverage([
        PageCoverageFacts(
            url="https://shop.example/", audited=True, elements_seen=30,
            entry_gate_detected=True, entry_gate_passed=True,
            entry_gate_steps=("Chose country: Egypt",)),
        PageCoverageFacts(
            url="https://shop.example/products", audited=True,
            elements_seen=20),
        PageCoverageFacts(
            url="https://shop.example/eg", audited=True, elements_seen=30,
            duplicate=True),
    ])
    assert coverage["level"] == "full"
    assert coverage["pages_audited"] == 2
    assert coverage["pages_attempted"] == 2
    assert coverage["duplicate_pages"] == 1
    assert coverage["entry_gate"]["passed"] is True
    assert coverage["entry_gate"]["steps"] == ["Chose country: Egypt"]


def test_fingerprint_ignores_url_and_cap_rule():
    a = snap("Select your country Egypt Saudi Arabia",
             [el("#eg", "Egypt"), el("#sa", "Saudi Arabia")],
             url="https://shop.example/eg")
    b = snap("Select your country Egypt Saudi Arabia",
             [el("#eg", "Egypt"), el("#sa", "Saudi Arabia")],
             url="https://shop.example/sa")
    c = snap("Real store products", [el("#p", "Products", tag="a",
                                        href="/products")])
    assert snapshot_fingerprint(a) == snapshot_fingerprint(b)
    assert snapshot_fingerprint(a) != snapshot_fingerprint(c)
    assert persona_work_capped(distinct_audited_pages=1, gate_unpassed=True)
    assert not persona_work_capped(distinct_audited_pages=2,
                                   gate_unpassed=True)
    assert not persona_work_capped(distinct_audited_pages=1,
                                   gate_unpassed=False)


# ---------------------------------------------------------------------------
# Executor against a fake page
# ---------------------------------------------------------------------------

def snapshot_dict(body, elements, url="https://shop.example/"):
    return {
        "url": url, "title": "Shop", "lang": "en", "dir": "ltr",
        "viewport_width": 1440, "viewport_height": 900,
        "scroll_width": 1440, "client_width": 1440,
        "body_text_sample": body, "h1_count": 1,
        "has_meta_viewport": True, "elements": elements,
        "fields": [], "images": [], "text_samples": [],
    }


STORE = snapshot_dict(
    "Developer Gear Store products offers " * 10,
    [el(f"#p{i}", f"Product {i}", tag="a", href=f"/products/{i}")
     for i in range(12)])
GATE = snapshot_dict(
    "Select your country Saudi Arabia Egypt Continue",
    [el("#sa", "Saudi Arabia"), el("#eg", "Egypt"), el("#go", "Continue")])


class FakeLocator:
    def __init__(self, page, selector):
        self._page, self._selector = page, selector

    @property
    def first(self):
        return self

    async def click(self, **_kw):
        self._page.clicks.append(self._selector)
        nxt = self._page.transitions.get(self._selector)
        if nxt:
            self._page.state = nxt

    async def select_option(self, *, label, **_kw):
        self._page.clicks.append(f"select:{label}")
        if label not in self._page.selectable:
            raise RuntimeError(f"no option {label}")
        nxt = self._page.transitions.get(f"select:{label}")
        if nxt:
            self._page.state = nxt


class FakeGatePage:
    """states: name -> snapshot dict; transitions: selector -> state."""

    def __init__(self, states, transitions, *, initial="gate",
                 selectable=(), clicks=None):
        self._states = states
        self.transitions = transitions
        self.state = initial
        self.selectable = set(selectable)
        self.clicks = clicks if clicks is not None else []
        self.url = "https://shop.example/"

    async def evaluate(self, script, *_args):
        if "sel.options" in script:
            return "Saudi Arabia"  # first-enabled fallback label
        data = dict(self._states[self.state])
        data["url"] = self.url
        return data

    async def wait_for_timeout(self, _ms):
        return None

    async def wait_for_load_state(self, *_a, **_kw):
        return None

    def locator(self, selector):
        return FakeLocator(self, selector)


class FakeHandle:
    def __init__(self, page):
        self.page = page
        self.requests = []
        self.dialogs_seen = 0

    async def goto(self, url, wait_until="domcontentloaded"):
        self.page.url = url
        return None

    async def screenshot(self, _name, **_kw):
        return None

    async def close(self):
        return None


def run_gate(page):
    handle = FakeHandle(page)
    outcome = asyncio.run(pass_entry_gate(
        handle, policy=SAFE_PUBLIC,
        snapshot=PageSnapshot.from_dict(page._states[page.state])))
    return handle, outcome


def test_executor_clicks_egypt_then_confirm_when_gate_stays():
    # Option click selects Egypt but the modal stays until Continue.
    selected = snapshot_dict(
        "Select your country Saudi Arabia Egypt Continue",
        [el("#sa", "Saudi Arabia"), el("#eg", "Egypt"), el("#go", "Continue")])
    page = FakeGatePage(
        {"gate": GATE, "selected": selected, "store": STORE},
        {"#eg": "selected", "#go": "store"})
    _handle, outcome = run_gate(page)
    assert page.clicks == ["#eg", "#go"]
    assert outcome.detected and outcome.passed
    assert outcome.repro_steps == ("Chose country: Egypt",)
    assert outcome.reason == ""


def test_executor_stacks_country_then_cookie():
    both = snapshot_dict(
        "Select your country Egypt Saudi Arabia. "
        "We use cookies to improve your experience.",
        [el("#eg", "Egypt"), el("#sa", "Saudi Arabia"),
         el("#accept", "Accept all cookies")])
    cookie_only = snapshot_dict(
        "We use cookies to improve your experience. Accept all cookies",
        [el("#accept", "Accept all cookies")])
    page = FakeGatePage(
        {"gate": both, "cookie": cookie_only, "store": STORE},
        {"#eg": "cookie", "#accept": "store"})
    _handle, outcome = run_gate(page)
    assert page.clicks == ["#eg", "#accept"]
    assert outcome.passed
    assert outcome.repro_steps == ("Chose country: Egypt", "Accepted cookies")


def test_executor_unpassable_gate_clicks_once_and_reports_entry_gate():
    page = FakeGatePage({"gate": GATE}, {})  # clicks change nothing
    _handle, outcome = run_gate(page)
    # Egypt + Continue tried once; no re-click loop burning budget.
    assert page.clicks == ["#eg", "#go"]
    assert outcome.detected and not outcome.passed
    assert outcome.reason == "entry_gate"


def test_executor_select_dropdown_chooses_egypt_label():
    gate = snapshot_dict(
        "Select your country Saudi Arabia Egypt Continue",
        [el("#country", "Country", tag="select", type=""),
         el("#go", "Continue")])
    page = FakeGatePage(
        {"gate": gate, "store": STORE},
        {"select:Egypt": "store"}, selectable={"Saudi Arabia", "Egypt"})
    _handle, outcome = run_gate(page)
    assert page.clicks == ["select:Egypt"]
    assert outcome.passed
    assert outcome.repro_steps == ("Chose country: Egypt",)


def test_executor_no_gate_no_clicks():
    page = FakeGatePage({"gate": STORE}, {})
    _handle, outcome = run_gate(page)
    assert page.clicks == []
    assert not outcome.detected and outcome.reason == ""


# ---------------------------------------------------------------------------
# Persona wiring: _open replays the gate in the fresh context
# ---------------------------------------------------------------------------

def test_persona_open_passes_gate_and_prepends_repro_step():
    clicks = []

    class Runner:
        async def new_page(self, _viewport):
            page = FakeGatePage(
                {"gate": GATE, "store": STORE}, {"#eg": "store"},
                clicks=clicks)
            return FakeHandle(page)

    async def persona_fn(ctx):
        # Persona body runs after _open in real personas; here we
        # exercise _open through a real persona-shaped flow.
        from app.engine.personas import _open
        handle = await _open(ctx, DESKTOP)
        try:
            snapshot = await extract_snapshot(handle.page)
            assert len(snapshot.elements) == 12  # store, not gate
        finally:
            await handle.close()
        return PersonaResult(persona=PersonaName.DOUBLE_CLICKER, findings=[
            Finding(persona=PersonaName.DOUBLE_CLICKER,
                    title="Dead control: 'Product 1' does nothing",
                    severity=Severity.MEDIUM,
                    page_url="https://shop.example/", selector="#p1",
                    repro_steps=["Open https://shop.example/",
                                 "Click Product 1"])])

    ctx = PersonaContext(
        config=ScanConfig(target_url="https://shop.example/"),
        policy=SAFE_PUBLIC,
        target=ValidatedTarget(
            url="https://shop.example/", scheme="https",
            hostname="shop.example", port=443,
            resolved_ips=("93.184.216.34",)),
        runner=Runner(),
    )
    result = asyncio.run(run_persona(
        PersonaName.DOUBLE_CLICKER, ctx, fn=persona_fn))
    assert clicks == ["#eg"]
    assert result.findings[0].repro_steps[0] == "Chose country: Egypt"
    assert result.debug[0]["event"] == "entry_gate"
    assert result.debug[0]["passed"] is True


# ---------------------------------------------------------------------------
# Orchestrator wiring with fakes
# ---------------------------------------------------------------------------

def _local_resolver(_hostname, _port):
    return ["127.0.0.1"]


class ScanFakeRunner:
    """Root opens behind a gate; /products is a real page.

    With ``passable=False`` the gate offers only login/checkout and
    /login serves the identical gate content (fingerprint duplicate).
    """

    def __init__(self, *, passable, clicks):
        self._passable = passable
        self._clicks = clicks
        self.request_count = 5
        self.active_handles = []

    async def new_page(self, _viewport):
        if self._passable:
            states = {"gate": GATE, "store": STORE, "products": snapshot_dict(
                "All products catalogue prices " * 10,
                [el(f"#item{i}", f"Item {i}", tag="a", href=f"/item/{i}")
                 for i in range(10)] + [
                    el("#home", "Home", tag="a", href="/")],
                url="http://localhost:3001/products")}
            # Store links must lead somewhere discoverable.
            states["store"] = snapshot_dict(
                "Developer Gear Store products offers " * 10,
                [el("#go-products", "Products", tag="a", href="/products")]
                + [el(f"#p{i}", f"Product {i}", tag="a",
                      href=f"/products/{i}") for i in range(11)])
            page = FakeGatePage(states, {"#eg": "store"},
                                clicks=self._clicks)
        else:
            gate = snapshot_dict(
                "Select your country Log in Checkout",
                [el("#login", "Log in", tag="a", href="/login"),
                 el("#co", "Checkout", tag="a", href="/checkout")],
                url="http://localhost:3001/")
            page = FakeGatePage({"gate": gate}, {}, clicks=self._clicks)
        handle = FakeHandle(page)
        outer = self
        original_goto = handle.goto

        async def goto(url, wait_until="domcontentloaded"):
            await original_goto(url)
            if url.endswith("/products"):
                page.state = "products"
            elif not outer._passable:
                page.state = "gate"  # /login flips back to same gate
            else:
                page.state = "gate"  # fresh context: gate is back
            return None

        handle.goto = goto
        return handle

    async def close(self):
        return None


def _run_scan(*, passable):
    clicks = []
    persona_calls = []

    async def persona_runner(name, ctx):
        persona_calls.append(name)
        return PersonaResult(persona=name, findings=[Finding(
            persona=name, title="Dead control: 'Products' does nothing",
            severity=Severity.MEDIUM, page_url=ctx.target.url,
            selector="#go-products",
            repro_steps=[f"Open {ctx.target.url}", "Click Products"])])

    events = []
    outcome = asyncio.run(run_scan(
        ScanConfig(target_url="http://localhost:3001/", max_pages=3,
                   personas=[PersonaName.DOUBLE_CLICKER],
                   viewports=[DESKTOP]),
        guardrail_config=GuardrailConfig(allow_local_targets=True),
        progress=events.append,
        runner_factory=lambda c, p, root: ScanFakeRunner(
            passable=passable, clicks=clicks),
        persona_runner=persona_runner,
        resolver=_local_resolver,
    ))
    return outcome, events, clicks, persona_calls


def test_scan_passes_gate_audits_real_pages_repro_step_zero():
    outcome, events, clicks, persona_calls = _run_scan(passable=True)
    assert "#eg" in clicks
    assert outcome.pages_visited == [
        "http://localhost:3001/", "http://localhost:3001/products"]
    assert outcome.coverage["level"] == "full"
    assert outcome.coverage["entry_gate"] == {
        "detected": True, "passed": True,
        "steps": ["Chose country: Egypt"]}
    assert persona_calls  # personas ran on the real pages
    assert outcome.verified_findings
    for finding in outcome.verified_findings:
        assert finding.repro_steps[0] == "Chose country: Egypt"
    assert any(e["message"] == "Entry gate: Chose country: Egypt"
               for e in events)


def test_scan_unpassable_gate_limits_coverage_and_caps_personas():
    outcome, _events, clicks, persona_calls = _run_scan(passable=False)
    assert clicks == []  # login/checkout never clicked
    assert persona_calls == []  # capped: <2 distinct pages
    assert outcome.pages_visited == ["http://localhost:3001/"]
    assert outcome.coverage["level"] == "limited"
    assert outcome.coverage["blocked_reason"] == "entry_gate"
    assert outcome.coverage["duplicate_pages"] >= 1  # /login flip deduped
    assert "entry gate" in (outcome.summary_verdict or "")
    double_clicker = next(
        r for r in outcome.persona_results
        if r.persona is PersonaName.DOUBLE_CLICKER)
    assert any("entry gate could not be passed" in e
               for e in double_clicker.errors)
    # Scores are not a fake clean 100 over an unseen site: coverage
    # is limited and the verdict says why (static audit still ran).
    assert outcome.coverage["pages_audited"] == 1
