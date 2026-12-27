"""Scan orchestrator: discovery -> static UX audit -> personas -> verify.

One scan, end to end:

1. Validate the target through guardrails and derive the mode policy
   from server-side facts only (``domain_verified`` from the domains
   table, ``is_local_demo`` from the validated target itself).
2. Entry gates (country/language selector, cookie banner,
   continue/enter page) are passed deterministically on every fresh
   context — Egypt, then Arabic, then first enabled option, never
   login/checkout/payment — and recorded as repro step 0. An
   unpassable gate is limited coverage (``entry_gate``), caps persona
   work when <2 distinct pages were reached, and identical-content
   pages are fingerprint-deduped so gate flipping cannot burn budget.
3. Same-origin BFS page discovery, capped by ``ScanConfig.max_pages``.
   Links are classified before they are followed: logout/delete/
   payment links are never followed, checkout links only where the
   policy allows submit-class actions (local demo / Full Chaos).
4. Static UX/accessibility audit (``PersonaName.UX_AUDITOR``) per
   page/viewport: DOM issues become findings, EXCEPT
   ``dead_candidate`` — a static heuristic can never prove a control
   is dead (JS handlers are invisible), so only the Double Clicker's
   observed click probe may emit dead-control findings. The root
   page additionally gets the device-matrix (360/768/1280px) and
   200% text-size passes (``app.engine.device_checks``), which only
   report breakage the audited viewports / 100% text size do not
   already show.
5. The five adversarial personas on the pages where they can prove
   something (Double Clicker / Input Fuzzer on form+checkout pages,
   Impatient Nav on root+checkout, RTL/Flaky on root).
6. Dedupe by verifier signature, cap verification volume
   (severity-ordered), replay each candidate twice in fresh browser
   contexts. Only Verified 2/2 findings leave this module as bugs;
   everything else is returned as discarded *with a reason*.

The whole scan is time-boxed by ``ScanConfig.scan_timeout_ms``;
partial results are returned with an honest ``partial_timeout``
status instead of pretending the scan completed.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from app.engine.aggregate import (
    aggregate_findings,
    build_persona_outcomes,
    build_summary_verdict,
    finalize_group_titles,
    instance_count_of,
)
from app.engine.classify import ActionClass, classify_control
from app.engine.coverage import (
    PageCoverageFacts,
    compute_coverage,
    coverage_verdict_text,
    detect_blocked_reason,
)
from app.engine.enrich import RagSearch, enrich_findings
from app.engine.gates import (
    persona_work_capped,
    prepend_gate_steps,
    snapshot_fingerprint,
)
from app.engine.device_checks import (
    DEVICE_KIND,
    FONT_KIND,
    run_device_font_checks,
)
from app.engine.live import LiveFrameSink
from app.engine.login import TestAccountCredentials, perform_login
from app.engine.runtime_checks import runtime_findings_from_handle
from app.engine.scope import mode_checks
from app.engine.security_checks import security_findings
from app.engine.loadtest import LoadProfile, LoadResult, run_load_test
from app.engine.scoring import compute_scores
from app.engine.dom import PageSnapshot, analyze_snapshot, extract_snapshot
from app.engine.guardrails import (
    GuardrailConfig,
    ModePolicy,
    PolicyViolation,
    ScanAction,
    ValidatedTarget,
    policy_for_mode,
    validate_target_url,
)
from app.engine.personas import PersonaContext, classify_element, run_persona
from app.engine.runner import BrowserRunner, RequestBudget, pass_entry_gate, sanitize_url
from app.engine.schemas import (
    ADVERSARIAL_PERSONAS,
    DESKTOP,
    MOBILE,
    Finding,
    FindingCategory,
    PersonaName,
    PersonaResult,
    ScanConfig,
    Severity,
    Viewport,
)
from app.engine.verifier import VerificationOutcome, finding_signature, verify_finding

logger = logging.getLogger(__name__)

#: Hard cap on candidates sent to the verifier per scan. Verification
#: is two fresh browser runs per (persona, page, viewport, pass)
#: group; unbounded verification is a cost/abuse hole. Overflow is
#: counted and reported, never silent. 30 (was 25) since the
#: device-matrix / font-scaling checks added two candidate groups:
#: at 25 the severity-ordered cap would have pushed low-severity
#: seeded findings out of verification on the benchmark store.
MAX_VERIFY_FINDINGS = 30

_SEVERITY_RANK = {
    Severity.CRITICAL: 0,
    Severity.HIGH: 1,
    Severity.MEDIUM: 2,
    Severity.LOW: 3,
    Severity.INFO: 4,
}

ProgressCallback = Callable[[dict[str, Any]], Awaitable[None] | None]
RunnerFactory = Callable[[ScanConfig, ModePolicy, ValidatedTarget], Any]
PersonaRunner = Callable[[PersonaName, PersonaContext], Awaitable[PersonaResult]]


class ScanExecutionError(RuntimeError):
    """The scan could not start/run at all (root page unreachable,
    browser unavailable). Distinct from a completed scan with zero
    findings; the service layer refunds the credit for this case when
    it happens before any page was audited."""


@dataclass
class DiscoveredPage:
    url: str
    depth: int
    snapshot: PageSnapshot
    has_form: bool = False
    has_submit: bool = False
    is_checkout_like: bool = False
    has_search: bool = False


@dataclass
class ScanOutcome:
    status: str  # completed | partial_timeout
    target_url: str
    mode: str
    is_local_demo: bool
    verified_findings: list[Finding] = field(default_factory=list)
    discarded: list[VerificationOutcome] = field(default_factory=list)
    persona_results: list[PersonaResult] = field(default_factory=list)
    pages_visited: list[str] = field(default_factory=list)
    request_count: int = 0
    duration_ms: int = 0
    candidates_found: int = 0
    # Instances behind the candidate groups (aggregation): 13
    # repeats of one contrast pair are 1 candidate group, 13
    # instances. candidates_found counts groups.
    candidate_instances: int = 0
    verification_overflow_count: int = 0
    # Per-persona outcome rows (ran/pages/findings-or-reason),
    # including zero-result personas: silence must explain itself.
    persona_outcomes: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # Phase 5: transparent scores over verified findings (+ load
    # component when a load test ran), with the full breakdown so
    # every deducted point is explainable in UI/report.
    health_score: int | None = None
    clarity_score: int | None = None
    score_breakdown: dict[str, Any] = field(default_factory=dict)
    load_result: dict[str, Any] | None = None
    breaking_point_vus: int | None = None
    p95_latency_ms: float | None = None
    error_rate: float | None = None
    summary_verdict: str | None = None
    # Coverage honesty: {level: full|limited|blocked, pages_audited,
    # pages_attempted, elements_seen, blocked_reason, blocked_pages}.
    # level=blocked => health/clarity are None (withheld), never 100.
    coverage: dict[str, Any] = field(default_factory=lambda: {
        "level": "full", "pages_audited": 0, "pages_attempted": 0,
        "elements_seen": 0, "blocked_reason": None, "blocked_pages": [],
        "final_url": None, "duplicate_pages": 0,
        "entry_gate": {"detected": False, "passed": None, "steps": []},
    })

    def summary_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "target_url": self.target_url,
            "mode": self.mode,
            "is_local_demo": self.is_local_demo,
            "verified_count": len(self.verified_findings),
            "discarded_count": len(self.discarded),
            "candidates_found": self.candidates_found,
            "candidate_instances": self.candidate_instances,
            "persona_outcomes": list(self.persona_outcomes),
            "verification_overflow_count": self.verification_overflow_count,
            "pages_visited": list(self.pages_visited),
            "request_count": self.request_count,
            "duration_ms": self.duration_ms,
            "health_score": self.health_score,
            "clarity_score": self.clarity_score,
            "score_breakdown": self.score_breakdown,
            "load_result": self.load_result,
            "breaking_point_vus": self.breaking_point_vus,
            "p95_latency_ms": self.p95_latency_ms,
            "error_rate": self.error_rate,
            "summary_verdict": self.summary_verdict,
            "coverage": dict(self.coverage),
            "errors": list(self.errors),
        }

    def persona_debug_dict(self) -> dict[str, list[dict[str, Any]]]:
        """Per-persona transparency trace (bounded, secret-free).

        Kept out of summary_dict (which lands in API responses) and
        surfaced explicitly where it belongs: benchmark results and
        scan trace logs. A persona miss without this trace is
        undebuggable — that is how bugs 4/8 hid for two rounds.
        """
        return {
            result.persona.value: list(result.debug[:100])
            for result in self.persona_results
            if result.debug
        }


# ---------------------------------------------------------------------------
# Static UX audit conversion
# ---------------------------------------------------------------------------

# kind -> (severity, category, standard reference, observe-step)
_STATIC_KIND_MAP: dict[str, tuple[Severity, FindingCategory, str, str]] = {
    "duplicate_cta": (
        # Low: competing same-label CTAs are a clarity nit, not a
        # functional bug (and the heuristic only fires on true CTAs
        # competing in one view — see dom.duplicate_cta_groups).
        Severity.LOW,
        FindingCategory.UX,
        "Nielsen heuristic 8: aesthetic and minimalist design (guidance)",
        "Observe the same call-to-action competing with itself",
    ),
    "vague_label": (
        Severity.LOW,
        FindingCategory.UX,
        "WCAG 2.2 SC 2.4.4 Link Purpose; Nielsen heuristic 2",
        "Observe a control whose label does not say what it does",
    ),
    "low_contrast": (
        Severity.MEDIUM,
        FindingCategory.ACCESSIBILITY,
        "WCAG 2.2 SC 1.4.3 Contrast (Minimum)",
        "Observe text below the minimum contrast ratio",
    ),
    "missing_alt": (
        Severity.MEDIUM,
        FindingCategory.ACCESSIBILITY,
        "WCAG 2.2 SC 1.1.1 Non-text Content",
        "Observe an image with no alt attribute",
    ),
    "unlabeled_field": (
        Severity.MEDIUM,
        FindingCategory.ACCESSIBILITY,
        "WCAG 2.2 SC 3.3.2 Labels or Instructions; SC 1.3.1 Info and Relationships",
        "Observe a form field with no accessible label",
    ),
    "overflow": (
        Severity.MEDIUM,  # raised to HIGH on mobile in conversion
        FindingCategory.UX,
        "WCAG 2.2 SC 1.4.10 Reflow",
        "Observe horizontal overflow / sideways scrolling",
    ),
    "missing_h1": (
        Severity.LOW,
        FindingCategory.ACCESSIBILITY,
        "WCAG 2.2 SC 1.3.1 Info and Relationships; SC 2.4.6 Headings and Labels",
        "Observe the page has no <h1> heading naming its main topic",
    ),
    "missing_meta_viewport": (
        Severity.MEDIUM,
        FindingCategory.UX,
        "WCAG 2.2 SC 1.4.10 Reflow; MDN viewport meta guidance",
        "Observe the page rendered at desktop width, shrunk on mobile",
    ),
    "duplicate_id": (
        Severity.MEDIUM,
        FindingCategory.FUNCTIONAL,
        "HTML spec: id must be unique; WCAG 2.2 SC 4.1.1 (parsing)",
        "Observe the same element id used more than once",
    ),
    "heading_order": (
        Severity.LOW,
        FindingCategory.ACCESSIBILITY,
        "WCAG 2.2 SC 1.3.1 Info and Relationships; SC 2.4.6",
        "Observe heading levels skip (screen-reader outline breaks)",
    ),
    "truncated_text": (
        Severity.MEDIUM,
        FindingCategory.UX,
        "WCAG 2.2 SC 1.4.10 Reflow; Nielsen heuristic 1",
        "Observe text clipped with no way to read it in full",
    ),
    "small_tap_target": (
        Severity.LOW,
        FindingCategory.ACCESSIBILITY,
        "WCAG 2.2 SC 2.5.8 Target Size (Minimum); SC 2.5.5 (AAA) 44px",
        "Observe primary controls smaller than 40px on mobile",
    ),
}

# Per-snapshot caps so one broken template cannot flood verification
# with 200 contrast findings for the same footer.
_STATIC_KIND_CAPS = {
    "duplicate_cta": 10,
    "vague_label": 10,
    "low_contrast": 30,  # aggregated by colour pair pre-verification
    "missing_alt": 10,
    "unlabeled_field": 10,
    "overflow": 1,
    "missing_h1": 1,
    "missing_meta_viewport": 1,
    "small_tap_target": 1,
    "duplicate_id": 10,
    "heading_order": 1,
    "truncated_text": 10,
}


def static_findings_from_snapshot(
    snapshot: PageSnapshot,
    *,
    page_url: str,
    viewport: Viewport,
    include_overflow: bool = True,
) -> list[Finding]:
    """Convert DOM issues to ux_auditor findings.

    ``dead_candidate`` is NEVER promoted here: static analysis cannot
    see JS handlers, so deadness requires the Double Clicker's
    observed click probe. ``rtl_dir`` is owned by the RTL Breaker
    persona (which exercises the language toggle) and is not
    duplicated here. ``include_overflow`` is False when the RTL
    Breaker is selected, so the same overflow is not reported twice
    under two components.
    """
    findings: list[Finding] = []
    per_kind: dict[str, int] = {}
    for issue in analyze_snapshot(snapshot):
        if issue.kind in ("dead_candidate", "rtl_dir", "bidi_number"):
            continue
        if issue.kind == "overflow" and not include_overflow:
            continue
        if issue.kind in ("missing_meta_viewport", "small_tap_target") \
                and viewport.width > 480:
            continue  # mobile facts; judged (and replayed) on mobile
        mapping = _STATIC_KIND_MAP.get(issue.kind)
        if mapping is None:
            continue
        if per_kind.get(issue.kind, 0) >= _STATIC_KIND_CAPS.get(issue.kind, 10):
            continue
        per_kind[issue.kind] = per_kind.get(issue.kind, 0) + 1
        severity, category, reference, observe = mapping
        if issue.kind == "overflow":
            if viewport.width <= 480:
                severity = Severity.HIGH
            if snapshot.is_rtl:
                category = FindingCategory.RTL
        evidence = dict(issue.evidence)
        evidence.update(
            {
                "kind": issue.kind,
                "page_url": sanitize_url(page_url),
                "standard_reference": reference,
                "detection": "static DOM audit (ux_auditor), replay-verified",
            }
        )
        findings.append(
            Finding(
                persona=PersonaName.UX_AUDITOR,
                title=issue.title[:255],
                severity=severity,
                category=category,
                viewport=viewport.label,
                page_url=sanitize_url(page_url),
                selector=issue.selector,
                repro_steps=[
                    f"Open {sanitize_url(page_url)} at {viewport.width}px viewport",
                    observe,
                ],
                evidence=evidence,
                verified_2_of_2=False,
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Page discovery (pure link logic, unit-tested)
# ---------------------------------------------------------------------------

_ASSET_EXTENSIONS = frozenset(
    {
        ".css", ".js", ".mjs", ".png", ".jpg", ".jpeg", ".gif", ".svg",
        ".webp", ".ico", ".woff", ".woff2", ".ttf", ".pdf", ".zip",
        ".mp4", ".mp3", ".xml", ".json", ".txt",
    }
)
_NEVER_FOLLOW_PATH = re.compile(
    r"/(logout|log-out|signout|sign-out|delete|remove|cancel|revoke|"
    r"deactivate|unsubscribe)(/|$|\?)",
    re.IGNORECASE,
)
_CHECKOUT_PATH = re.compile(
    r"checkout|cart|basket|order|payment|الدفع|السلة|الطلب", re.IGNORECASE
)
_SAFE_AMBIGUOUS_PATH = re.compile(
    r"/(products?|categor|pricing|features?|about|blog|docs?|help|faq|"
    r"contact|services?|shop|store|collections?)(/|$)",
    re.IGNORECASE,
)
_TRACKING_PARAMS = frozenset({"gclid", "fbclid", "mc_cid", "mc_eid"})


def normalize_discovered_url(url: str, base_url: str) -> str | None:
    """Absolute, fragment-free, tracking-param-free same-origin URL,
    or None if the href is not a followable page link."""
    if not url or url.strip().lower().startswith(
        ("javascript:", "data:", "vbscript:", "mailto:", "tel:", "#")
    ):
        return None
    absolute = urljoin(base_url, url.strip())
    parts = urlsplit(absolute)
    base = urlsplit(base_url)
    if parts.scheme.lower() not in ("http", "https"):
        return None
    if parts.netloc.lower() != base.netloc.lower():
        return None  # same-origin only; external links are out of scope
    if parts.username or parts.password:
        return None
    path = parts.path or "/"
    if any(path.lower().endswith(ext) for ext in _ASSET_EXTENSIONS):
        return None
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    query = urlencode(
        [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
        ]
    )
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))


def extract_candidate_links(
    snapshot: PageSnapshot,
    *,
    base_url: str,
    policy: ModePolicy,
) -> list[tuple[str, int]]:
    """(url, priority) page links worth visiting, safest-first logic.

    Destructive/payment links are never followed in any mode.
    Checkout/cart links are followed only where the policy allows
    submit-class actions (local demo / Full Chaos): in Safe Live on a
    real store we do not wander into stateful checkout flows.
    Ambiguous links are followed only on recognisably safe paths.
    """
    submit_allowed = (
        ScanAction.SUBMIT_FORM in policy.allowed_actions
        or ScanAction.CHECKOUT_CLICK in policy.allowed_actions
    )
    candidates: dict[str, int] = {}
    for el in snapshot.elements:
        if not el.visible or el.disabled or not el.href:
            continue
        url = normalize_discovered_url(el.href, base_url)
        if url is None:
            continue
        path = urlsplit(url).path
        if _NEVER_FOLLOW_PATH.search(path):
            continue
        classification = classify_control(
            text=el.text,
            aria_label=el.name,
            href=el.href,
            type_attr=el.type or None,
            tag=el.tag,
            role=el.role or None,
        )
        if classification.action_class in (
            ActionClass.PAYMENT,
            ActionClass.DESTRUCTIVE,
        ):
            continue
        is_checkout = bool(_CHECKOUT_PATH.search(path)) or (
            classification.action_class is ActionClass.CHECKOUT
        )
        if is_checkout and not submit_allowed:
            continue
        if classification.action_class is ActionClass.AMBIGUOUS and not (
            _SAFE_AMBIGUOUS_PATH.search(path) or is_checkout
        ):
            continue
        priority = 10
        if is_checkout:
            priority = 100
        elif re.search(r"product|pricing|shop|store|cart", path, re.IGNORECASE):
            priority = 50
        elif re.search(r"contact|signup|sign-up|register|login", path, re.IGNORECASE):
            priority = 40
        if url not in candidates or priority > candidates[url]:
            candidates[url] = priority
    return sorted(candidates.items(), key=lambda kv: -kv[1])


def _page_flags(url: str, snapshot: PageSnapshot) -> dict[str, bool]:
    has_submit = any(
        el.visible
        and not el.disabled
        and classify_element(el).action_class
        in (ActionClass.SUBMIT, ActionClass.CHECKOUT)
        for el in snapshot.elements
    )
    return {
        "has_form": bool(snapshot.fields) or has_submit,
        "has_submit": has_submit,
        "is_checkout_like": bool(_CHECKOUT_PATH.search(urlsplit(url).path)),
        "has_search": any(
            el.visible and re.search(r"search|بحث", el.name or el.text, re.IGNORECASE)
            for el in snapshot.elements
        ),
    }


def assign_persona_pages(
    persona: PersonaName, pages: list[DiscoveredPage]
) -> list[DiscoveredPage]:
    """Which discovered pages a persona runs on (max 2, root-biased).

    Double Clicker / Input Fuzzer need forms or checkout pages to
    prove anything — running them only on the homepage is how the
    Broken Store's double-submit bug would be missed. RTL/Flaky stay
    on the root (they exercise toggles/search there). Impatient Nav
    gets root + checkout, where back-nav state corruption bites.
    """
    if not pages:
        return []
    root = pages[0]
    if persona is PersonaName.DOUBLE_CLICKER:
        ranked = sorted(
            pages,
            key=lambda p: (
                0 if p.is_checkout_like else 1,
                0 if p.has_submit else 1,
                p.depth,
            ),
        )
        chosen = [p for p in ranked if p.has_submit][:2]
        return chosen or [root]
    if persona is PersonaName.INPUT_FUZZER:
        chosen = [p for p in pages if p.has_form][:2]
        return chosen or [root]
    if persona is PersonaName.IMPATIENT_NAV:
        chosen = [root]
        checkout = next(
            (p for p in pages if p.is_checkout_like and p.url != root.url), None
        )
        if checkout is not None:
            chosen.append(checkout)
        return chosen
    if persona is PersonaName.FLAKY_NETWORK:
        if root.has_search:
            return [root]
        search_page = next((p for p in pages if p.has_search), None)
        return [search_page or root]
    # RTL_BREAKER (and anything else): root only.
    return [root]


def dedupe_findings(findings: list[Finding]) -> list[Finding]:
    """One candidate per verifier signature, first occurrence wins."""
    seen: set[str] = set()
    unique: list[Finding] = []
    for finding in findings:
        signature = finding_signature(finding)
        if signature in seen:
            continue
        seen.add(signature)
        unique.append(finding)
    return unique


def select_for_verification(
    findings: list[Finding], *, cap: int = MAX_VERIFY_FINDINGS
) -> tuple[list[Finding], list[Finding]]:
    """Severity-ordered (selected, overflow). Overflow is reported,
    never silently dropped."""
    ordered = sorted(findings, key=lambda f: _SEVERITY_RANK[f.severity])
    return ordered[:cap], ordered[cap:]


def replay_url_for_finding(finding: Finding, root_url: str) -> str:
    """Concrete same-origin http(s) URL to replay a finding on.

    Findings carry the page they were found on (``evidence.page_url``
    first, then ``page_url``). Anything that is not a same-origin
    http(s) URL — about:blank transition states, relative paths,
    cross-origin URLs a page tried to plant — falls back to the
    scan root, so replay validation never dies on a non-page URL
    (the bug that discarded the impatient-nav blank candidate with
    InvalidTargetUrl instead of judging it on reproduction).
    """
    root = urlsplit(root_url)
    for candidate in (finding.evidence.get("page_url"), finding.page_url):
        if not candidate or not isinstance(candidate, str):
            continue
        absolute = urljoin(root_url, candidate.strip())
        parts = urlsplit(absolute)
        if parts.scheme.lower() not in ("http", "https"):
            continue
        if parts.netloc.lower() != root.netloc.lower():
            continue
        if parts.username or parts.password:
            continue
        return urlunsplit(
            (parts.scheme.lower(), parts.netloc.lower(),
             parts.path or "/", parts.query, ""))
    return root_url


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------


async def _emit(progress: ProgressCallback | None, event: dict[str, Any]) -> None:
    if progress is None:
        return
    try:
        result = progress(event)
        if asyncio.iscoroutine(result):
            await result
    except Exception:
        logger.exception("scan progress callback failed")



async def _security_audit_handle(handle: Any, page_url: str, actions=None) -> list[Finding]:
    """Passive security audit on an already-loaded page.

    Fetches up to 5 same-origin public scripts (bounded size) to
    scan for exposed-secret patterns; values are never recorded.
    """
    script_texts: dict[str, str] = {}
    try:
        script_texts = await handle.page.evaluate(
            """async () => {
              const out = {};
              const srcs = [...document.querySelectorAll('script[src]')]
                .map(s => s.src)
                .filter(u => u.startsWith(location.origin))
                .slice(0, 5);
              for (const src of srcs) {
                try {
                  const r = await fetch(src);
                  const t = await r.text();
                  out[new URL(src).pathname] = t.slice(0, 200000);
                } catch (e) { /* best effort */ }
              }
              return out;
            }"""
        ) or {}
    except Exception:
        script_texts = {}
    try:
        findings = security_findings(
            page_url=page_url,
            headers=getattr(handle, "last_document_headers", {}) or {},
            set_cookies=getattr(handle, "last_set_cookies", []) or [],
            resource_urls=[r.url for r in getattr(handle, "requests", [])],
            script_texts=script_texts,
        )
        if actions is not None:
            actions.add("security")
        return findings
    except Exception:
        # Passive audit must never sink the scan.
        logger.exception("security audit failed for %s", page_url)
        return []


async def run_scan(
    config: ScanConfig,
    *,
    domain_verified: bool = False,
    is_local_demo: bool | None = None,
    guardrail_config: GuardrailConfig | None = None,
    storage_dir: str | None = None,
    executable_path: str | None = None,
    progress: ProgressCallback | None = None,
    runner_factory: RunnerFactory | None = None,
    persona_runner: PersonaRunner | None = None,
    resolver: Any = None,
    max_verify: int = MAX_VERIFY_FINDINGS,
    load_profile: LoadProfile | None = None,
    rag_search: RagSearch | None = None,
    verify_concurrency: int = 2,
    live_dir: str | None = None,
    login_credentials: TestAccountCredentials | None = None,
    credentials_unavailable: bool = False,
) -> ScanOutcome:
    """Run one full scan. ``domain_verified`` is a server-derived fact
    (domains table); ``is_local_demo``, if passed, must agree with the
    validated target or the scan is refused — it is never trusted as
    an input that grants the local exception."""
    started = time.monotonic()
    deadline = started + config.scan_timeout_ms / 1000
    guardrail_config = guardrail_config or GuardrailConfig()
    persona_runner = persona_runner or run_persona

    await _emit(progress, {"stage": "validating", "message": "Validating target", "percent": 5})
    root_target = await asyncio.to_thread(
        validate_target_url,
        config.target_url,
        config=guardrail_config,
        resolver=resolver,
    )
    if is_local_demo is not None and bool(is_local_demo) != root_target.is_local_demo:
        raise PolicyViolation(
            detail=(
                f"is_local_demo={is_local_demo} disagrees with validated "
                f"target is_local_demo={root_target.is_local_demo}"
            )
        )
    policy = policy_for_mode(
        config.mode,
        domain_verified=domain_verified,
        is_local_demo=root_target.is_local_demo,
    )
    if login_credentials is not None and not (
        domain_verified or root_target.is_local_demo
    ):
        # Credentials are only ever used on a proven-owned domain.
        # The service layer already gates this; refuse here too so
        # no caller can type a saved password into a stranger's site.
        raise PolicyViolation(
            detail="test-account login requested for unverified domain",
            user_message=(
                "A saved test account can only be used on a domain "
                "you have verified ownership of."
            ),
        )
    if load_profile is not None and not root_target.is_local_demo and (
        not domain_verified or config.mode.value != "full_chaos"
    ):
        # Load testing is gated harder than the scan mode: proven
        # ownership or our own demo, never a Safe Live public site.
        # The service layer 403s this before queueing; refuse here
        # too so no caller can bypass it.
        raise PolicyViolation(
            detail="load test requires verified Full Chaos on non-demo targets",
            user_message=(
                "Load testing requires Full Chaos on a verified domain."
            ),
        )

    runners: list[Any] = []
    live_sink = LiveFrameSink(live_dir) if live_dir else None
    live_ctx: dict[str, Any] = {"stage": "validating", "persona": None,
                                "page": sanitize_url(root_target.url),
                                "gate": None}

    async def emit(event: dict[str, Any]) -> None:
        live_ctx["stage"] = str(event.get("stage") or live_ctx["stage"])
        message = str(event.get("message") or "")
        m = re.match(r"Running (\S+) on (\S+)", message)
        if m:
            live_ctx["persona"], live_ctx["page"] = m.group(1), m.group(2)
        elif message.startswith("Auditing "):
            live_ctx["persona"] = None
            live_ctx["page"] = message.removeprefix("Auditing ")
        elif message.startswith("Entry gate"):
            # Plain live/trace metadata: "Chose country: Egypt" etc.
            live_ctx["gate"] = message.removeprefix("Entry gate: ")
        await _emit(progress, event)
        if live_sink is not None:
            for runner_obj in reversed(runners):
                handles = getattr(runner_obj, "active_handles", [])
                if handles:
                    await live_sink.capture(
                        handles[-1].page, stage=live_ctx["stage"],
                        persona=live_ctx["persona"],
                        page_url=sanitize_url(
                            str(getattr(handles[-1].page, "url", "")
                                or live_ctx["page"])),
                        gate=live_ctx.get("gate"))
                    break

    async def live_loop() -> None:
        # Periodic frames between stage changes (personas act for
        # tens of seconds without emitting progress).
        while time.monotonic() < deadline + 30:
            await asyncio.sleep(1.0)
            if live_sink is None:
                return
            for runner_obj in reversed(runners):
                handles = getattr(runner_obj, "active_handles", [])
                if handles:
                    await live_sink.capture(
                        handles[-1].page, stage=live_ctx["stage"],
                        persona=live_ctx["persona"],
                        page_url=sanitize_url(
                            str(getattr(handles[-1].page, "url", "")
                                or live_ctx["page"])),
                        gate=live_ctx.get("gate"))
                    break

    live_task = asyncio.create_task(live_loop()) if live_sink else None

    # Authenticated test-account session, established before
    # discovery and shared by every runner (personas + verifier
    # replays) so findings behind the login verify 2/2 as well.
    auth_state: dict[str, Any] | None = None
    authenticated: bool | None = None
    login_failed = credentials_unavailable
    if credentials_unavailable:
        authenticated = False
    budget = RequestBudget(policy.max_requests_per_scan)

    def make_runner(*, with_storage: bool = True) -> Any:
        if runner_factory is not None:
            runner = runner_factory(config, policy, root_target)
            if not with_storage and hasattr(runner, "storage_dir"):
                # Verification replays must not write evidence files:
                # the original finding already carries its screenshot.
                runner.storage_dir = None
            if auth_state is not None:
                runner.storage_state = auth_state
        else:
            runner = BrowserRunner(
                config,
                policy,
                root_target,
                guardrail_config=guardrail_config,
                storage_dir=storage_dir if with_storage else None,
                resolver=resolver,
                executable_path=executable_path or None,
                storage_state=auth_state,
            )
        if isinstance(runner, BrowserRunner):
            runner.budget = budget
        runners.append(runner)
        return runner

    outcome = ScanOutcome(
        status="completed",
        target_url=root_target.url,
        mode=config.mode.value,
        is_local_demo=root_target.is_local_demo,
    )
    if credentials_unavailable:
        outcome.errors.append("Saved test account unavailable. Only public pages were checked.")
    include_overflow_in_static = PersonaName.RTL_BREAKER not in config.personas
    pages: list[DiscoveredPage] = []
    ux_findings: list[Finding] = []
    ux_errors: list[str] = []
    actions: set[str] = set()
    ux_started = time.monotonic()

    def time_left() -> float:
        return deadline - time.monotonic()

    # -- discovery + static audit ------------------------------------
    # Coverage facts per attempted page (see app.engine.coverage):
    # a page that answers with a bot wall / captcha / sign-in bounce
    # / near-empty shell is NOT audited, its links are NOT followed,
    # personas do NOT run on it, and it can never produce a clean
    # 100/100 — the scan reports blocked/limited coverage instead.
    coverage_facts: list[PageCoverageFacts] = []
    # Entry-gate state for the scan: deterministic steps taken
    # (repro step 0 on findings behind the gate) and whether any
    # gate could not be passed (coverage limited: entry_gate, and
    # persona work capped when <2 distinct pages were reached).
    gate_steps_all: list[str] = []
    gate_unpassed_any = False
    # Discovery stopped at the page cap with links still queued:
    # coverage is limited (discovery_capped), never "full".
    discovery_capped = False
    queued_pages = 0
    # Pages each persona was assigned (flags included), for the
    # per-persona outcome rows: zero findings must say why.
    assigned_pages: dict[str, list[dict[str, Any]]] = {}
    seen_fingerprints: set[str] = set()
    runner = make_runner()
    try:
        if login_credentials is not None:
            await emit(
                {
                    "stage": "login",
                    "message": "Logging in with the saved test account",
                    "percent": 10,
                },
            )
            login_result = await perform_login(
                runner, root_target.url, login_credentials,
            )
            if login_result.ok and login_result.storage_state:
                auth_state = login_result.storage_state
                authenticated = True
                runner.storage_state = auth_state
                # Repro step 0 for everything found behind the
                # login — named, never with the credentials.
                gate_steps_all.append(
                    "Logged in with the saved test account")
            else:
                authenticated = False
                login_failed = True
                outcome.errors.append(
                    "test-account login failed "
                    f"({login_result.reason or 'login_error'}); "
                    "scan continued unauthenticated, pages behind "
                    "the login were not checked"
                )
        queue: list[tuple[int, int, str]] = [(0, 0, root_target.url)]  # (-priority, depth, url)
        seen_urls: set[str] = {normalize_discovered_url(root_target.url, root_target.url) or root_target.url}
        # Attempt cap: blocked/skipped pages may be replaced by the
        # next queued link, but never unboundedly.
        max_attempts = config.max_pages + 5
        while queue and len(pages) < config.max_pages \
                and len(coverage_facts) < max_attempts:
            if time_left() <= 0:
                outcome.status = "partial_timeout"
                outcome.errors.append("scan timeout during page discovery")
                break
            queue.sort()
            _neg_priority, depth, url = queue.pop(0)
            await emit(
                {
                    "stage": "discovering",
                    "message": f"Auditing {sanitize_url(url)}",
                    "percent": 15 + int(20 * len(pages) / max(1, config.max_pages)),
                },
            )
            facts = PageCoverageFacts(url=sanitize_url(url))
            coverage_facts.append(facts)
            snapshot: PageSnapshot | None = None
            page_error: str | None = None
            blocked_reasons: list[str] = []
            page_gate_unpassed = False
            ux_len_before = len(ux_findings)
            # Sideways scroll per audited viewport: the device
            # matrix only reports widths that break when no audited
            # viewport does (see device_checks).
            audited_sideways_px: list[int] = []
            for viewport in config.viewports:
                try:
                    handle = await runner.new_page(viewport)
                except Exception as exc:
                    # Browser unavailable is a scan-level failure
                    # (service refunds), not a per-page skip.
                    raise ScanExecutionError(
                        f"browser could not start: {type(exc).__name__}: {exc}"
                    ) from exc
                snap = None
                page_findings: list[Finding] = []
                try:
                    response = await handle.goto(url)
                    await handle.page.wait_for_timeout(120)
                    snap = await extract_snapshot(handle.page)
                    http_status = getattr(response, "status", None)
                    if not isinstance(http_status, int):
                        http_status = None
                    if facts.http_status is None:
                        facts.http_status = http_status
                    final_url = snap.url or getattr(handle.page, "url", "") or url
                    initial_blocked = detect_blocked_reason(
                        http_status=http_status,
                        requested_url=url,
                        final_url=final_url,
                        title=snap.title,
                        body_text=snap.body_text_sample,
                        elements_seen=len(snap.elements),
                    )
                    # Entry gate before judging the page: a country/
                    # language/cookie/continue gate is passed
                    # deterministically (Egypt -> Arabic -> first
                    # enabled) and the audit runs on the real page
                    # behind it. Never attempted on a captcha/bot
                    # wall, sign-in bounce or HTTP error — those
                    # blocked reasons are not gates. consent_wall /
                    # near_empty are exactly how a thin gate page
                    # presents, so those two do get a gate attempt.
                    if initial_blocked in (None, "consent_wall",
                                           "near_empty_page"):
                        gate = await pass_entry_gate(
                            handle, policy=policy, snapshot=snap,
                            target_url=url)
                        if gate.detected:
                            facts.entry_gate_detected = True
                            if gate.final_snapshot is not None:
                                snap = gate.final_snapshot
                            final_url = snap.url or getattr(
                                handle.page, "url", "") or url
                            new_steps = [step for step in gate.repro_steps
                                         if step not in gate_steps_all]
                            gate_steps_all.extend(new_steps)
                            merged_steps = list(facts.entry_gate_steps)
                            for step in gate.repro_steps:
                                if step not in merged_steps:
                                    merged_steps.append(step)
                            facts.entry_gate_steps = tuple(merged_steps)
                            if gate.passed and not page_gate_unpassed:
                                facts.entry_gate_passed = True
                            if not gate.passed:
                                page_gate_unpassed = True
                                facts.entry_gate_passed = False
                                if not gate_unpassed_any:
                                    await emit({
                                        "stage": "discovering",
                                        "message": (
                                            "Entry gate could not be passed on "
                                            f"{sanitize_url(url)}"),
                                        "percent": 20,
                                    })
                                gate_unpassed_any = True
                            for step in new_steps:
                                await emit({
                                    "stage": "discovering",
                                    "message": f"Entry gate: {step}",
                                    "percent": 20,
                                })
                    blocked = detect_blocked_reason(
                        http_status=http_status,
                        requested_url=url,
                        final_url=final_url,
                        title=snap.title,
                        body_text=snap.body_text_sample,
                        elements_seen=len(snap.elements),
                    )
                    if page_gate_unpassed and blocked in (
                            "consent_wall", "near_empty_page"):
                        # The wall is the unpassed gate itself: the
                        # static audit still runs on the gate page,
                        # coverage reports limited/entry_gate instead
                        # of pretending the site was seen (or blocked
                        # for an unnamed reason).
                        blocked = None
                    if not facts.final_url:
                        facts.final_url = sanitize_url(final_url)
                    if not facts.title:
                        facts.title = snap.title[:200]
                    if blocked:
                        blocked_reasons.append(blocked)
                        snap = None  # wall, not a page: audit nothing
                    else:
                        facts.audited = True
                        audited_sideways_px.append(snap.overflow_px)
                        facts.elements_seen = max(
                            facts.elements_seen, len(snap.elements))
                        page_findings = static_findings_from_snapshot(
                            snap,
                            page_url=url,
                            viewport=viewport,
                            include_overflow=include_overflow_in_static,
                        )
                        page_findings.extend(runtime_findings_from_handle(
                            handle, page_url=url, viewport=viewport))
                        actions.add("ux")
                        if depth == 0 and viewport.name == "desktop":
                            # Passive security audit, root page only.
                            page_findings.extend(
                                await _security_audit_handle(handle, url, actions))
                        if page_findings:
                            # One viewport screenshot per audited
                            # page/viewport, shared by its findings:
                            # Phase 6 annotation draws each finding's
                            # bbox onto this exact frame. Evidence is
                            # best-effort: a screenshot failure must
                            # never sink the audit.
                            try:
                                shot = await handle.screenshot(
                                    f"audit-{viewport.name}")
                            except Exception:
                                shot = None
                            for finding in page_findings:
                                finding.screenshot_path = shot
                except Exception as exc:
                    page_error = f"{type(exc).__name__}: {exc}"[:300]
                    snap = None
                    page_findings = []
                finally:
                    await handle.close()
                if snap is None:
                    continue
                if snapshot is None:
                    snapshot = snap
                ux_findings.extend(page_findings)
            if depth == 0 and facts.audited and time_left() > 0:
                # Device-matrix + 200% text-size passes, root page
                # only (templates repeat; bounded loads). Findings
                # join ux_findings before the duplicate-fingerprint
                # slice below, so a duplicate root drops them too.
                ux_findings.extend(await run_device_font_checks(
                    runner,
                    page_url=url,
                    policy=policy,
                    baseline_sideways_px=max(
                        audited_sideways_px or [0]),
                    audited_widths=[v.width for v in config.viewports],
                ))
            if blocked_reasons:
                if facts.audited:
                    facts.partial_blocked_reason = blocked_reasons[0]
                else:
                    facts.blocked_reason = blocked_reasons[0]
                # A same-origin link we followed answering 4xx/5xx is
                # a broken internal link — a real, replay-verifiable
                # bug, not just coverage loss. Root 4xx is the
                # target itself, not a link bug.
                http_reason = next(
                    (r for r in blocked_reasons
                     if r.startswith("http_")), None)
                if depth > 0 and http_reason:
                    status_code = http_reason.removeprefix("http_")
                    ux_findings.append(Finding(
                        persona=PersonaName.UX_AUDITOR,
                        title=(f"Broken internal link: "
                               f"{urlsplit(url).path or '/'} returns "
                               f"HTTP {status_code}"),
                        severity=Severity.HIGH,
                        category=FindingCategory.FUNCTIONAL,
                        viewport=config.viewports[0].label,
                        page_url=sanitize_url(url),
                        selector=None,
                        repro_steps=[
                            f"Open {sanitize_url(url)}",
                            f"Observe HTTP {status_code} instead of a page",
                        ],
                        evidence={
                            "kind": "broken_link",
                            "status": int(status_code)
                            if status_code.isdigit() else status_code,
                            "page_url": sanitize_url(url),
                            "standard": "Nielsen heuristic 1: visibility "
                                        "of system status",
                        },
                        verified_2_of_2=False,
                    ))
            if snapshot is None:
                if not coverage_facts[:-1] and not blocked_reasons:
                    # Root never even loaded (network/browser error):
                    # scan-level failure, service refunds the credit.
                    # A root that loaded as a bot wall is different:
                    # the scan completes with blocked coverage and
                    # withheld scores (below), not a fake clean bill.
                    raise ScanExecutionError(
                        f"root page could not be loaded: {page_error or 'unknown error'}"
                    )
                if blocked_reasons:
                    outcome.errors.append(
                        f"page blocked {sanitize_url(url)}: {blocked_reasons[0]}")
                else:
                    facts.blocked_reason = facts.blocked_reason or "load_failed"
                    outcome.errors.append(
                        f"page skipped {sanitize_url(url)}: {page_error}")
                continue
            fingerprint = snapshot_fingerprint(snapshot)
            if fingerprint in seen_fingerprints and pages:
                # Same content under another URL (gate flipping
                # /eg <-> /sa <-> /): not a distinct page, its links
                # are not re-queued, and its duplicate static
                # findings are dropped. Coverage counts it as a
                # duplicate, never as another audited page.
                facts.duplicate = True
                del ux_findings[ux_len_before:]
                continue
            seen_fingerprints.add(fingerprint)
            page = DiscoveredPage(
                url=url, depth=depth, snapshot=snapshot, **_page_flags(url, snapshot)
            )
            pages.append(page)
            outcome.pages_visited.append(sanitize_url(url))
            if len(pages) < config.max_pages:
                # A gate choice may land on a country subdomain
                # (eg.shop.example): same registrable site, so its
                # links are in scope. A genuinely different site
                # keeps the requested base, so its links stay out.
                link_base = url
                snap_host = (urlsplit(snapshot.url).hostname or "").lower()
                req_host = (urlsplit(url).hostname or "").lower()
                if snap_host and snap_host != req_host and \
                        snap_host.split(".")[-2:] == req_host.split(".")[-2:]:
                    link_base = snapshot.url
                for link_url, priority in extract_candidate_links(
                    snapshot, base_url=link_base, policy=policy
                ):
                    if link_url not in seen_urls:
                        seen_urls.add(link_url)
                        queue.append((-priority, depth + 1, link_url))

        # Only the max_pages cap counts: attempts burned on
        # duplicate/blocked pages are already judged by the
        # coverage rules for those pages, and a passed entry gate
        # must not be re-labelled limited for them.
        if queue and outcome.status == "completed" \
                and len(pages) >= config.max_pages:
            discovery_capped = True
            queued_pages = len(queue)

        # -- adversarial personas -------------------------------------
        persona_results: dict[PersonaName, PersonaResult] = {}
        capped = persona_work_capped(
            distinct_audited_pages=len(pages),
            gate_unpassed=gate_unpassed_any)
        for name in config.personas:
            if name not in ADVERSARIAL_PERSONAS:
                continue
            merged = PersonaResult(persona=name)
            if capped:
                # Unpassed gate + <2 distinct pages: personas would
                # only re-flip the gate page and burn budget. Static
                # audit above still ran; say so plainly per persona.
                merged.errors.append(
                    "skipped: entry gate could not be passed and fewer "
                    "than 2 distinct pages could be audited; static "
                    "audit only")
                merged.debug.append({
                    "event": "entry_gate", "passed": False,
                    "steps": list(gate_steps_all),
                    "persona_work_capped": True,
                    "distinct_audited_pages": len(pages),
                })
                persona_results[name] = merged
                continue
            persona_pages = assign_persona_pages(name, pages)
            assigned_pages[name.value] = [
                {"url": sanitize_url(p.url), "has_form": p.has_form,
                 "has_submit": p.has_submit, "has_search": p.has_search}
                for p in persona_pages
            ]
            for page in persona_pages:
                if time_left() <= 0:
                    outcome.status = "partial_timeout"
                    merged.errors.append("skipped: overall scan timeout reached")
                    break
                await emit(
                    {
                        "stage": "personas",
                        "message": f"Running {name.value} on {sanitize_url(page.url)}",
                        "percent": 45,
                    },
                )
                try:
                    page_target = await asyncio.to_thread(
                        validate_target_url,
                        page.url,
                        config=guardrail_config,
                        resolver=resolver,
                    )
                except Exception as exc:
                    merged.errors.append(
                        f"page target re-validation failed for {sanitize_url(page.url)}: {exc}"[:300]
                    )
                    continue
                if page_target.is_local_demo and not root_target.is_local_demo:
                    merged.errors.append(
                        f"refused local page {sanitize_url(page.url)} in a public scan"
                    )
                    continue
                ctx = PersonaContext(
                    config=config, policy=policy, target=page_target, runner=runner, actions=actions
                )
                try:
                    result = await asyncio.wait_for(
                        persona_runner(name, ctx),
                        timeout=max(5.0, min(config.persona_timeout_ms/1000, time_left())),
                    )
                except asyncio.TimeoutError:
                    merged.errors.append(
                        f"persona time cap reached on {sanitize_url(page.url)}; moved on")
                    continue
                merged.findings.extend(result.findings)
                merged.errors.extend(result.errors)
                merged.debug.extend(
                    {**entry, "page_url": sanitize_url(page.url)}
                    if isinstance(entry, dict) else entry
                    for entry in result.debug
                )
                merged.debug = merged.debug[:100]
                merged.duration_ms = min(
                    merged.duration_ms + result.duration_ms, 30 * 60 * 1000
                )
            merged.findings = merged.findings[:200]
            merged.errors = merged.errors[:50]
            persona_results[name] = merged
    finally:
        await runner.close()

    if gate_steps_all:
        # Findings behind the gate carry the gate pass as repro
        # step 0 (persona findings may already, via run_persona;
        # prepend_gate_steps is idempotent).
        ux_findings = prepend_gate_steps(ux_findings, tuple(gate_steps_all))
        for result in persona_results.values():
            result.findings = prepend_gate_steps(
                list(result.findings), tuple(gate_steps_all))
    ux_result = PersonaResult(
        persona=PersonaName.UX_AUDITOR,
        findings=[f for f in ux_findings
                  if f.persona is PersonaName.UX_AUDITOR][:200],
        duration_ms=min(int((time.monotonic() - ux_started) * 1000), 30 * 60 * 1000),
        errors=ux_errors[:50],
    )
    security_result = PersonaResult(
        persona=PersonaName.SECURITY_AUDITOR,
        findings=[f for f in ux_findings
                  if f.persona is PersonaName.SECURITY_AUDITOR][:50],
        duration_ms=0,
        errors=[],
    )
    outcome.persona_results = [
        ux_result, security_result, *persona_results.values()]
    # Persona errors must be visible in the outcome/trace, never
    # swallowed: a scan where every persona crashed on a redirect
    # loop otherwise looks identical to a clean scan (the aclk
    # lesson — progress said personas ran, trace said nothing).
    for result in outcome.persona_results:
        for error in result.errors[:5]:
            outcome.errors.append(f"{result.persona.value}: {error}"[:320])
    outcome.errors = outcome.errors[:50]

    # -- dedupe, cap, verify ------------------------------------------
    # Aggregate repeated instances (same contrast pair across
    # pages, same template issue everywhere) into one candidate
    # group each; the representative is replay-verified 2/2 and
    # evidence lists the instances. Exact duplicates collapse too.
    candidates = aggregate_findings(
        [f for result in outcome.persona_results for f in result.findings]
    )
    outcome.candidates_found = len(candidates)
    outcome.candidate_instances = sum(
        instance_count_of(f) for f in candidates)
    selected, overflow = select_for_verification(candidates, cap=max_verify)
    outcome.verification_overflow_count = len(overflow)
    for finding in overflow:
        outcome.discarded.append(
            VerificationOutcome(
                finding=finding,
                verified=False,
                reproductions=0,
                discarded_reason=(
                    f"verification cap ({max_verify}) reached; lower-severity "
                    "candidate not replayed this scan"
                ),
            )
        )

    viewport_by_label = {v.label: v for v in config.viewports}

    async def replay_once(finding: Finding) -> list[Finding]:
        page_url = replay_url_for_finding(finding, root_target.url)
        page_target = await asyncio.to_thread(
            validate_target_url,
            page_url,
            config=guardrail_config,
            resolver=resolver,
        )
        if page_target.is_local_demo and not root_target.is_local_demo:
            raise PolicyViolation(detail="replay attempted to reach local demo")
        fresh = make_runner(with_storage=False)
        try:
            if finding.persona is PersonaName.SECURITY_AUDITOR:
                handle = await fresh.new_page(DESKTOP)
                try:
                    await handle.goto(page_url)
                    await handle.page.wait_for_timeout(120)
                    return await _security_audit_handle(handle, page_url)
                finally:
                    await handle.close()
            if finding.persona is PersonaName.UX_AUDITOR and \
                    finding.evidence.get("kind") in (DEVICE_KIND, FONT_KIND):
                # Device-matrix / font-scaling findings reproduce by
                # re-running the same pass in this fresh context.
                # The differential baseline travels in evidence
                # (discovery measured it at the audited viewports;
                # the font pass re-measures its 100% baseline in
                # the replay load itself).
                kind = finding.evidence.get("kind")
                device_width = finding.evidence.get("device_width")
                return await run_device_font_checks(
                    fresh,
                    page_url=page_url,
                    policy=policy,
                    baseline_sideways_px=int(
                        finding.evidence.get("baseline_sideways_px") or 0),
                    audited_widths=(),
                    passes=("device",) if kind == DEVICE_KIND else ("font",),
                    device_widths=(
                        {int(device_width)} if device_width else None),
                    with_screenshots=False,
                )
            if finding.persona is PersonaName.UX_AUDITOR:
                viewport = viewport_by_label.get(
                    finding.viewport,
                    MOBILE if finding.viewport == MOBILE.label else DESKTOP,
                )
                handle = await fresh.new_page(viewport)
                try:
                    response = await handle.goto(page_url)
                    await handle.page.wait_for_timeout(120)
                    snap = await extract_snapshot(handle.page)
                    http_status = getattr(response, "status", None)
                    http_status = http_status \
                        if isinstance(http_status, int) else None
                    initial_blocked = detect_blocked_reason(
                        http_status=http_status,
                        requested_url=page_url,
                        final_url=snap.url or page_url,
                        title=snap.title,
                        body_text=snap.body_text_sample,
                        elements_seen=len(snap.elements),
                    )
                    # Fresh context => the entry gate is back. Replay
                    # the same deterministic gate pass as discovery
                    # (persona replay does it in personas._open), or
                    # findings behind the gate could never reproduce
                    # 2/2. Captcha/sign-in/HTTP walls are not gates.
                    gate_unpassed = False
                    if initial_blocked in (None, "consent_wall",
                                           "near_empty_page"):
                        gate = await pass_entry_gate(
                            handle, policy=policy, snapshot=snap,
                            target_url=page_url)
                        if gate.final_snapshot is not None:
                            snap = gate.final_snapshot
                        gate_unpassed = gate.detected and not gate.passed
                    blocked = detect_blocked_reason(
                        http_status=http_status,
                        requested_url=page_url,
                        final_url=snap.url or page_url,
                        title=snap.title,
                        body_text=snap.body_text_sample,
                        elements_seen=len(snap.elements),
                    )
                    if blocked and not (
                            gate_unpassed and blocked in (
                                "consent_wall", "near_empty_page")):
                        # Broken-link findings reproduce exactly when
                        # the replay also answers 4xx/5xx.
                        if (finding.evidence.get("kind") == "broken_link"
                                and blocked.startswith("http_")):
                            return [finding]
                        # Replay hit a wall: nothing reproduces.
                        # Honest non-reproduction, not a pass. (An
                        # unpassed gate page itself still replays:
                        # static findings on it were real.)
                        return []
                    replayed = static_findings_from_snapshot(
                        snap,
                        page_url=page_url,
                        viewport=viewport,
                        include_overflow=include_overflow_in_static,
                    )
                    # Runtime checks (console/page errors, failed
                    # assets) reproduce the same way: fresh load,
                    # same records.
                    replayed.extend(runtime_findings_from_handle(
                        handle, page_url=page_url, viewport=viewport))
                    return replayed
                finally:
                    await handle.close()
            ctx = PersonaContext(
                config=config, policy=policy, target=page_target, runner=fresh
            )
            result = await persona_runner(finding.persona, ctx)
            return list(result.findings)
        finally:
            await fresh.close()

    # Grouped verification: one fresh persona run reproduces (or
    # not) every candidate that persona produced on that page, so
    # findings sharing (persona, page, viewport) share their two
    # replay runs instead of re-running the persona 2x per finding.
    # Still exactly two independent fresh-context runs per group —
    # the 2/2 guarantee is unchanged, the browser minutes are not.
    _replay_cache: dict[tuple, list[list[Finding]]] = {}
    _replay_locks: dict[tuple, asyncio.Lock] = {}
    _replay_attempts: dict[int, int] = {}

    async def replay(finding: Finding) -> list[Finding]:
        page_url = replay_url_for_finding(finding, root_target.url)
        group = (
            finding.persona.value,
            page_url,
            finding.viewport
            if finding.persona in (PersonaName.UX_AUDITOR,
                                   PersonaName.SECURITY_AUDITOR) else "",
            # Device/font passes replay differently from the static
            # audit and from each other (a 1280px device finding and
            # the 1280px font finding must not share replay runs);
            # every other UX kind shares the static-audit replay.
            finding.evidence.get("kind")
            if finding.evidence.get("kind") in (DEVICE_KIND, FONT_KIND)
            else "",
        )
        attempt = _replay_attempts.get(id(finding), 0)
        _replay_attempts[id(finding)] = attempt + 1
        lock = _replay_locks.setdefault(group, asyncio.Lock())
        async with lock:
            runs = _replay_cache.setdefault(group, [])
            while len(runs) <= attempt:
                runs.append(await replay_once(finding))
            return runs[attempt]

    # Verification replays run with bounded concurrency: each replay
    # already uses a fresh runner/browser context, so isolation
    # holds; 2 concurrent contexts is the laptop-safe default
    # (personas stay sequential — they share one runner and mutate
    # target state). Results are re-ordered by candidate index, so
    # finding order and counts are identical to the sequential run.
    verify_semaphore = asyncio.Semaphore(max(1, verify_concurrency))
    completed_verifications = 0

    async def verify_one(
        index: int, finding: Finding
    ) -> tuple[int, VerificationOutcome]:
        nonlocal completed_verifications
        async with verify_semaphore:
            if time_left() <= 0:
                return index, VerificationOutcome(
                    finding=finding,
                    verified=False,
                    reproductions=0,
                    discarded_reason="scan timeout before verification replay",
                )
            try:
                verification = await asyncio.wait_for(
                    verify_finding(finding, replay),
                    timeout=max(1.0, time_left()),
                )
            except asyncio.TimeoutError:
                verification = VerificationOutcome(
                    finding=finding,
                    verified=False,
                    reproductions=0,
                    discarded_reason="scan timeout during verification replay",
                )
            completed_verifications += 1
            await emit(
                {
                    "stage": "verifying",
                    "message": (
                        f"Verified {completed_verifications}/"
                        f"{len(selected)} findings (2/2 replay)"
                    ),
                    "percent": 75
                    + int(15 * completed_verifications / max(1, len(selected))),
                },
            )
            return index, verification

    verification_results = await asyncio.gather(
        *(verify_one(index, finding) for index, finding in enumerate(selected))
    )
    for _index, verification in sorted(verification_results, key=lambda pair: pair[0]):
        if "scan timeout" in (verification.discarded_reason or ""):
            outcome.status = "partial_timeout"
        if verification.verified:
            outcome.verified_findings.append(verification.finding)
        else:
            outcome.discarded.append(verification)

    # Group titles gain their instance counts only now: the title
    # is part of the verifier signature, so candidates keep their
    # original title through replay.
    outcome.verified_findings = finalize_group_titles(
        outcome.verified_findings)

    # -- enrichment (citations + fixes), load test, scores ----------
    outcome.verified_findings = await enrich_findings(
        outcome.verified_findings, rag_search=rag_search
    )

    outcome.coverage = compute_coverage(
        coverage_facts,
        discovery_capped=discovery_capped,
        queued_pages=queued_pages,
        authenticated=authenticated,
        login_failed=login_failed,
        credentials_unavailable=credentials_unavailable,
        budget_exceeded=budget.exceeded,
    )
    assigned_pages[PersonaName.SECURITY_AUDITOR.value] = [
        {"url": sanitize_url(pages[0].url), "has_form": pages[0].has_form,
         "has_submit": pages[0].has_submit,
         "has_search": pages[0].has_search}
    ] if pages else []
    assigned_pages[PersonaName.UX_AUDITOR.value] = [
        {"url": sanitize_url(p.url), "has_form": p.has_form,
         "has_submit": p.has_submit, "has_search": p.has_search}
        for p in pages
    ]
    outcome.persona_outcomes = build_persona_outcomes(
        outcome.persona_results,
        assigned_pages=assigned_pages,
        verified_findings=outcome.verified_findings,
        coverage=outcome.coverage,
    )
    coverage_blocked = outcome.coverage["level"] == "blocked"

    load_result: LoadResult | None = None
    safe = config.mode.value == "safe_live" and not root_target.is_local_demo
    load_status = "safe" if safe else "off"
    if load_profile is not None and coverage_blocked:
        load_status = "blocked"
        # Never load-test a wall: the numbers would describe the
        # bot check, not the site.
        outcome.errors.append(
            "load test skipped: site blocked the audit browser "
            f"({outcome.coverage.get('blocked_reason')})")
    elif load_profile is not None and time_left() > 0:
        load_status = "failed"
        await emit(
            {"stage": "load_test", "message": "Running load test", "percent": 92},
        )
        try:
            load_result = await run_load_test(
                root_target.url,
                domain_verified=domain_verified,
                is_local_demo=root_target.is_local_demo,
                profile=load_profile,
                guardrail_config=guardrail_config,
                resolver=resolver,
                progress=progress,
            )
            outcome.load_result = load_result.to_dict()
            if load_result.total_requests:
                load_status = "stopped" if load_result.aborted else "ran"
            else:
                load_status = "unknown"
            outcome.breaking_point_vus = load_result.breaking_point_vus
            outcome.p95_latency_ms = load_result.peak_p95_ms
            outcome.error_rate = round(load_result.overall_error_rate, 4)
        except Exception as exc:
            # A failed load test must not lose the verified QA
            # results; record it honestly and score without it.
            logger.exception("load test failed for %s", root_target.url)
            outcome.errors.append(
                f"load test failed: {type(exc).__name__}: {exc}"[:300]
            )
    elif load_profile is not None:
        load_status = "limit"
        outcome.errors.append("load test skipped: scan timeout reached")

    outcome.coverage["mode_checks"] = mode_checks(
        actions, {name.name for name in config.personas}, safe=safe,
        blocked=coverage_blocked, capped=capped, limited=budget.exceeded or time_left() <= 0,
        authenticated=authenticated, unavailable=credentials_unavailable, load_status=load_status,
    )
    scores = compute_scores(outcome.verified_findings, load_result=load_result)
    coverage_text = coverage_verdict_text(outcome.coverage)
    if coverage_blocked:
        # Withheld, not 100: we did not see the site, so we do not
        # grade it. Breakdown records why, for UI/report honesty.
        outcome.health_score = None
        outcome.clarity_score = None
        outcome.score_breakdown = {
            "formula": "v1",
            "withheld": True,
            "withheld_reason": outcome.coverage.get("blocked_reason"),
            "coverage": dict(outcome.coverage),
            "verified_findings_counted": len(outcome.verified_findings),
        }
        outcome.summary_verdict = coverage_text or (
            "We couldn't fully check this site. Scores are withheld.")
    else:
        outcome.health_score = scores.health_score
        outcome.clarity_score = scores.clarity_score
        outcome.score_breakdown = scores.breakdown
        outcome.summary_verdict = build_summary_verdict(
            outcome.verified_findings,
            pages_visited=len(outcome.pages_visited),
            discarded=len(outcome.discarded),
            health_score=scores.health_score,
            clarity_score=scores.clarity_score,
        )
        if coverage_text:
            outcome.summary_verdict = (
                f"{coverage_text} {outcome.summary_verdict}")
    if load_result is not None:
        outcome.summary_verdict += f" Load: {load_result.verdict}"

    outcome.request_count = sum(
        int(getattr(r, "request_count", 0) or 0) for r in runners
    )
    outcome.duration_ms = int((time.monotonic() - started) * 1000)
    if live_task is not None:
        live_task.cancel()
    await emit(
        {"stage": "done", "message": "Scan finished", "percent": 100},
    )
    return outcome
