"""Citation + fix enrichment for verified findings (Phase 5).

Every verified finding leaves with a ``rag_citation`` and a
``fix_snippet``. Two sources, in order:

1. The RAG knowledge base, when a search callable is provided and
   returns a confident hit: platform ``standards`` / ``fixes``
   (user_id IS NULL) plus the requesting user's own ``prd``
   documents — never another tenant's. The search callable is built
   tenant-scoped by the service layer (``make_rag_search(db,
   user_id=...)``) and annotates each hit; this module only ranks
   what it is handed. The citation names the retrieved document's
   source + title, so a reader can check it; retrieved prose is
   never dressed up as a code pattern.

   Ranking between the two: a user document wins ONLY when it is
   clearly more relevant (score >= best standard + USER_DOC_MARGIN)
   or no standard clears the confidence floor. Rationale: a PRD is
   product-specific truth ("checkout must allow guest orders") and
   should be cited when it plainly speaks to the finding, but on a
   near-tie the checkable public standard (WCAG/Nielsen) is the
   more authoritative citation for a customer report.
2. A deterministic template library keyed by finding kind. Template
   citations are real, checkable references already used elsewhere
   in this codebase (WCAG 2.2 success criteria, Nielsen heuristics,
   and the seeded Testify fix patterns in
   ``app.rag.knowledge_seed``). Nothing here invents a standard.

Every citation is labelled ``citation_source`` —
``"standard"`` | ``"your_doc"`` | ``"template"`` — stored in
``finding.evidence`` (persisted in the scan's ``bug_evidence``
trace JSON and surfaced by report/data.py). There is deliberately
no Bug column for it: the schema is create_all-only with no
migration framework, so a new column would break existing
databases; evidence JSON is additive and already auditable.

Fix snippets are short, framework-agnostic guidance patterns, and
are labelled as guidance in the report — they are starting points
for the site's own stack, not drop-in patches.

Enrichment never blocks a scan: RAG errors, timeouts in the
callable, or a missing template all degrade to whatever could be
attached (possibly nothing), and the finding itself is untouched
apart from the two enrichment fields.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Iterable

from app.engine.schemas import Finding

logger = logging.getLogger(__name__)

#: Minimum cosine similarity for a RAG hit to be cited. Below this,
#: the template library is more trustworthy than a weak retrieval.
RAG_MIN_SCORE = 0.45

#: How much more relevant a user's own document must be than the
#: best platform standard before it becomes the citation. See the
#: module docstring for the rationale.
USER_DOC_MARGIN = 0.08

CITATION_SOURCES = ("standard", "your_doc", "template")

# rag_search(query) -> [{"title","source","content","score",...}]
RagSearch = Callable[[str], "list[dict[str, Any]] | Awaitable[list[dict[str, Any]]]"]


@dataclass(frozen=True)
class FixTemplate:
    citation: str
    fix: str
    rag_query: str


_TEMPLATES: dict[str, FixTemplate] = {
    "low_contrast": FixTemplate(
        citation="WCAG 2.2 SC 1.4.3 Contrast (Minimum): text needs "
        ">=4.5:1 (3:1 for large text)",
        fix=(
            "/* Guidance: darken text or lighten the background until "
            "the ratio passes; verify with a contrast checker. */\n"
            ".hero-copy { color: #1f2937; /* on #ffffff = 14.7:1 */ }\n"
            "/* Avoid light-gray-on-light-gray body copy entirely. */"
        ),
        rag_query="WCAG contrast minimum 4.5:1 text background",
    ),
    "vague_label": FixTemplate(
        citation="WCAG 2.2 SC 2.4.4 Link Purpose (In Context); "
        "Nielsen heuristic 2 (match between system and real world)",
        fix=(
            "<!-- Guidance: label the outcome, not the gesture. -->\n"
            "<!-- Before: <button>Click Here</button> -->\n"
            "<button>Download the pricing guide (PDF)</button>"
        ),
        rag_query="vague button labels click here submit clear CTA",
    ),
    "duplicate_cta": FixTemplate(
        citation="Nielsen heuristic 8 (aesthetic and minimalist "
        "design); heuristic 4 (consistency and standards)",
        # Label placeholder filled from the finding's actual label
        # in enrich_finding — never invent an unrelated CTA (the
        # example-store report suggested a "Sign up" button for a
        # duplicated الأسعار nav label).
        fix=(
            "<!-- Guidance: one primary action per viewport. Keep the "
            "strongest '{label}' instance, demote or remove the "
            "duplicates so they stop competing. -->\n"
            "<!-- keep one primary '{label}' action in this view; "
            "remove or demote the identical copies -->"
        ),
        rag_query="duplicate redundant CTA competing same action viewport",
    ),
    "missing_alt": FixTemplate(
        citation="WCAG 2.2 SC 1.1.1 Non-text Content",
        fix=(
            "<!-- Guidance: describe the image's purpose; decorative "
            "images get empty alt so screen readers skip them. -->\n"
            "<img src=\"keyboard.jpg\" alt=\"Obsidian mechanical keyboard, "
            "top view\">\n"
            "<img src=\"divider.svg\" alt=\"\" aria-hidden=\"true\">"
        ),
        rag_query="image alt text non-text content accessibility",
    ),
    "unlabeled_field": FixTemplate(
        citation="WCAG 2.2 SC 3.3.2 Labels or Instructions; "
        "SC 1.3.1 Info and Relationships",
        fix=(
            "<!-- Guidance: every field needs a programmatic label; "
            "placeholder text is not a label. -->\n"
            "<label for=\"qty\">Quantity</label>\n"
            "<input id=\"qty\" name=\"quantity\" type=\"number\" min=\"1\">"
        ),
        rag_query="form field label instructions accessible name",
    ),
    "overflow_rtl": FixTemplate(
        citation="WCAG 2.2 SC 1.4.10 Reflow; Arabic RTL layout "
        "guidance (CSS logical properties)",
        fix=(
            "/* Guidance: fluid widths + logical properties so RTL "
            "mirrors instead of overflowing on mobile. */\n"
            ".card { max-width: 100%; box-sizing: border-box; }\n"
            ".card { margin-inline-start: 1rem; "
            "padding-inline-end: 1rem; text-align: start; }\n"
            "/* Avoid fixed pixel widths > viewport and "
            "white-space: nowrap on cards. */"
        ),
        rag_query="Arabic RTL overflow mobile logical properties max-width",
    ),
    "rtl_dir": FixTemplate(
        citation="WCAG 2.2 SC 1.3.1 Info and Relationships "
        "(programmatic direction); HTML dir attribute guidance",
        fix=(
            "<!-- Guidance: declare direction with the language so "
            "browsers, screen readers and CSS agree. -->\n"
            "<html lang=\"ar\" dir=\"rtl\"> <!-- Arabic pages -->\n"
            "<html lang=\"en\" dir=\"ltr\"> <!-- English pages -->"
        ),
        rag_query="Arabic RTL dir attribute lang direction",
    ),
    "dead_control": FixTemplate(
        citation="Nielsen heuristic 1 (visibility of system status); "
        "heuristic 4 (consistency and standards)",
        fix=(
            "// Guidance: a control must do something observable — "
            "act, navigate, or explain why it cannot yet.\n"
            "applyCouponBtn.addEventListener('click', async () => {\n"
            "  const code = couponInput.value.trim();\n"
            "  if (!code) return showCouponMessage('Enter a code first');\n"
            "  const res = await fetch('/api/coupons/validate', {\n"
            "    method: 'POST', body: JSON.stringify({ code })});\n"
            "  showCouponMessage(res.ok ? 'Coupon applied' "
            ": 'That code is not valid');\n"
            "});\n"
            "// If the feature is not ready, remove or disable the "
            "control instead of leaving a dead button."
        ),
        rag_query="dead button no handler click does nothing feedback",
    ),
    "double_submit": FixTemplate(
        citation="Testify Fix Pattern #1: preventing double-submit "
        "race conditions (disable while submitting + server "
        "idempotency key)",
        fix=(
            "// Guidance: guard on the client AND make the server "
            "idempotent — either alone still races.\n"
            "let submitting = false;\n"
            "form.addEventListener('submit', async (e) => {\n"
            "  e.preventDefault();\n"
            "  if (submitting) return;\n"
            "  submitting = true;\n"
            "  submitBtn.disabled = true;\n"
            "  try {\n"
            "    await fetch('/api/orders', { method: 'POST',\n"
            "      headers: { 'Idempotency-Key': crypto.randomUUID() },\n"
            "      body: JSON.stringify(order) });\n"
            "  } finally { submitting = false; "
            "submitBtn.disabled = false; }\n"
            "});\n"
            "// Server: store the Idempotency-Key; a repeat POST with "
            "the same key returns the original order, never a second one."
        ),
        rag_query="double submit race condition idempotency key disable button",
    ),
    "negative_quantity": FixTemplate(
        citation="Testify Fix Pattern #2: validating positive cart "
        "quantities on client and server",
        fix=(
            "<!-- Guidance: constrain in the UI, enforce on the "
            "server; never trust the client total. -->\n"
            "<input type=\"number\" name=\"quantity\" min=\"1\" step=\"1\" "
            "value=\"1\">\n"
            "# Server (Pydantic): quantity: int = Field(ge=1)\n"
            "# Recompute totals server-side from validated quantities."
        ),
        rag_query="negative quantity validation min cart total",
    ),
    "invalid_input": FixTemplate(
        citation="WCAG 2.2 SC 3.3.1 Error Identification; "
        "SC 3.3.3 Error Suggestion",
        fix=(
            "// Guidance: validate on input AND on submit, identify "
            "the error in text next to the field, and re-validate "
            "server-side.\n"
            "if (!/^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$/.test(email)) {\n"
            "  showFieldError(emailInput, 'Enter a valid email, "
            "e.g. name@example.com');\n"
            "  return;\n"
            "}"
        ),
        rag_query="form validation error identification invalid input",
    ),
    "stuck_loading": FixTemplate(
        citation="Testify Fix Pattern #3: handling slow network and "
        "timeouts gracefully; Nielsen heuristic 1 (visibility of "
        "system status)",
        fix=(
            "// Guidance: every loading state needs a timeout, an "
            "error path, and a finally that clears the spinner.\n"
            "const controller = new AbortController();\n"
            "const timer = setTimeout(() => controller.abort(), 8000);\n"
            "setLoading(true);\n"
            "try {\n"
            "  const res = await fetch(url, "
            "{ signal: controller.signal });\n"
            "  if (!res.ok) throw new Error(`HTTP ${res.status}`);\n"
            "  renderResults(await res.json());\n"
            "} catch {\n"
            "  showError('Search failed. Check your connection and "
            "retry.');\n"
            "} finally {\n"
            "  clearTimeout(timer);\n"
            "  setLoading(false);\n"
            "}"
        ),
        rag_query="slow network timeout loading spinner error handling fetch",
    ),
    "corrupted_state": FixTemplate(
        citation="Nielsen heuristic 5 (error prevention); heuristic 9 "
        "(help users recognize, diagnose, and recover from errors)",
        fix=(
            "// Guidance: derive displayed totals from source data on "
            "every render; never persist a computed total that can "
            "go stale or NaN across navigation.\n"
            "const total = items.reduce((sum, item) =>\n"
            "  sum + (Number(item.price) || 0) * "
            "(Number(item.qty) || 0), 0);\n"
            "totalEl.textContent = Number.isFinite(total)\n"
            "  ? formatMoney(total) : formatMoney(0);\n"
            "// Validate restored state (localStorage/history) before "
            "trusting it; fall back to a clean state on bad shapes."
        ),
        rag_query="corrupted cart state NaN total navigation restore",
    ),
    "blank_screen": FixTemplate(
        citation="Nielsen heuristic 1 (visibility of system status); "
        "heuristic 9 (recover from errors)",
        fix=(
            "// Guidance: route changes must render something — "
            "content, a loading skeleton, or an error with a way "
            "back. Guard async renders against stale navigation:\n"
            "let navToken = 0;\n"
            "async function navigate(route) {\n"
            "  const token = ++navToken;\n"
            "  showSkeleton();\n"
            "  const data = await load(route).catch(() => null);\n"
            "  if (token !== navToken) return; // user already moved on\n"
            "  data ? render(data) : renderErrorWithRetry(route);\n"
            "}"
        ),
        rag_query="blank screen navigation loading error recovery",
    ),
    "unhandled_network_error": FixTemplate(
        citation="Testify Fix Pattern #3: handling slow network and "
        "timeouts gracefully",
        fix=(
            "// Guidance: no fetch without a catch. Surface a "
            "retryable message instead of a console-only failure.\n"
            "try {\n"
            "  const res = await fetch(url);\n"
            "  if (!res.ok) throw new Error(`HTTP ${res.status}`);\n"
            "  render(await res.json());\n"
            "} catch {\n"
            "  showError('Something went wrong loading this. Retry?');\n"
            "}"
        ),
        rag_query="unhandled fetch error network failure user message",
    ),
    "missing_h1": FixTemplate(
        citation="WCAG 2.2 SC 1.3.1 Info and Relationships; "
        "SC 2.4.6 Headings and Labels",
        fix=(
            "<!-- Guidance: one <h1> naming the page's main topic; "
            "screen-reader and search users navigate by headings. -->\n"
            "<h1>Developer Gear Store</h1>\n"
            "<!-- Style it freely; do not skip heading levels for looks. -->"
        ),
        rag_query="missing h1 heading page topic accessibility headings",
    ),
    "missing_meta_viewport": FixTemplate(
        citation="WCAG 2.2 SC 1.4.10 Reflow; MDN viewport meta guidance",
        fix=(
            "<!-- Guidance: without this, phones render the desktop "
            "layout shrunk to fit. -->\n"
            '<meta name="viewport" content="width=device-width, '
            'initial-scale=1">'
        ),
        rag_query="meta viewport mobile scaling responsive width device-width",
    ),
    "small_tap_target": FixTemplate(
        citation="WCAG 2.2 SC 2.5.8 Target Size (Minimum, AA: 24px); "
        "SC 2.5.5 Target Size (AAA: 44px); Apple HIG 44pt guidance",
        fix=(
            "/* Guidance: primary controls need a thumb-sized target "
            "on mobile. Padding grows the target without growing text. */\n"
            "@media (max-width: 480px) {\n"
            "  .btn, input, select { min-height: 44px; "
            "padding: 12px 16px; }\n"
            "}"
        ),
        rag_query="tap target size mobile button 44px touch target",
    ),
    "console_error": FixTemplate(
        citation="Nielsen heuristic 1 (visibility of system status); "
        "MDN console.error guidance",
        fix=(
            "// Guidance: console errors on load usually mean a failed "
            "request, a missing element, or a third-party script "
            "breaking. Fix the cause; do not silence the log.\n"
            "try { initWidget(); } catch (err) {\n"
            "  showWidgetFallback(); // user-visible recovery\n"
            "  reportError(err);     // telemetry, not just console\n"
            "}"
        ),
        rag_query="console error page load javascript exception handling",
    ),
    "uncaught_js_error": FixTemplate(
        citation="Nielsen heuristic 1 (visibility of system status); "
        "heuristic 9 (help users recover from errors)",
        fix=(
            "// Guidance: an uncaught exception can stop every script "
            "after it. Guard optional features and add a boundary:\n"
            "window.addEventListener('error', (e) => reportError(e.error));\n"
            "const el = document.querySelector('#widget');\n"
            "if (el) initWidget(el); // never assume the element exists"
        ),
        rag_query="uncaught javascript error exception page load guard",
    ),
    "failed_asset": FixTemplate(
        citation="Nielsen heuristic 1 (visibility of system status); "
        "MDN HTTP response status codes (404/5xx asset failures)",
        fix=(
            "<!-- Guidance: the page references assets the server "
            "does not have (moved, renamed, or not deployed). Fix the "
            "path or restore the file; check the deploy manifest. -->\n"
            '<link rel="stylesheet" href="/assets/app.css">\n'
            '<img src="/images/hero.jpg" alt="...">\n'
            "<!-- Add a CI link/asset check so this fails the build, "
            "not the customer. -->"
        ),
        rag_query="failed asset 404 image script stylesheet not loading",
    ),
    "device_matrix_sideways_scroll": FixTemplate(
        citation="WCAG 2.2 SC 1.4.10 Reflow: content must fit a "
        "320px-wide viewport without two-dimensional scrolling",
        fix=(
            "/* Guidance: fixed pixel widths break on narrower "
            "devices than the one you tested. Make the box fluid "
            "and let it shrink with the screen. */\n"
            ".banner { width: 100%; max-width: 380px; "
            "box-sizing: border-box; }\n"
            "/* Test at 360px and 320px widths, not only your "
            "own phone. */"
        ),
        rag_query="responsive layout sideways scrolling small "
                  "device width reflow max-width fluid",
    ),
    "font_scaling_cut_off": FixTemplate(
        citation="WCAG 2.2 SC 1.4.4 Resize Text: text must resize "
        "to 200% without loss of content or function",
        fix=(
            "/* Guidance: a fixed height + hidden overflow cuts "
            "the label off when text grows. Use min-height so "
            "the box grows with the text. */\n"
            ".btn { min-height: 44px; height: auto; "
            "overflow: visible; }\n"
            "/* Check with browser text size at 200%. */"
        ),
        rag_query="WCAG resize text 200 percent font scaling "
                  "fixed height label cut off min-height",
    ),
    "missing_security_headers": FixTemplate(
        citation="OWASP Secure Headers guidance; OWASP ASVS "
        "security response headers",
        fix=(
            "# Guidance: send these on every HTML response "
            "(adapt CSP to your own assets; test in report-only "
            "mode first).\n"
            "Content-Security-Policy: default-src 'self'; "
            "frame-ancestors 'self'\n"
            "X-Content-Type-Options: nosniff\n"
            "Referrer-Policy: strict-origin-when-cross-origin\n"
            "X-Frame-Options: SAMEORIGIN\n"
            "Strict-Transport-Security: max-age=31536000; "
            "includeSubDomains  # HTTPS only"
        ),
        rag_query="OWASP security headers Content-Security-Policy "
                  "X-Content-Type-Options Referrer-Policy "
                  "X-Frame-Options HSTS",
    ),
    "cookie_flags": FixTemplate(
        citation="OWASP Session Management / cookie security "
        "guidance (HttpOnly, Secure, SameSite)",
        fix=(
            "# Guidance: set all three flags on session cookies.\n"
            "Set-Cookie: session=...; Path=/; HttpOnly; Secure; "
            "SameSite=Lax"
        ),
        rag_query="OWASP cookie flags HttpOnly Secure SameSite "
                  "session cookie security",
    ),
    "mixed_content": FixTemplate(
        citation="MDN Mixed content guidance; OWASP transport "
        "layer protection",
        fix=(
            "<!-- Guidance: load every subresource over HTTPS "
            "on an HTTPS page. -->\n"
            '<script src="https://cdn.example.com/app.js">'
            "</script>\n"
            "<!-- Or serve the asset from your own origin; "
            "check for hardcoded http:// URLs. -->"
        ),
        rag_query="mixed content HTTPS page HTTP subresource "
                  "blocked upgrade insecure requests",
    ),
    "exposed_secret": FixTemplate(
        citation="OWASP Secrets Management guidance: secrets "
        "never ship in client-side code",
        fix=(
            "// Guidance: move the secret server-side, rotate "
            "the exposed value now, and call your own API "
            "instead.\n"
            "// Browser code may only hold public, restricted "
            "keys.\n"
            "const data = await fetch('/api/data')"
            ".then(r => r.json());"
        ),
        rag_query="exposed secret API key public JavaScript "
                  "rotate server-side OWASP secrets management",
    ),
}

# Title/evidence keyword routing when evidence.kind is absent
# (persona findings). Order matters: most specific first.
_KEYWORD_ROUTES: tuple[tuple[str, str], ...] = (
    ("missing_security_headers", r"missing security headers|security headers"),
    ("cookie_flags", r"cookie .*missing flags|missing flags.*cookie"),
    ("mixed_content", r"mixed content"),
    ("exposed_secret", r"exposed secret|secret in public"),
    ("uncaught_js_error", r"uncaught javascript|uncaught .*error on page load"),
    ("console_error", r"console error"),
    ("failed_asset", r"asset\(s\) failed|failed to load \(4xx"),
    ("small_tap_target", r"tap target"),
    ("font_scaling_cut_off", r"200% text size|font scaling"),
    ("device_matrix_sideways_scroll",
     r"device width.*sideways|sideways scrolling"),
    ("missing_meta_viewport", r"meta name=.viewport|missing .*viewport"),
    ("missing_h1", r"no <h1>|missing h1|no h1 heading"),
    ("double_submit", r"double[- ]click|duplicate submission|duplicate order"),
    ("dead_control", r"dead control|does nothing when clicked"),
    ("negative_quantity", r"negative quantity|negative total|negative values"),
    ("stuck_loading", r"stuck in loading|loading state|searching"),
    ("unhandled_network_error", r"unhandled error.*network|network fails"),
    ("corrupted_state", r"corrupted|nan|undefined total"),
    ("blank_screen", r"blank screen|blank/empty"),
    ("rtl_dir", r"dir=.rtl|without dir|rtl direction"),
    ("overflow_rtl", r"overflow"),
    ("low_contrast", r"contrast"),
    ("duplicate_cta", r"duplicate cta|redundant"),
    ("vague_label", r"vague.*label|click here"),
    ("missing_alt", r"alt"),
    ("unlabeled_field", r"unlabeled|no accessible label|no label"),
    ("invalid_input", r"invalid .*passes|passes .*validation|validation"),
)

_EVIDENCE_KIND_ROUTES = {
    "duplicate_cta": "duplicate_cta",
    "vague_label": "vague_label",
    "low_contrast": "low_contrast",
    "missing_alt": "missing_alt",
    "unlabeled_field": "unlabeled_field",
    "overflow": "overflow_rtl",
    "rtl_dir": "rtl_dir",
    "missing_h1": "missing_h1",
    "missing_meta_viewport": "missing_meta_viewport",
    "small_tap_target": "small_tap_target",
    "console_error": "console_error",
    "uncaught_js_error": "uncaught_js_error",
    "failed_asset": "failed_asset",
    "device_matrix_sideways_scroll": "device_matrix_sideways_scroll",
    "font_scaling_cut_off": "font_scaling_cut_off",
    "missing_security_headers": "missing_security_headers",
    "cookie_flags": "cookie_flags",
    "mixed_content": "mixed_content",
    "exposed_secret": "exposed_secret",
}


def template_key_for(finding: Finding) -> str | None:
    kind = finding.evidence.get("kind")
    if isinstance(kind, str) and kind in _EVIDENCE_KIND_ROUTES:
        return _EVIDENCE_KIND_ROUTES[kind]
    haystack = f"{finding.title} {finding.category.value}".lower()
    for key, pattern in _KEYWORD_ROUTES:
        if re.search(pattern, haystack):
            return key
    return None


def template_for(finding: Finding) -> FixTemplate | None:
    key = template_key_for(finding)
    return _TEMPLATES.get(key) if key else None


def hit_citation_source(hit: dict[str, Any]) -> str:
    """Label a RAG hit "standard" or "your_doc".

    The service-layer search annotates hits explicitly; namespace /
    ownership are fallbacks so older callables (platform-only, no
    annotation) keep labelling as "standard".
    """
    label = str(hit.get("citation_source") or "").strip()
    if label in ("standard", "your_doc"):
        return label
    if hit.get("namespace") == "prd" or hit.get("user_id"):
        return "your_doc"
    return "standard"


def choose_rag_hit(hits: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    """Pick the citable hit: confident, standard-preferred, with a
    clearly-more-relevant user document able to win (USER_DOC_MARGIN).
    Pure function — the ranking rule is unit-tested directly."""
    best: dict[str, tuple[float, dict[str, Any]]] = {}
    for hit in hits or []:
        if not isinstance(hit, dict):
            continue
        try:
            score = float(hit.get("score") or 0)
        except (TypeError, ValueError):
            continue
        if score < RAG_MIN_SCORE or not (hit.get("title") or hit.get("source")):
            continue
        label = hit_citation_source(hit)
        if label not in best or score > best[label][0]:
            best[label] = (score, hit)
    standard = best.get("standard")
    yours = best.get("your_doc")
    if yours and (
        standard is None or yours[0] >= standard[0] + USER_DOC_MARGIN
    ):
        return yours[1]
    if standard:
        return standard[1]
    return yours[1] if yours else None


async def _rag_lookup(
    rag_search: RagSearch | None, query: str
) -> dict[str, Any] | None:
    if rag_search is None:
        return None
    try:
        results = rag_search(query)
        if asyncio.iscoroutine(results):
            results = await results
    except Exception:
        logger.exception("RAG enrichment lookup failed; using template")
        return None
    return choose_rag_hit(results or [])



_SECURITY_TOPIC_TERMS = (
    "security header", "content-security-policy", "csp",
    "x-content-type", "referrer-policy", "x-frame",
    "frame-ancestors", "strict-transport", "hsts", "cookie",
    "httponly", "samesite", "mixed content", "secret",
    "api key", "owasp", "clickjacking",
)


def _hit_matches_security_topic(hit: dict[str, Any]) -> bool:
    """A security finding may only cite a hit that is actually
    about security. Retrieval once matched a missing-headers
    finding to h1/viewport guidance with a confident score;
    the deterministic security template is more trustworthy
    than a confident mismatch."""
    haystack = " ".join(
        str(hit.get(k) or "") for k in ("title", "source", "content")
    ).lower()
    return any(term in haystack for term in _SECURITY_TOPIC_TERMS)

async def enrich_finding(
    finding: Finding, *, rag_search: RagSearch | None = None
) -> Finding:
    """Return a copy with citation/fix attached (existing values
    are never overwritten). The citation's origin is recorded as
    ``evidence["citation_source"]``: "standard" (platform RAG),
    "your_doc" (the requesting user's uploaded PRD), or "template"
    (deterministic library). A finding that arrives already cited
    keeps whatever label it carries — we do not guess its origin.
    """
    if finding.rag_citation and finding.fix_snippet:
        return finding
    template = template_for(finding)
    query = (
        template.rag_query
        if template
        else f"{finding.category.value} {finding.title}"
    )
    hit = await _rag_lookup(rag_search, query)
    if hit is not None and finding.category.value == "security" \
            and not _hit_matches_security_topic(hit):
        hit = None  # confident mismatch: template wins

    citation = finding.rag_citation
    fix = finding.fix_snippet
    label: str | None = None
    if hit is not None:
        source = str(hit.get("source") or "").strip()
        title = str(hit.get("title") or "").strip()
        retrieved = " — ".join(part for part in (source, title) if part)
        if not citation:
            label = hit_citation_source(hit)
            if label == "your_doc":
                citation = (
                    f"Your document — {retrieved} "
                    "(retrieved from your uploaded documents)"
                )
            else:
                citation = (
                    f"{retrieved} "
                    "(retrieved from the Testify knowledge base)"
                )
        if not fix and template is None:
            content = str(hit.get("content") or "").strip()
            if content:
                fix = f"Guidance from the knowledge base:\n{content[:1500]}"
    if template is not None:
        if not citation:
            citation = template.citation
            label = "template"
        if not fix:
            fix = template.fix
            if "{label}" in fix:
                actual = str(
                    finding.evidence.get("label") or "").strip()
                if not actual:
                    match = re.search(r"'([^']{1,80})'", finding.title)
                    actual = match.group(1) if match else "the duplicated action"
                # Snippet is guidance text; keep the label inert.
                actual = re.sub(r"[<>\r\n]+", " ", actual)[:80]
                fix = fix.replace("{label}", actual)
    if citation == finding.rag_citation and fix == finding.fix_snippet:
        return finding
    update: dict[str, Any] = {"rag_citation": citation, "fix_snippet": fix}
    if label is not None:
        # No retrieval score is stored: internals are not customer
        # evidence (exports also strip them from old scans).
        evidence = {
            k: v for k, v in finding.evidence.items()
            if k not in ("citation_score", "matched_terms",
                         "retrieval", "vector_score",
                         "keyword_score", "knowledge_pack")
        }
        evidence["citation_source"] = label
        if hit is not None:
            # Citation identity only. Retrieval internals
            # (scores, matched terms, method) are not customer
            # evidence and never belong in a report.
            evidence["citation_chunk"] = {
                "title": str(hit.get("title") or "")[:200],
                "source": str(hit.get("source") or "")[:200],
            }
        update["evidence"] = evidence
    return finding.model_copy(update=update)


async def enrich_findings(
    findings: Iterable[Finding],
    *,
    rag_search: RagSearch | None = None,
) -> list[Finding]:
    """Enrich a batch, preserving order. One finding's enrichment
    failure never loses the finding."""
    enriched: list[Finding] = []
    for finding in findings:
        try:
            enriched.append(
                await enrich_finding(finding, rag_search=rag_search)
            )
        except Exception:
            logger.exception("enrichment failed for %r", finding.title)
            enriched.append(finding)
    return enriched
