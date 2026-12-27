"""Five deterministic adversarial personas.

(The sixth engine component, ``PersonaName.UX_AUDITOR``, is the static
UX/accessibility audit in ``app.engine.orchestrator`` — it never clicks
and is deliberately not in the PERSONAS registry below.)

Each persona is a script, not an LLM improvisation: same page in,
same actions out. Every click/fill/submit is classified first
(``app.engine.classify``) and gated through
``ModePolicy.assert_action_allowed`` — personas never click payment
controls (forbidden in every mode), never submit on a real site in
Safe Live, and treat ambiguous controls as destructive (default-deny).

Findings are born unverified (``verified_2_of_2=False``); the verifier
replays them in fresh contexts and only 2/2 reproductions may reach a
customer report. A persona that crashes or times out returns a
``PersonaResult`` with an error entry — it never kills the scan.

Honesty rules baked in:
- Restricted behaviour is reported as a restriction note, not silently
  skipped (e.g. Double Clicker on a real Safe Live target does not
  submit and says so).
- Dead-control findings require an observed click with zero effect
  (URL, DOM text, scroll, dialogs, network all unchanged), not just a
  static heuristic.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

from app.engine.classify import (
    ActionClass,
    Classification,
    classify_control,
)
from app.engine.dom import (
    InteractiveElement,
    PageSnapshot,
    analyze_snapshot,
    dead_control_candidates,
    extract_snapshot,
)
from app.engine.guardrails import (
    ModePolicy,
    PolicyViolation,
    ScanAction,
    ValidatedTarget,
)
from app.engine.gates import prepend_gate_steps
from app.engine.runner import pass_entry_gate, sanitize_url
from app.engine.schemas import (
    DESKTOP,
    Finding,
    FindingCategory,
    PersonaName,
    PersonaResult,
    ScanConfig,
    Severity,
    Viewport,
)

logger = logging.getLogger(__name__)

MAX_CONTROLS_PER_PERSONA = 5
MAX_FIELDS_PER_PERSONA = 6


@dataclass
class PersonaContext:
    config: ScanConfig
    policy: ModePolicy
    target: ValidatedTarget
    runner: Any  # BrowserRunner (duck-typed for tests)
    # Entry gate passed in _open (fresh context => gate replays
    # deterministically, same Egypt/Arabic/first-enabled choice).
    # run_persona prepends these as repro step 0 on findings.
    gate_steps: list[str] = field(default_factory=list)
    gate_unpassed: bool = False
    actions: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class ClickDecision:
    allowed: bool
    action: ScanAction
    reason: str = ""


def decide_click(
    classification: Classification,
    policy: ModePolicy,
    *,
    double: bool = False,
    fuzz_submit: bool = False,
) -> ClickDecision:
    """Map a classification onto the policy. Pure; unit-tested.

    Payment always resolves to COMPLETE_REAL_PAYMENT, which no policy
    allows. Ambiguous resolves to DESTRUCTIVE_ACTION (default-deny).
    """
    if fuzz_submit:
        action = ScanAction.INPUT_FUZZ_SUBMIT
        if classification.action_class in (
            ActionClass.PAYMENT, ActionClass.CHECKOUT, ActionClass.DESTRUCTIVE,
            ActionClass.AMBIGUOUS,
        ):
            return ClickDecision(
                False, action,
                f"fuzz-submit refused for {classification.action_class.value} control",
            )
    elif double and classification.action_class in (
        ActionClass.SUBMIT, ActionClass.CHECKOUT,
    ):
        action = ScanAction.DOUBLE_CLICK_SUBMIT
    else:
        action = classification.scan_action
    try:
        policy.assert_action_allowed(action)
    except PolicyViolation:
        return ClickDecision(
            False, action,
            f"{action.value} not allowed in {policy.mode.value} mode",
        )
    return ClickDecision(True, action)


def classify_element(el: InteractiveElement) -> Classification:
    return classify_control(
        text=el.text, aria_label=el.name, href=el.href or None,
        type_attr=el.type or None, tag=el.tag, role=el.role or None,
        form_action=el.form_action or None,
        form_method=el.form_method or None,
    )


def _finding(
    persona: PersonaName,
    title: str,
    *,
    severity: Severity = Severity.MEDIUM,
    category: FindingCategory = FindingCategory.FUNCTIONAL,
    viewport: Viewport = DESKTOP,
    page_url: str | None = None,
    selector: str | None = None,
    repro_steps: list[str] | None = None,
    evidence: dict[str, Any] | None = None,
    screenshot_path: str | None = None,
) -> Finding:
    # A finding must carry the concrete http(s) page it was found on:
    # the verifier replays there. Transition states (about:blank,
    # chrome-error://) are not pages — never store them as page_url,
    # or replay validation rightly refuses them and a real finding
    # (or a false candidate) dies for the wrong reason.
    concrete_url = (
        sanitize_url(page_url)
        if page_url and page_url.startswith(("http://", "https://"))
        else None
    )
    merged_evidence = dict(evidence or {})
    if concrete_url:
        merged_evidence.setdefault("page_url", concrete_url)
    return Finding(
        persona=persona,
        title=title[:255],
        severity=severity,
        category=category,
        viewport=viewport.label,
        page_url=concrete_url,
        selector=selector,
        repro_steps=repro_steps or [],
        evidence=merged_evidence,
        verified_2_of_2=False,
        screenshot_path=screenshot_path,
    )


async def _open(ctx: PersonaContext, viewport: Viewport) -> Any:
    handle = await ctx.runner.new_page(viewport)
    try:
        ctx.policy.assert_action_allowed(ScanAction.NAVIGATE)
        await handle.goto(ctx.target.url)
        await handle.page.wait_for_timeout(400)
        # Entry gate first: personas audit the site behind the
        # country/language/cookie/continue gate, not the gate page.
        # Never raises; an unpassable gate is recorded on the context
        # (orchestrator caps persona work + coverage says entry_gate).
        snapshot = await extract_snapshot(handle.page)
        outcome = await pass_entry_gate(
            handle, policy=ctx.policy, snapshot=snapshot,
            target_url=ctx.target.url)
        for step in outcome.repro_steps:
            if step not in ctx.gate_steps:
                ctx.gate_steps.append(step)
        ctx.gate_unpassed = outcome.detected and not outcome.passed
    except Exception:
        await handle.close()
        raise
    return handle


async def _click(handle: Any, el: InteractiveElement, *, double: bool = False) -> None:
    locator = handle.page.locator(el.selector).first
    if double:
        # Two rapid clicks with no settle wait: that is the bug trigger.
        await locator.click(timeout=5_000)
        await locator.click(timeout=5_000)
    else:
        await locator.click(timeout=5_000)


async def _body_text(handle: Any) -> str:
    try:
        return await handle.page.evaluate(
            "() => (document.body ? document.body.innerText : '').slice(0, 8000)"
        )
    except Exception:
        return ""


async def _probe_state(handle: Any) -> dict[str, Any]:
    text = await _body_text(handle)
    try:
        dom_facts = await handle.page.evaluate(
            """() => ({
              scrollY: window.scrollY,
              nodes: document.querySelectorAll('*').length,
              bodyClass: document.body ? document.body.className : '',
              expanded: document.querySelectorAll(
                '[aria-expanded="true"]').length,
            })"""
        )
    except Exception:
        dom_facts = {}
    return {
        "url": sanitize_url(handle.page.url),
        "text_hash": hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:16],
        "scroll_y": dom_facts.get("scrollY", 0),
        "dom_nodes": dom_facts.get("nodes", 0),
        "body_class": str(dom_facts.get("bodyClass", ""))[:200],
        "expanded": dom_facts.get("expanded", 0),
        "dialogs": handle.dialogs_seen,
        "requests": len(handle.requests),
    }


def probe_had_effect(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """Did a probe click observably do anything?

    The probe scrolls the control into view BEFORE capturing the
    before-state, so Playwright's own scroll-into-view cannot
    masquerade as an effect (that masked the dead Apply Coupon,
    which sits below the fold). A large scroll *after* that point
    is the page's own doing (e.g. a "scroll to products" button)
    and counts as an effect; small jitter does not. Navigation,
    DOM text/node changes, disclosure state, dialogs, and network
    requests also count.
    """
    return bool(probe_effect_changes(before, after))


def probe_effect_changes(
    before: dict[str, Any], after: dict[str, Any]
) -> list[str]:
    """Which observable signals changed across a probe click.

    Focus/scroll-into-view jitter is deliberately absent: the
    before-state is captured after scroll+settle, and only a large
    scroll (>40px, the page's own doing) counts.
    """
    keys = ("url", "text_hash", "dom_nodes", "body_class", "expanded",
            "dialogs", "requests")
    changes = [k for k in keys if before.get(k) != after.get(k)]
    if abs((after.get("scroll_y") or 0)
           - (before.get("scroll_y") or 0)) > 40:
        changes.append("scroll_y")
    return changes


def _debug(debug: list[dict[str, Any]], **entry: Any) -> None:
    """Append one bounded transparency-trace entry.

    Callers pass only JSON-safe, secret-free facts (selectors,
    labels capped by caller, sanitized URLs without query strings).
    """
    if len(debug) < 100:
        debug.append(entry)


def _order_signal_count(text: str) -> int:
    return len(re.findall(r"order\s+(created|confirmed|placed)|تم\s+إنشاء\s+الطلب",
                          text, flags=re.IGNORECASE))


# ---------------------------------------------------------------------------
# 1. Double Clicker (+ dead-control probe)
# ---------------------------------------------------------------------------

async def run_double_clicker(ctx: PersonaContext) -> PersonaResult:
    persona = PersonaName.DOUBLE_CLICKER
    findings: list[Finding] = []
    errors: list[str] = []
    debug: list[dict[str, Any]] = []
    viewport = ctx.config.viewports[0]
    handle = await _open(ctx, viewport)
    try:
        snapshot = await extract_snapshot(handle.page)
        # Double-click candidates are submit-like *controls*, never
        # navigation. Root cause of the bug-4 miss (proven from the
        # laptop run): the home page's "Checkout" anchor (#go-checkout,
        # href=/checkout) classified CHECKOUT, the first click
        # navigated to /checkout, the second click timed out after
        # 5s on the new page, and the dead-control probe then broke
        # immediately because page.url != snapshot.url — Apply Coupon
        # was never probed. Anchors/href controls leave the page;
        # double-submission is a button/form behaviour.
        ctx.actions.update(("checked_double", "checked_submit", "checked_checkout"))
        submit_controls = []
        for el in snapshot.elements:
            if not el.visible or el.disabled:
                continue
            classification = classify_element(el)
            if classification.action_class not in (
                    ActionClass.SUBMIT, ActionClass.CHECKOUT):
                continue
            if el.href or el.tag == "a":
                _debug(
                    debug, event="double_click_skipped_navigation",
                    selector=el.selector,
                    label=(el.name or el.text)[:80],
                    classification=classification.action_class.value,
                    href=sanitize_url(el.href) if el.href else None,
                    reason="navigation control leaves the page; "
                           "not a double-submit candidate",
                )
                continue
            if el.tag in ("button", "input"):
                submit_controls.append(el)
        _debug(
            debug, event="double_click_candidates",
            page_url=sanitize_url(snapshot.url),
            candidates=[el.selector for el in submit_controls[:5]],
        )

        exercised = 0
        for el in submit_controls[:2]:
            classification = classify_element(el)
            decision = decide_click(classification, ctx.policy, double=True)
            _debug(
                debug, event="double_click_decision",
                selector=el.selector, label=(el.name or el.text)[:80],
                classification=classification.action_class.value,
                action=decision.action.value, allowed=decision.allowed,
                reason=decision.reason or None,
            )
            if not decision.allowed:
                errors.append(
                    f"restricted: did not double-click "
                    f"{(el.name or el.selector)!r} — {decision.reason}. "
                    "Duplicate-submission cannot be proven without "
                    "submitting; run Full Chaos on a verified domain "
                    "or the demo to exercise it."
                )
                continue
            posts_before = len(handle.post_requests())
            orders_before = _order_signal_count(await _body_text(handle))
            url_before = handle.page.url
            try:
                await _click(handle, el, double=True)
                ctx.actions.update(("double", "submit"))
                if classification.action_class is ActionClass.CHECKOUT:
                    ctx.actions.add("checkout")
            except Exception as exc:
                ctx.actions.update(("double_failed", "submit_failed"))
                if classification.action_class is ActionClass.CHECKOUT:
                    ctx.actions.add("checkout_failed")
                errors.append(f"double-click on {el.selector} failed: {exc}"[:300])
                _debug(debug, event="double_click_failed",
                       selector=el.selector, error=str(exc)[:200],
                       page_url_after=sanitize_url(handle.page.url))
                continue
            exercised += 1
            await handle.page.wait_for_timeout(1_800)
            posts_after = handle.post_requests()
            orders_after = _order_signal_count(await _body_text(handle))
            duplicate_posts = len(posts_after) - posts_before
            _debug(
                debug, event="double_click_exercised",
                selector=el.selector, duplicate_posts=duplicate_posts,
                order_signals_before=orders_before,
                order_signals_after=orders_after,
                page_url_after=sanitize_url(handle.page.url),
            )
            if duplicate_posts >= 2 or orders_after - orders_before >= 2:
                shot = await handle.screenshot(f"double-clicker-{el.selector}")
                findings.append(_finding(
                    persona,
                    f"Double-click on {(el.name or 'submit control')!r} "
                    "created duplicate submissions",
                    severity=Severity.CRITICAL,
                    viewport=viewport,
                    page_url=url_before,
                    selector=el.selector,
                    repro_steps=[
                        f"Open {sanitize_url(url_before)}",
                        f"Double-click {(el.name or el.selector)!r} rapidly",
                        "Observe duplicate POST requests / orders created",
                    ],
                    evidence={
                        "duplicate_post_count": duplicate_posts,
                        "post_paths": [r.url for r in posts_after[posts_before:]][:5],
                        "order_signals_before": orders_before,
                        "order_signals_after": orders_after,
                    },
                    screenshot_path=shot,
                ))
            if handle.page.url != url_before:
                break  # navigated away; further controls are stale

        if submit_controls and exercised == 0 and not errors:
            errors.append("restricted: no submit control could be exercised")

        # A submit that navigated must not strand the probe on the
        # wrong page (the other half of the bug-4 miss): return to
        # the snapshot page before probing its controls.
        if handle.page.url != snapshot.url:
            _debug(
                debug, event="returning_to_snapshot_page",
                from_url=sanitize_url(handle.page.url),
                to_url=sanitize_url(snapshot.url),
            )
            try:
                await handle.goto(snapshot.url)
                await handle.page.wait_for_timeout(400)
                # Same context, so the gate choice normally persists;
                # replay it anyway in case the site re-gates on reload.
                await pass_entry_gate(
                    handle, policy=ctx.policy,
                    snapshot=await extract_snapshot(handle.page),
                    target_url=snapshot.url)
            except Exception as exc:
                errors.append(
                    f"could not return to {sanitize_url(snapshot.url)} "
                    f"for dead-control probe: {exc}"[:300])

        # Dead-control probe: click candidates the policy allows and
        # require *zero* observable effect before calling one dead.
        # Every candidate considered is traced (classification,
        # policy decision, probed?, effect) so a miss is debuggable
        # from results.json alone.
        candidates = dead_control_candidates(snapshot.elements)
        candidates.sort(
            key=lambda e: 0 if re.search(r"coupon|promo|apply|كوبون|خصم",
                                         (e.name or e.text), re.IGNORECASE) else 1
        )
        _debug(
            debug, event="dead_probe_candidates",
            page_url=sanitize_url(snapshot.url),
            current_url=sanitize_url(handle.page.url),
            candidates=[el.selector for el in candidates[:10]],
            candidate_count=len(candidates),
        )
        probed = 0
        for el in candidates:
            if probed >= 5:
                _debug(debug, event="dead_probe_budget_reached",
                       probed=probed)
                break
            if handle.page.url != snapshot.url:
                _debug(
                    debug, event="dead_probe_aborted_wrong_page",
                    current_url=sanitize_url(handle.page.url),
                    expected_url=sanitize_url(snapshot.url),
                    probed=probed,
                )
                break
            classification = classify_element(el)
            decision = decide_click(classification, ctx.policy)
            entry: dict[str, Any] = {
                "event": "dead_probe_candidate",
                "selector": el.selector,
                "label": (el.name or el.text)[:80],
                "tag": el.tag, "type": el.type,
                "classification": classification.action_class.value,
                "classification_reasons": list(classification.reasons)[:3],
                "action": decision.action.value,
                "policy_allowed": decision.allowed,
                "policy_reason": decision.reason or None,
                "probed": False,
            }
            if not decision.allowed:
                _debug(debug, **entry)
                continue
            # Bring the control into view BEFORE capturing state, so
            # the click's own scroll-into-view cannot masquerade as
            # an effect (the bug that hid the dead Apply Coupon).
            try:
                await handle.page.locator(el.selector).first \
                    .scroll_into_view_if_needed(timeout=3_000)
                await handle.page.wait_for_timeout(250)
            except Exception:
                pass
            before = await _probe_state(handle)
            try:
                await _click(handle, el)
            except Exception as exc:
                entry["click_error"] = str(exc)[:200]
                _debug(debug, **entry)
                continue
            ctx.actions.add("click")
            probed += 1
            entry["probed"] = True
            await handle.page.wait_for_timeout(900)
            after = await _probe_state(handle)
            changes = probe_effect_changes(before, after)
            entry["effect_changes"] = changes
            entry["requests_before"] = before.get("requests")
            entry["requests_after"] = after.get("requests")
            entry["dialogs_before"] = before.get("dialogs")
            entry["dialogs_after"] = after.get("dialogs")
            entry["url_after"] = after.get("url")
            entry["dead"] = not changes
            _debug(debug, **entry)
            if not changes:
                shot = await handle.screenshot(f"dead-control-{el.selector}")
                findings.append(_finding(
                    persona,
                    f"Dead control: {(el.name or el.selector)!r} does nothing when clicked",
                    severity=Severity.MEDIUM,
                    category=FindingCategory.UX,
                    viewport=viewport,
                    page_url=snapshot.url,
                    selector=el.selector,
                    repro_steps=[
                        f"Open {sanitize_url(snapshot.url)}",
                        f"Click {(el.name or el.selector)!r}",
                        "Observe: no navigation, DOM change, dialog, or network request",
                    ],
                    evidence={"label": (el.name or el.text)[:80],
                              "probe": "click produced zero observable effect",
                              "kind": "dead_control",
                              "bbox": el.box.to_dict()},
                    screenshot_path=shot,
                ))

        # Enter-key implicit submission: a form with one text field
        # and NO submit control still submits on Enter (browser
        # implicit submission), reloading the page and wiping
        # in-progress state when no handler prevents it. Only where
        # form submission is policy-allowed (demo / verified /
        # Full Chaos) — never a surprise submit on a live site.
        try:
            ctx.policy.assert_action_allowed(ScanAction.SUBMIT_FORM)
            enter_allowed = True
        except PolicyViolation:
            enter_allowed = False
        if enter_allowed and handle.page.url == snapshot.url:
            try:
                candidate = await handle.page.evaluate(
                    """() => {
                      for (const form of document.querySelectorAll('form')) {
                        const textFields = form.querySelectorAll(
                          'input[type="text"], input:not([type]), ' +
                          'input[type="search"], input[type="email"]');
                        const submits = form.querySelectorAll(
                          'button[type="submit"], button:not([type]), ' +
                          'input[type="submit"]');
                        if (textFields.length === 1 && submits.length === 0) {
                          const f = textFields[0];
                          return f.id ? '#' + CSS.escape(f.id) : null;
                        }
                      }
                      return null;
                    }""")
            except Exception:
                candidate = None
            if candidate:
                url_before_enter = handle.page.url
                try:
                    await handle.page.locator(candidate).first.click(
                        timeout=3_000)
                    await handle.page.keyboard.press("Enter")
                    ctx.actions.add("submit")
                    await handle.page.wait_for_timeout(1_100)
                except Exception as exc:
                    _debug(debug, event="enter_probe_failed",
                           selector=candidate, error=str(exc)[:160])
                    candidate = None
                if candidate and handle.page.url != url_before_enter:
                    shot = await handle.screenshot("enter-key-reload")
                    findings.append(_finding(
                        persona,
                        "Enter key in a form field reloads the page "
                        "(implicit submission with no handler)",
                        severity=Severity.MEDIUM,
                        viewport=viewport,
                        page_url=url_before_enter,
                        selector=candidate,
                        repro_steps=[
                            f"Open {sanitize_url(url_before_enter)}",
                            "Click into the form field and press Enter",
                            "Observe the page reloads / navigates, "
                            "losing in-progress state",
                        ],
                        evidence={
                            "kind": "enter_key_implicit_submit",
                            "url_before": sanitize_url(url_before_enter),
                            "url_after": sanitize_url(handle.page.url),
                        },
                        screenshot_path=shot,
                    ))
    finally:
        await handle.close()
    return PersonaResult(persona=persona, findings=findings,
                         errors=errors[:50], debug=debug[:100])



# ---------------------------------------------------------------------------
# 2. RTL Breaker
# ---------------------------------------------------------------------------

async def run_rtl_breaker(ctx: PersonaContext) -> PersonaResult:
    persona = PersonaName.RTL_BREAKER
    findings: list[Finding] = []
    errors: list[str] = []
    seen: set[tuple[str, str, str]] = set()

    for viewport in ctx.config.viewports:
        handle = await _open(ctx, viewport)
        try:
            snapshots = [await extract_snapshot(handle.page)]
            # If the page offers an Arabic/RTL toggle we may click
            # (classified safe + policy-allowed), exercise it: RTL bugs
            # hide behind the toggle on bilingual stores.
            toggle = next(
                (el for el in snapshots[0].elements
                 if el.visible and not el.disabled
                 and re.search(r"العربية|arabic|rtl", el.name or el.text,
                               re.IGNORECASE)
                 and decide_click(classify_element(el), ctx.policy).allowed),
                None,
            )
            if toggle is not None and not snapshots[0].is_rtl:
                try:
                    await _click(handle, toggle)
                    await handle.page.wait_for_timeout(600)
                    snapshots.append(await extract_snapshot(handle.page))
                except Exception as exc:
                    errors.append(f"RTL toggle click failed: {exc}"[:300])

            for snapshot in snapshots:
                ctx.actions.add("rtl")
                for issue in analyze_snapshot(snapshot):
                    if issue.kind not in ("overflow", "rtl_dir",
                                          "bidi_number"):
                        continue
                    key = (issue.kind, issue.selector or "", viewport.label)
                    if key in seen:
                        continue
                    seen.add(key)
                    shot = await handle.screenshot(
                        f"rtl-{issue.kind}-{viewport.name}")
                    findings.append(_finding(
                        persona,
                        issue.title,
                        severity=(Severity.HIGH if issue.kind == "overflow"
                                  and viewport.width <= 480 else Severity.MEDIUM),
                        category=FindingCategory.RTL,
                        viewport=viewport,
                        page_url=snapshot.url,
                        selector=issue.selector,
                        repro_steps=[
                            f"Open {sanitize_url(snapshot.url)} "
                            f"at {viewport.width}px viewport",
                            ("Switch the page to Arabic/RTL"
                             if snapshot.is_rtl else "Observe the layout"),
                            ("Observe the phone/date groups render in "
                             "reversed order"
                             if issue.kind == "bidi_number" else
                             "Observe horizontal overflow / broken RTL direction"),
                        ],
                        evidence=issue.evidence,
                        screenshot_path=shot,
                    ))
        finally:
            await handle.close()
    return PersonaResult(persona=persona, findings=findings, errors=errors[:50])


# ---------------------------------------------------------------------------
# 3. Flaky Network
# ---------------------------------------------------------------------------

_LOADING_RE = re.compile(
    r"searching|loading|please wait|جارٍ|جاري التحميل|جار التحميل|انتظر",
    re.IGNORECASE,
)
# A user-facing failure message means the UI handled the network
# failure — that is healthy behaviour, not a finding.
_ERROR_MESSAGE_RE = re.compile(
    r"something went wrong|failed to|could not|couldn't|unable to|"
    r"try again|(search|request|loading|load) failed|error occurred|"
    r"network error|connection (error|failed|lost)|offline|"
    r"حدث خطأ|فشل|تعذر|حاول مرة أخرى|انقطع الاتصال",
    re.IGNORECASE,
)
_RESULTS_RE = re.compile(
    r"found\s+\d+|no results|results? for|\d+\s+نتيجة|لا توجد نتائج",
    re.IGNORECASE,
)
_SEARCH_LABEL_RE = re.compile(r"search|بحث|ابحث", re.IGNORECASE)


def select_search_control(
    elements: Any, policy: ModePolicy
) -> InteractiveElement | None:
    """The button that *triggers* search — never the search input.

    Root cause of the missed Broken Store bug 8: the input's
    placeholder ("Search products...") becomes its accessible name,
    it precedes the Search button in DOM order, and clicking an
    input triggers nothing. Only button-like controls qualify;
    exact "Search"/"بحث" labels win over contains-matches.
    """
    candidates = []
    for el in elements:
        if not el.visible or el.disabled:
            continue
        buttonish = (
            el.tag == "button" or el.role == "button"
            or (el.tag == "input"
                and el.type in ("submit", "button", "image"))
            or el.tag == "a"
        )
        if not buttonish:
            continue
        label = (el.name or el.text or "").strip()
        if not _SEARCH_LABEL_RE.search(label):
            continue
        if not decide_click(classify_element(el), policy).allowed:
            continue
        exact = label.lower() in ("search", "بحث", "ابحث")
        candidates.append((0 if exact else 1, el))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    return candidates[0][1]


def select_search_field(fields: Any) -> Any | None:
    """The field a user types the query into (search-hinted first)."""
    visible = [f for f in fields if f.visible
               and f.type in ("text", "search", "email", "")]
    for fld in visible:
        hint = f"{fld.label} {fld.placeholder} {fld.name} {fld.selector}"
        if fld.type == "search" or _SEARCH_LABEL_RE.search(hint):
            return fld
    return visible[0] if visible else None


def classify_flaky_outcome(
    offline_text: str, recovered_text: str, *, has_new_errors: bool
) -> str | None:
    """'stuck' | 'unhandled' | None (healthy). Pure; unit-tested.

    Healthy = results rendered, or a user-facing error message
    appeared. Stuck = loading indicator present offline AND still
    present after recovery with neither results nor error message.
    """
    if _RESULTS_RE.search(recovered_text):
        return None
    if _ERROR_MESSAGE_RE.search(recovered_text):
        return None
    if _LOADING_RE.search(offline_text) and _LOADING_RE.search(recovered_text):
        return "stuck"
    if has_new_errors:
        return "unhandled"
    return None


def _loading_snippet(text: str) -> str | None:
    """Short context around a loading indicator, for the debug trace."""
    match = _LOADING_RE.search(text or "")
    if not match:
        return None
    start = max(0, match.start() - 40)
    return text[start:match.end() + 40].replace("\n", " ").strip()[:160]


# Browser-generated network log lines are not page errors: when we
# inject a fault (abort / HTTP 500) or rapid-navigate, Chrome logs
# "Failed to load resource: net::ERR_... / 500" even when the page
# handles the failure gracefully with a user message. Counting
# those as unhandled errors convicts healthy sites for our own
# fault injection. Real uncaught exceptions / console.error calls
# from page code still count (demo bug 18 also leaves the loading
# text stuck, so it convicts on that alone).
_BROWSER_NOISE_RE = re.compile(
    r"Failed to load resource|net::ERR_|ResizeObserver loop",
    re.IGNORECASE)


def _meaningful_error_texts(records: Any) -> list[str]:
    texts = []
    for err in records or []:
        text = str(getattr(err, "text", err))[:200]
        if _BROWSER_NOISE_RE.search(text):
            continue
        texts.append(text)
    return texts


def _error_texts(handle: Any, since: int = 0) -> list[str]:
    errors = getattr(handle, "errors", []) or []
    return _meaningful_error_texts(errors[since:])


async def run_flaky_network(ctx: PersonaContext) -> PersonaResult:
    persona = PersonaName.FLAKY_NETWORK
    findings: list[Finding] = []
    errors: list[str] = []
    debug: list[dict[str, Any]] = []
    viewport = ctx.config.viewports[0]
    try:
        ctx.policy.assert_action_allowed(ScanAction.NETWORK_THROTTLING)
    except PolicyViolation as exc:
        return PersonaResult(persona=persona, errors=[f"restricted: {exc}"])

    handle = await _open(ctx, viewport)
    try:
        snapshot = await extract_snapshot(handle.page)
        search_control = select_search_control(snapshot.elements, ctx.policy)
        text_field = select_search_field(snapshot.fields)
        _debug(
            debug, event="flaky_selection",
            page_url=sanitize_url(snapshot.url),
            search_control=(search_control.selector
                            if search_control else None),
            search_label=((search_control.name or search_control.text)[:80]
                          if search_control else None),
            search_classification=(
                classify_element(search_control).action_class.value
                if search_control else None),
            text_field=text_field.selector if text_field else None,
        )
        filled = False
        if text_field is not None:
            try:
                ctx.policy.assert_action_allowed(ScanAction.TYPE_INPUT)
                await handle.page.locator(text_field.selector).first.fill(
                    "testify network probe", timeout=5_000)
                filled = True
            except Exception as exc:
                _debug(debug, event="flaky_fill_failed",
                       selector=text_field.selector,
                       error=str(exc)[:200])
        _debug(debug, event="flaky_filled", filled=filled)

        errors_before = len(getattr(handle, "errors", []) or [])
        requests_before = len(getattr(handle, "requests", []) or [])

        # Network failure mechanism, in order of determinism:
        # 1. Route-layer fault injection aborts XHR/fetch outright.
        #    This is the mechanism that actually breaks the search
        #    fetch: the previous flow relied on context.set_offline
        #    while a CDP throttling session (offline=False) was live
        #    on the page, and the "offline" fetch quietly succeeded
        #    — results rendered, outcome judged healthy, bug missed
        #    with no error recorded anywhere.
        # 2. Context offline emulation as well, for realism (it also
        #    covers document reloads when there is no search control).
        # CDP throttling is deliberately NOT applied in this phase:
        # two sources of network conditions is how we got here.
        arm = getattr(handle, "arm_request_fault", None)
        fault_armed = bool(callable(arm))
        if fault_armed:
            arm(("xhr", "fetch"))
        offline_error = None
        try:
            await handle.set_offline(True)
            ctx.actions.add("offline")
        except Exception as exc:  # fault injection still applies
            offline_error = str(exc)[:200]
        _debug(
            debug, event="flaky_network_failure_armed",
            fault_injection_armed=fault_armed,
            offline_emulation_error=offline_error,
            cdp_throttling_used=False,
        )

        click_error = None
        try:
            if search_control is not None:
                try:
                    await _click(handle, search_control)
                except Exception as exc:
                    click_error = str(exc)[:300]
            else:
                try:
                    await handle.page.reload(
                        wait_until="domcontentloaded", timeout=8_000)
                except Exception as exc:
                    click_error = f"offline reload: {exc}"[:300]
            await handle.page.wait_for_timeout(2_500)
            offline_text = await _body_text(handle)
        finally:
            clear = getattr(handle, "clear_request_fault", None)
            if callable(clear):
                clear()
            try:
                await handle.set_offline(False)
            except Exception:
                pass
            clear_throttling = getattr(handle, "clear_throttling", None)
            if callable(clear_throttling):
                await clear_throttling()

        fault_aborted = list(getattr(handle, "fault_aborted_urls", []) or [])
        failed = [
            r.url for r in (getattr(handle, "failed_requests", []) or [])
        ][:10]
        _debug(
            debug, event="flaky_offline_observed",
            click_error=click_error,
            loading_present=bool(_LOADING_RE.search(offline_text)),
            loading_snippet=_loading_snippet(offline_text),
            results_present=bool(_RESULTS_RE.search(offline_text)),
            error_message_present=bool(
                _ERROR_MESSAGE_RE.search(offline_text)),
            fault_aborted_urls=fault_aborted[:10],
            failed_request_urls=failed,
            requests_before=requests_before,
            requests_after=len(getattr(handle, "requests", []) or []),
            new_console_errors=_error_texts(handle, errors_before)[:5],
        )

        # Phase B: network restored — a healthy UI recovers or errors
        # visibly; a broken one stays frozen on "Searching..." forever.
        # Poll (bounded) so a slow-but-healthy recovery is not a
        # false positive.
        recovered_text = ""
        polls = 0
        for _ in range(4):
            await handle.page.wait_for_timeout(1_000)
            polls += 1
            recovered_text = await _body_text(handle)
            if not _LOADING_RE.search(recovered_text):
                break
        new_errors = _error_texts(handle, errors_before)
        outcome = classify_flaky_outcome(
            offline_text, recovered_text, has_new_errors=bool(new_errors))
        _debug(
            debug, event="flaky_recovered_observed",
            polls=polls,
            loading_present=bool(_LOADING_RE.search(recovered_text)),
            loading_snippet=_loading_snippet(recovered_text),
            results_present=bool(_RESULTS_RE.search(recovered_text)),
            error_message_present=bool(
                _ERROR_MESSAGE_RE.search(recovered_text)),
            new_console_errors=new_errors[:5],
            outcome=outcome,
        )

        if outcome == "stuck":
            shot = await handle.screenshot("flaky-network-stuck-loading")
            findings.append(_finding(
                persona,
                "UI stuck in loading state after network failure "
                "(no error message, no recovery)",
                severity=Severity.HIGH,
                category=FindingCategory.NETWORK,
                viewport=viewport,
                page_url=snapshot.url,
                selector=search_control.selector if search_control else None,
                repro_steps=[
                    f"Open {sanitize_url(snapshot.url)}",
                    "Go offline (or throttle to slow 3G)",
                    "Trigger search/refresh",
                    "Restore network and wait: loading indicator never clears",
                ],
                evidence={
                    "network_fault_injected": fault_armed,
                    "fault_aborted_urls": fault_aborted[:5],
                    "cdp_throttling_used": False,
                    "loading_text_still_visible": True,
                    "loading_snippet": _loading_snippet(recovered_text),
                    "settle_wait_ms": 2_500 + polls * 1_000,
                    "search_control": (
                        search_control.selector if search_control else None),
                    "console_errors": new_errors[:5],
                    "failed_requests": failed[:5],
                },
                screenshot_path=shot,
            ))
        elif outcome == "unhandled" and search_control is not None:
            findings.append(_finding(
                persona,
                "Unhandled error when network fails during search",
                severity=Severity.MEDIUM,
                category=FindingCategory.NETWORK,
                viewport=viewport,
                page_url=snapshot.url,
                selector=search_control.selector,
                repro_steps=[
                    f"Open {sanitize_url(snapshot.url)}",
                    "Go offline, trigger search",
                    "Observe unhandled console/page error with no user-facing message",
                ],
                evidence={
                    "network_fault_injected": fault_armed,
                    "fault_aborted_urls": fault_aborted[:5],
                    "cdp_throttling_used": False,
                    "console_errors": new_errors[:5],
                },
            ))
        # Phase C: HTTP 500 is a different failure from a dropped
        # connection — many UIs catch the abort and still crash on a
        # 500 body. Probe a data-loading control (reviews / load
        # more / refresh, else the search control) with fulfilled
        # 500s. Runs even when the abort probe proved sticking:
        # a different control may handle one and crash on the
        # other (the reviews loader does exactly that).
        if fault_armed:
            try:
                await handle.goto(snapshot.url)
                await handle.page.wait_for_timeout(500)
                snap500 = await extract_snapshot(handle.page)
                load_control = next(
                    (el for el in snap500.elements
                     if el.visible and not el.disabled
                     and el.tag in ("button", "a")
                     and re.search(
                         r"load|reviews|refresh|more|تحميل|المزيد|تحديث",
                         el.name or el.text, re.IGNORECASE)
                     and decide_click(
                         classify_element(el), ctx.policy).allowed),
                    None,
                ) or select_search_control(snap500.elements, ctx.policy)
                if load_control is not None:
                    errors_500_before = len(handle.errors)
                    arm(("xhr", "fetch"), mode="http500")
                    try:
                        await _click(handle, load_control)
                        await handle.page.wait_for_timeout(1_800)
                    finally:
                        clear = getattr(handle, "clear_request_fault", None)
                        if callable(clear):
                            clear()
                    await handle.page.wait_for_timeout(700)
                    text500 = await _body_text(handle)
                    errors500 = _error_texts(handle, errors_500_before)
                    loading500 = bool(_LOADING_RE.search(text500))
                    handled500 = bool(_ERROR_MESSAGE_RE.search(text500))
                    _debug(debug, event="flaky_http500_observed",
                           control=load_control.selector,
                           loading_present=loading500,
                           error_message_present=handled500,
                           console_errors=errors500[:5])
                    if (loading500 or errors500) and not handled500:
                        shot = await handle.screenshot(
                            "flaky-network-http500")
                        findings.append(_finding(
                            persona,
                            "Unhandled HTTP 500 from the API leaves the "
                            "UI stuck / erroring with no user message",
                            severity=Severity.HIGH,
                            category=FindingCategory.NETWORK,
                            viewport=viewport,
                            page_url=snapshot.url,
                            selector=load_control.selector,
                            repro_steps=[
                                f"Open {sanitize_url(snapshot.url)}",
                                "Click the data-loading control while "
                                "the API returns HTTP 500",
                                "Observe loading never clears / unhandled "
                                "error, with no message for the user",
                            ],
                            evidence={
                                "kind": "http500_unhandled",
                                "fault_mode": "http500",
                                "loading_text_still_visible": loading500,
                                "console_errors": errors500[:5],
                            },
                            screenshot_path=shot,
                        ))
            except Exception as exc:
                _debug(debug, event="flaky_http500_probe_failed",
                       error=str(exc)[:200])
    finally:
        await handle.close()
    return PersonaResult(persona=persona, findings=findings,
                         errors=errors[:50], debug=debug[:100])



# ---------------------------------------------------------------------------
# 4. Input Fuzzer
# ---------------------------------------------------------------------------

_NEGATIVE_TOTAL_RE = re.compile(
    r"(total|المجموع|الإجمالي)[^0-9\-]{0,20}-\s?\d|-\s?\$\s?\d|\$\s?-\s?\d",
    re.IGNORECASE,
)


def _payload_for(field_type: str, label: str) -> tuple[str, str] | None:
    """(payload, kind) or None for field types we never fuzz."""
    hint = f"{field_type} {label}".lower()
    if field_type in ("hidden", "file", "checkbox", "radio", "password",
                      "submit", "button", "image", "reset", "color", "range"):
        return None  # never type into password/file fields
    if field_type == "number" or re.search(r"qty|quantity|الكمية|عدد", hint):
        return "-5", "negative_number"
    if field_type == "email" or "email" in hint or "البريد" in hint:
        return "not-an-email", "malformed_email"
    if field_type == "tel":
        return "abc!!@@", "invalid_phone"
    if field_type == "url":
        return "not a url", "malformed_url"
    if field_type in ("text", "search", "textarea", ""):
        return "testify<>'\";--", "special_characters"
    return None


async def run_input_fuzzer(ctx: PersonaContext) -> PersonaResult:
    persona = PersonaName.INPUT_FUZZER
    findings: list[Finding] = []
    errors: list[str] = []
    viewport = ctx.config.viewports[0]
    handle = await _open(ctx, viewport)
    try:
        snapshot = await extract_snapshot(handle.page)
        try:
            ctx.policy.assert_action_allowed(ScanAction.TYPE_INPUT)
        except PolicyViolation as exc:
            return PersonaResult(persona=persona, errors=[f"restricted: {exc}"])

        ctx.actions.add("checked_input")
        fuzzed = 0
        for fld in snapshot.fields:
            if fuzzed >= MAX_FIELDS_PER_PERSONA:
                break
            if not fld.visible:
                continue
            payload_info = _payload_for(fld.type, f"{fld.label} {fld.name}")
            if payload_info is None:
                continue
            payload, kind = payload_info
            errors_before = len(handle.errors)
            try:
                locator = handle.page.locator(fld.selector).first
                await locator.fill(payload, timeout=5_000)
                await locator.dispatch_event("input")
                await locator.dispatch_event("change")
            except Exception as exc:
                ctx.actions.add("input_failed")
                errors.append(f"could not fill {fld.selector}: {exc}"[:300])
                continue
            ctx.actions.add("input")
            fuzzed += 1
            await handle.page.wait_for_timeout(500)
            body = await _body_text(handle)
            validity = await handle.page.evaluate(
                """(sel) => { const el = document.querySelector(sel);
                              return el ? {valid: el.checkValidity(),
                                           value: el.value} : null; }""",
                fld.selector,
            )
            new_errors = _error_texts(handle, errors_before)

            if kind == "negative_number" and _NEGATIVE_TOTAL_RE.search(body):
                shot = await handle.screenshot(f"fuzzer-negative-{fld.selector}")
                findings.append(_finding(
                    persona,
                    "Negative quantity accepted and produces a negative total",
                    severity=Severity.HIGH,
                    viewport=viewport,
                    page_url=snapshot.url,
                    selector=fld.selector,
                    repro_steps=[
                        f"Open {sanitize_url(snapshot.url)}",
                        f"Set {(fld.label or 'quantity field')!r} to -5",
                        "Observe the total goes negative instead of being rejected",
                    ],
                    evidence={"payload": payload, "field_type": fld.type,
                              "min_attribute": fld.min or None},
                    screenshot_path=shot,
                ))
            elif kind == "negative_number" and validity and validity.get("valid") \
                    and not fld.min:
                findings.append(_finding(
                    persona,
                    "Numeric field accepts negative values (no min constraint)",
                    severity=Severity.MEDIUM,
                    viewport=viewport,
                    page_url=snapshot.url,
                    selector=fld.selector,
                    repro_steps=[
                        f"Open {sanitize_url(snapshot.url)}",
                        f"Set {(fld.label or 'numeric field')!r} to -5",
                        "Observe the value passes validation",
                    ],
                    evidence={"payload": payload, "field_type": fld.type},
                ))
            elif kind in ("malformed_email", "malformed_url") and validity \
                    and validity.get("valid") and fld.type in ("email", "url"):
                findings.append(_finding(
                    persona,
                    f"Invalid {fld.type} value passes field validation",
                    severity=Severity.MEDIUM,
                    viewport=viewport,
                    page_url=snapshot.url,
                    selector=fld.selector,
                    repro_steps=[
                        f"Open {sanitize_url(snapshot.url)}",
                        f"Enter {payload!r} in {(fld.label or fld.type)!r}",
                        "Observe no validation error",
                    ],
                    evidence={"payload": payload, "field_type": fld.type},
                ))

            if kind == "negative_number":
                # Zero is its own boundary: qty 0 must not produce a
                # $0 (free) order total.
                try:
                    await locator.fill("0", timeout=5_000)
                    await locator.dispatch_event("input")
                    await locator.dispatch_event("change")
                    await handle.page.wait_for_timeout(500)
                    zero_body = await _body_text(handle)
                except Exception:
                    zero_body = ""
                if re.search(
                        r"(total|المجموع|الإجمالي)[^0-9]{0,20}\$?\s*0"
                        r"(\.0+)?\b|\$\s*0(\.0+)?\b",
                        zero_body, re.IGNORECASE):
                    findings.append(_finding(
                        persona,
                        "Zero quantity accepted and produces a $0 total",
                        severity=Severity.HIGH,
                        viewport=viewport,
                        page_url=snapshot.url,
                        selector=fld.selector,
                        repro_steps=[
                            f"Open {sanitize_url(snapshot.url)}",
                            f"Set {(fld.label or 'quantity field')!r} to 0",
                            "Observe the total becomes $0 instead of "
                            "being rejected",
                        ],
                        evidence={"kind": "zero_quantity",
                                  "payload": "0",
                                  "field_type": fld.type},
                    ))

            if new_errors:
                findings.append(_finding(
                    persona,
                    f"Page error after fuzzing {(fld.label or fld.type)!r} "
                    f"with {kind.replace('_', ' ')} input",
                    severity=Severity.MEDIUM,
                    viewport=viewport,
                    page_url=snapshot.url,
                    selector=fld.selector,
                    repro_steps=[
                        f"Open {sanitize_url(snapshot.url)}",
                        f"Enter {payload!r} in {(fld.label or fld.type)!r}",
                        "Observe unhandled page/console error",
                    ],
                    evidence={"payload_kind": kind,
                              "console_errors": new_errors[:5]},
                ))

        # Submit path: only where policy allows, never checkout/payment.
        submit_controls = [
            el for el in snapshot.elements
            if el.visible and not el.disabled
            and classify_element(el).action_class is ActionClass.SUBMIT
        ]
        submitted = False
        ctx.actions.add("checked_submit")
        for el in submit_controls[:1]:
            decision = decide_click(
                classify_element(el), ctx.policy, fuzz_submit=True)
            if not decision.allowed:
                errors.append(
                    f"restricted: fuzzed values were filled but not "
                    f"submitted — {decision.reason}")
                continue
            status_before = len(handle.failed_requests)
            errors_before = len(handle.errors)
            try:
                await _click(handle, el)
                submitted = True
                ctx.actions.add("submit")
            except Exception as exc:
                ctx.actions.add("submit_failed")
                errors.append(f"fuzz submit failed: {exc}"[:300])
                continue
            await handle.page.wait_for_timeout(1_500)
            server_errors = [
                r for r in handle.failed_requests[status_before:]
                if (r.status or 0) >= 500
            ]
            submit_errors = _error_texts(handle, errors_before)
            if server_errors or submit_errors:
                findings.append(_finding(
                    persona,
                    "Server/page error when submitting fuzzed input",
                    severity=Severity.HIGH,
                    viewport=viewport,
                    page_url=snapshot.url,
                    selector=el.selector,
                    repro_steps=[
                        f"Open {sanitize_url(snapshot.url)}",
                        "Fill fields with boundary/invalid values",
                        f"Submit via {(el.name or el.selector)!r}",
                        "Observe 5xx response or unhandled page error",
                    ],
                    evidence={
                        "server_error_urls": [r.url for r in server_errors][:5],
                        "console_errors": submit_errors[:5],
                    },
                ))

        # Reflected-markup probe (inert marker element, no script):
        # if the query comes back through innerHTML, our marker
        # becomes a real DOM element — the same hole an XSS payload
        # would use. Only where fuzz submission is policy-allowed
        # (demo / verified domain / Full Chaos), never Safe Live on
        # a stranger's site.
        try:
            ctx.policy.assert_action_allowed(ScanAction.INPUT_FUZZ_SUBMIT)
            reflected_allowed = True
        except PolicyViolation:
            reflected_allowed = False
        if reflected_allowed:
            search_field = select_search_field(snapshot.fields)
            search_btn = select_search_control(snapshot.elements, ctx.policy)
            if search_field is not None and search_btn is not None:
                marker = "<testify-xss-marker>probe</testify-xss-marker>"
                try:
                    await handle.goto(snapshot.url)
                    await handle.page.wait_for_timeout(400)
                    await handle.page.locator(
                        search_field.selector).first.fill(
                        marker, timeout=5_000)
                    await _click(handle, search_btn)
                    await handle.page.wait_for_timeout(1_400)
                    reflected = await handle.page.evaluate(
                        "() => !!document.querySelector("
                        "'testify-xss-marker')")
                except Exception as exc:
                    reflected = False
                    errors.append(
                        f"reflected-markup probe failed: {exc}"[:300])
                if reflected:
                    shot = await handle.screenshot(
                        "fuzzer-reflected-markup")
                    findings.append(_finding(
                        persona,
                        "Search query is reflected as raw HTML "
                        "(markup injection / XSS hole)",
                        severity=Severity.CRITICAL,
                        category=FindingCategory.SECURITY,
                        viewport=viewport,
                        page_url=snapshot.url,
                        selector=search_field.selector,
                        repro_steps=[
                            f"Open {sanitize_url(snapshot.url)}",
                            "Search for <testify-xss-marker>probe"
                            "</testify-xss-marker>",
                            "Observe the marker becomes a real DOM "
                            "element instead of escaped text",
                        ],
                        evidence={"kind": "reflected_markup",
                                  "payload": marker},
                        screenshot_path=shot,
                    ))

        if fuzzed == 0:
            errors.append("note: no fuzzable fields found on the target page")
        _ = submitted
    finally:
        await handle.close()
    return PersonaResult(persona=persona, findings=findings, errors=errors[:50])


# ---------------------------------------------------------------------------
# 5. Impatient Nav
# ---------------------------------------------------------------------------

_CORRUPTION_RE = re.compile(
    r"\bNaN\b|\bundefined\b|corrupted|state corrupted|"
    r"حالة تالفة|بيانات تالفة",
    re.IGNORECASE,
)


async def run_impatient_nav(ctx: PersonaContext) -> PersonaResult:
    persona = PersonaName.IMPATIENT_NAV
    findings: list[Finding] = []
    errors: list[str] = []
    viewport = ctx.config.viewports[0]
    try:
        ctx.policy.assert_action_allowed(ScanAction.RAPID_NAVIGATION)
    except PolicyViolation as exc:
        return PersonaResult(persona=persona, errors=[f"restricted: {exc}"])

    handle = await _open(ctx, viewport)
    try:
        snapshot = await extract_snapshot(handle.page)
        root = urlsplit(ctx.target.url)
        nav_links = []
        for el in snapshot.elements:
            if not el.visible or el.disabled or not el.href:
                continue
            if classify_element(el).action_class is not ActionClass.NAVIGATION:
                continue
            parts = urlsplit(el.href)
            if parts.netloc and parts.netloc != root.netloc:
                continue  # stay on the target origin
            if not decide_click(classify_element(el), ctx.policy).allowed:
                continue
            nav_links.append(el)
        # Prefer stateful pages (checkout/cart/account) where back-nav
        # corruption actually bites.
        nav_links.sort(key=lambda e: 0 if re.search(
            r"checkout|cart|account|order|الدفع|السلة|حسابي",
            e.href, re.IGNORECASE) else 1)

        steps_taken: list[str] = [f"Open {sanitize_url(ctx.target.url)}"]
        if nav_links:
            link = nav_links[0]
            try:
                await _click(handle, link)
                await handle.page.wait_for_load_state(
                    "domcontentloaded", timeout=8_000)
                steps_taken.append(
                    f"Navigate via {(link.name or link.href)!r}")
            except Exception as exc:
                errors.append(f"nav click failed: {exc}"[:300])

        errors_before = len(handle.errors)
        reported: set[str] = set()

        async def check_state(action_label: str) -> None:
            # Transition states (about:blank between history entries,
            # chrome-error pages) are browser plumbing, not the site
            # showing a blank screen. Only judge real http(s) pages,
            # and give a near-empty page a settle window to render
            # before calling it blank.
            if not handle.page.url.startswith(("http://", "https://")):
                return
            text = await _body_text(handle)
            if len(text.strip()) < 20:
                await handle.page.wait_for_timeout(1_200)
                if not handle.page.url.startswith(("http://", "https://")):
                    return
                text = await _body_text(handle)
            marker = _CORRUPTION_RE.search(text)
            if marker and "corruption" not in reported:
                reported.add("corruption")
                shot = await handle.screenshot("impatient-nav-corruption")
                findings.append(_finding(
                    persona,
                    "Corrupted state shown after rapid navigation "
                    f"({marker.group(0)!r} visible to the user)",
                    severity=Severity.HIGH,
                    viewport=viewport,
                    page_url=handle.page.url,
                    repro_steps=steps_taken + [
                        action_label,
                        "Observe corrupted/undefined state rendered on the page",
                    ],
                    evidence={"marker": marker.group(0),
                              "url": sanitize_url(handle.page.url)},
                    screenshot_path=shot,
                ))
            elif len(text.strip()) < 20 and "blank" not in reported:
                reported.add("blank")
                shot = await handle.screenshot("impatient-nav-blank")
                findings.append(_finding(
                    persona,
                    "Blank screen after rapid navigation",
                    severity=Severity.HIGH,
                    viewport=viewport,
                    page_url=handle.page.url,
                    repro_steps=steps_taken + [
                        action_label, "Observe a blank/empty page"],
                    evidence={"body_text_length": len(text.strip()),
                              "url": sanitize_url(handle.page.url)},
                    screenshot_path=shot,
                ))

        await check_state("Land on the navigated page")
        for action_label, coro_factory in (
            ("Press browser Back rapidly", lambda: handle.page.go_back(
                wait_until="domcontentloaded", timeout=8_000)),
            ("Press browser Forward rapidly", lambda: handle.page.go_forward(
                wait_until="domcontentloaded", timeout=8_000)),
            ("Reload mid-flow", lambda: handle.page.reload(
                wait_until="domcontentloaded", timeout=8_000)),
            ("Press browser Back again", lambda: handle.page.go_back(
                wait_until="domcontentloaded", timeout=8_000)),
            ("Press browser Forward again", lambda: handle.page.go_forward(
                wait_until="domcontentloaded", timeout=8_000)),
        ):
            try:
                await coro_factory()
                ctx.actions.add("nav")
            except Exception:
                # No history entry / aborted navigation: impatient users
                # do this constantly; it is not itself a finding.
                continue
            steps_taken.append(action_label)
            await handle.page.wait_for_timeout(500)
            await check_state(action_label)

        # Keyboard-only journey: Tab through the page like a
        # keyboard user. A focus trap (same control keeps focus
        # across repeated Tabs, with no modal open) locks keyboard
        # users out of the rest of the page.
        try:
            await handle.goto(ctx.target.url)
            await handle.page.wait_for_timeout(500)
            await handle.page.evaluate(
                "() => { if (document.activeElement) "
                "document.activeElement.blur(); }")
            focus_trail: list[str] = []
            for _ in range(24):
                await handle.page.keyboard.press("Tab")
                await handle.page.wait_for_timeout(120)
                current = await handle.page.evaluate(
                    """() => {
                      const el = document.activeElement;
                      if (!el || el === document.body) return '';
                      return el.id ? '#' + el.id
                        : el.tagName.toLowerCase() + ':' +
                          (el.innerText || el.value || '')
                            .trim().slice(0, 30);
                    }""")
                if current:
                    focus_trail.append(str(current))
            trap_selector = None
            run = 1
            for i in range(1, len(focus_trail)):
                run = run + 1 if focus_trail[i] == focus_trail[i - 1] else 1
                if run >= 4:
                    trap_selector = focus_trail[i]
                    break
            if trap_selector:
                shot = await handle.screenshot("impatient-nav-focus-trap")
                findings.append(_finding(
                    persona,
                    "Keyboard focus trap: Tab cannot move past "
                    f"{trap_selector!r}",
                    severity=Severity.HIGH,
                    category=FindingCategory.ACCESSIBILITY,
                    viewport=viewport,
                    page_url=ctx.target.url,
                    selector=trap_selector if trap_selector.startswith("#")
                    else None,
                    repro_steps=[
                        f"Open {sanitize_url(ctx.target.url)}",
                        "Press Tab repeatedly to move through controls",
                        f"Observe focus stays trapped on "
                        f"{trap_selector!r}",
                    ],
                    evidence={"kind": "keyboard_focus_trap",
                              "focus_trail": focus_trail[:24]},
                    screenshot_path=shot,
                ))
        except Exception as exc:
            errors.append(f"keyboard journey probe failed: {exc}"[:300])

        new_errors = _error_texts(handle, errors_before)
        if new_errors and not findings:
            findings.append(_finding(
                persona,
                "Unhandled page errors during rapid back/forward/reload",
                severity=Severity.MEDIUM,
                viewport=viewport,
                page_url=handle.page.url,
                repro_steps=steps_taken + [
                    "Observe unhandled console/page errors"],
                evidence={"console_errors": new_errors[:5]},
            ))
    finally:
        await handle.close()
    return PersonaResult(persona=persona, findings=findings, errors=errors[:50])


# ---------------------------------------------------------------------------
# Registry / orchestration
# ---------------------------------------------------------------------------

PersonaFn = Callable[[PersonaContext], Awaitable[PersonaResult]]

PERSONAS: dict[PersonaName, PersonaFn] = {
    PersonaName.DOUBLE_CLICKER: run_double_clicker,
    PersonaName.RTL_BREAKER: run_rtl_breaker,
    PersonaName.FLAKY_NETWORK: run_flaky_network,
    PersonaName.INPUT_FUZZER: run_input_fuzzer,
    PersonaName.IMPATIENT_NAV: run_impatient_nav,
}


async def run_persona(
    name: PersonaName,
    ctx: PersonaContext,
    *,
    fn: PersonaFn | None = None,
) -> PersonaResult:
    """Run one persona time-boxed; crashes become error entries."""
    if name is PersonaName.UX_AUDITOR and fn is None:
        return PersonaResult(
            persona=name,
            errors=[
                "ux_auditor is the static audit component, not an "
                "adversarial persona; it runs via the orchestrator"
            ],
        )
    started = time.monotonic()
    try:
        ctx.policy.assert_persona_allowed(name)
    except PolicyViolation as exc:
        return PersonaResult(persona=name, errors=[f"restricted: {exc}"])
    runner_fn = fn or PERSONAS[name]
    try:
        result = await asyncio.wait_for(
            runner_fn(ctx), timeout=ctx.config.persona_timeout_ms / 1000)
    except asyncio.TimeoutError:
        result = PersonaResult(
            persona=name,
            errors=[f"persona timed out after {ctx.config.persona_timeout_ms}ms"],
        )
    except Exception as exc:  # a persona crash must never kill the scan
        logger.exception("persona %s crashed", name.value)
        result = PersonaResult(
            persona=name,
            errors=["This check could not finish on this site (the page blocked or interrupted it)."],
        )
    if ctx.gate_steps or ctx.gate_unpassed:
        # Trace + repro honesty: findings behind the gate carry the
        # gate pass as step 0, and the debug trace says plainly what
        # was chosen (or that the gate could not be passed).
        result.findings = prepend_gate_steps(
            list(result.findings), tuple(ctx.gate_steps))
        result.debug = [{
            "event": "entry_gate",
            "passed": not ctx.gate_unpassed,
            "steps": list(ctx.gate_steps),
        }, *result.debug][:100]
    result.duration_ms = min(
        int((time.monotonic() - started) * 1000), 30 * 60 * 1000)
    return result


async def run_all_personas(ctx: PersonaContext) -> list[PersonaResult]:
    """Sequential personas (shared request budget + one browser),
    bounded by the overall scan timeout."""
    deadline = time.monotonic() + ctx.config.scan_timeout_ms / 1000
    results: list[PersonaResult] = []
    for name in ctx.config.personas:
        if time.monotonic() >= deadline:
            results.append(PersonaResult(
                persona=name,
                errors=["skipped: overall scan timeout reached"],
            ))
            continue
        results.append(await run_persona(name, ctx))
    return results
