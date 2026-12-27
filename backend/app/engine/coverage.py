"""Coverage honesty: did we actually get to see the site?

A scan that hits a bot wall / captcha / sign-in redirect / near-empty
shell and then reports "0 bugs, Health 100" is lying by omission —
a blocked-site lesson. This module is the pure, unit-tested core that
decides, per page and per scan, whether the audit saw a usable page:

- ``detect_blocked_reason`` classifies one loaded page from facts the
  orchestrator already captures (document HTTP status, final URL after
  redirects, title, body-text sample, interactive-element count).
- ``compute_coverage`` folds per-page facts into the scan-level
  coverage dict surfaced in the outcome, trace, API and exports:
  ``{level, pages_audited, pages_attempted, elements_seen,
  blocked_reason, blocked_pages}`` where level is
  ``full | limited | blocked``.
- ``coverage_verdict_text`` is the plain-language sentence shown to
  the customer when coverage is not full.

Heuristics are deliberately conservative about false "blocked"
calls on rich pages: a real store that merely *mentions* captchas or
sells robot vacuums must not be declared blocked. Text patterns only
convict when the page is also thin (few elements / little text), the
pattern is in the title, or the pattern is a strong bot-wall phrase.
HTTP status and sign-in/captcha redirect paths convict on their own:
the server told us plainly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

#: Document statuses that mean "you may not audit this page".
#: 401/403/429/503 are the bot-wall family; 404/410/5xx mean the
#: document itself is an error page, and auditing an error page as if
#: it were the site would be the same dishonesty in a different hat.
BLOCKED_HTTP_STATUSES = frozenset({401, 403, 404, 410, 429, 500, 502, 503, 504})

# Strong bot-wall phrases: presence in title, or in body text of a
# thin page, means a challenge/interstitial, not real content.
_STRONG_PATTERNS = (
    r"verify you are human",
    r"verify that you are human",
    r"are you a robot",
    r"make sure you'?re not a robot",
    r"i'?m not a robot",
    r"enter the characters you see",
    r"type the characters you see",
    r"unusual traffic",
    r"access denied",
    r"checking your browser",
    r"bot detection",
    r"security check.*(?:human|robot|browser)",
    r"please complete the security check",
    r"attention required!?\s*\|\s*cloudflare",
    r"just a moment\.\.\.",
    r"enable javascript and cookies to continue",
    # Arabic bot-wall phrasing.
    r"تحقق من أنك (?:لست|إنسان|بشري)",
    r"أثبت أنك لست روبوت",
    r"لست روبوتا?",
    r"تم حظر (?:طلبك|الوصول|عنوان)",
    r"الوصول مرفوض",
    r"نشاط غير معتاد",
    r"أدخل الأحرف التي تراها",
    r"التحقق الأمني",
)
# Weak signals: only convict on a thin page (a login form embedding
# reCAPTCHA on an otherwise rich page is not a bot wall).
_WEAK_PATTERNS = (
    r"\bcaptcha\b",
    r"\brecaptcha\b",
    r"\bhcaptcha\b",
    r"كابتشا",
    r"روبوت",
    r"تحقق",
)
_STRONG_RE = re.compile("|".join(_STRONG_PATTERNS), re.IGNORECASE)

# Consent / redirect interstitials: the browser stopped at a gate
# page (Google consent, ad-click redirect notice) instead of the
# site. Thin-page only, like the strong patterns. This is exactly
# what a pasted Google Ads click URL (google.com/aclk?...) serves.
_CONSENT_RE = re.compile(
    r"before you continue to|we use cookies and data to|"
    r"قبل المتابعة إلى|نستخدم ملفات تعريف الارتباط",
    re.IGNORECASE)
_REDIRECT_NOTICE_RE = re.compile(
    r"redirect notice|the previous page is sending you|"
    r"you are being redirected|if you are not redirected",
    re.IGNORECASE)
_WEAK_RE = re.compile("|".join(_WEAK_PATTERNS), re.IGNORECASE)

# Final-URL paths that mean we were bounced to a gate, not the page
# we asked for. Compared against the requested path so deliberately
# scanning a login page is not misread as a redirect wall.
_GATE_PATH_RE = re.compile(
    r"/(?:sign-in|signin|sign_in|log-in|login|log_in|auth|oauth|"
    r"captcha|challenge|verify|verification|account/login|"
    r"ap/signin|gp/sign-in)(?:/|$)",
    re.IGNORECASE,
)

#: Below this many interactive elements across the whole scan, even a
#: "loaded" page gave us almost nothing to audit -> limited.
MIN_ELEMENTS_FOR_FULL = 8


@dataclass
class PageCoverageFacts:
    """What one attempted page gave us, across its viewports."""

    url: str
    audited: bool = False            # usable DOM on >= 1 viewport
    elements_seen: int = 0           # max interactive elements, audited viewports
    blocked_reason: str | None = None  # set when no viewport was usable
    partial_blocked_reason: str | None = None  # some viewport blocked, one audited
    http_status: int | None = None
    final_url: str | None = None
    title: str = ""
    # Entry gate (country/language/cookie/continue) seen on this page.
    # Detected + not passed => limited coverage, reason entry_gate,
    # even though the gate page itself was statically audited: the
    # real pages behind it were not seen. Passed => no penalty;
    # coverage then reflects the real pages found behind the gate.
    entry_gate_detected: bool = False
    entry_gate_passed: bool = False
    entry_gate_steps: tuple[str, ...] = ()
    # Same content fingerprint as an earlier page (gate flipping
    # between /eg, /sa, /): excluded from attempted/audited counts so
    # one page served three ways is never reported as three pages.
    duplicate: bool = False


def _path(url: str | None) -> str:
    if not url:
        return ""
    try:
        return urlsplit(url).path or "/"
    except ValueError:
        return ""


def detect_blocked_reason(
    *,
    http_status: int | None = None,
    requested_url: str = "",
    final_url: str = "",
    title: str = "",
    body_text: str = "",
    elements_seen: int = 0,
) -> str | None:
    """Reason code if this loaded page is a wall, else None.

    Reason codes: ``http_<status>``, ``captcha_or_bot_check``,
    ``sign_in_redirect``, ``near_empty_page``.
    """
    if http_status in BLOCKED_HTTP_STATUSES:
        return f"http_{http_status}"

    requested_path = _path(requested_url)
    final_path = _path(final_url)
    if (
        final_path
        and final_path.rstrip("/") != requested_path.rstrip("/")
        and _GATE_PATH_RE.search(final_path)
        and not _GATE_PATH_RE.search(requested_path)
    ):
        # Large sites bounce bots to /ap/signin or a captcha path; a
        # requested login page that stays on login is not a wall.
        if "captcha" in final_path.lower() or "challenge" in final_path.lower():
            return "captcha_or_bot_check"
        return "sign_in_redirect"

    text = (body_text or "")[:4000]
    text_len = len(text.strip())
    thin = elements_seen < 30 or text_len < 1500

    if _STRONG_RE.search(title or ""):
        return "captcha_or_bot_check"
    if thin and _STRONG_RE.search(text):
        return "captcha_or_bot_check"
    if elements_seen < 15 and text_len < 800 and _WEAK_RE.search(
        f"{title}\n{text}"
    ):
        return "captcha_or_bot_check"
    if thin and _CONSENT_RE.search(f"{title}\n{text}"):
        return "consent_wall"
    if thin and _REDIRECT_NOTICE_RE.search(f"{title}\n{text}"):
        return "redirect_interstitial"

    if elements_seen == 0 and text_len < 50:
        return "near_empty_page"
    # A legitimate minimal page (checkout with back link + pay
    # button, a login form) has ~2 interactive elements and short
    # text — that is a page to audit, not a wall. Only a shell
    # with at most one control counts as near-empty.
    if elements_seen <= 1 and text_len < 200:
        return "near_empty_page"
    return None


def compute_coverage(
    pages: list[PageCoverageFacts],
    *,
    discovery_capped: bool = False,
    queued_pages: int = 0,
    authenticated: bool | None = None,
    login_failed: bool = False,
    credentials_unavailable: bool = False,
    budget_exceeded: bool = False,
) -> dict[str, Any]:
    """Fold per-page facts into the scan-level coverage dict.

    - ``blocked``: the root page (first attempted) gave us nothing
      usable — scores must be withheld, not shown as 100.
    - ``limited``: some page/viewport was blocked or skipped, so
      few interactive elements were seen that "full" would
      overclaim, an entry gate could not be passed, or discovery
      stopped at the max_pages cap with more links still queued
      (``discovery_capped`` — the rest of the site was not seen,
      so "full" would overclaim; example-store.test lesson). A site that
      merely *has* a login page is not limited for that alone.
    - ``full``: every attempted page audited with a usable DOM and
      no queued pages left undiscovered.
    """
    duplicate_pages = sum(1 for p in pages if p.duplicate)
    pages = [p for p in pages if not p.duplicate]
    attempted = len(pages)
    audited_pages = [p for p in pages if p.audited]
    audited = len(audited_pages)
    elements_seen = sum(p.elements_seen for p in audited_pages)
    blocked_pages = [
        {"url": p.url, "reason": p.blocked_reason or p.partial_blocked_reason}
        for p in pages
        if p.blocked_reason or p.partial_blocked_reason
    ]

    root = pages[0] if pages else None
    # Cross-site redirect: we audited *a* page, but not the site that
    # was entered (ad-click URLs, shorteners, country bounces). That
    # is limited coverage with the final URL named, never silent.
    redirected_elsewhere = bool(
        root is not None and root.audited and root.final_url
        and _registrable_host(root.final_url)
        and _registrable_host(root.final_url)
        != _registrable_host(root.url))
    gate_unpassed = any(
        p.entry_gate_detected and not p.entry_gate_passed for p in pages)
    if root is None or not root.audited:
        level = "blocked"
        reason = (root.blocked_reason if root else None) or "root_page_unreachable"
        if gate_unpassed and reason in ("near_empty_page", "consent_wall"):
            # The wall *is* the entry gate; name it plainly. Scores
            # are still withheld (blocked), never guessed.
            reason = "entry_gate"
    elif credentials_unavailable:
        level = "limited"
        reason = "credentials_unavailable"
    elif login_failed:
        # A saved test account exists but login did not succeed:
        # public pages were audited, pages behind the login were
        # not. Limited, named plainly — never a silent full.
        level = "limited"
        reason = "login_failed"
    elif budget_exceeded:
        level = "limited"
        reason = "request_budget"
    elif gate_unpassed:
        # We audited the gate page (static audit still runs), but the
        # site behind it was not reached: limited, not full, and the
        # reason says exactly why.
        level = "limited"
        reason = "entry_gate"
    elif audited < attempted or blocked_pages:
        level = "limited"
        first_blocked = next(
            (p.blocked_reason or p.partial_blocked_reason for p in pages
             if p.blocked_reason or p.partial_blocked_reason),
            None,
        )
        reason = first_blocked or "some_pages_unreachable"
    elif redirected_elsewhere:
        level = "limited"
        reason = "redirected_to_another_site"
    elif elements_seen < MIN_ELEMENTS_FOR_FULL:
        level = "limited"
        reason = "few_interactive_elements"
    elif discovery_capped:
        level = "limited"
        reason = "discovery_capped"
    else:
        level = "full"
        reason = None

    gate_steps: list[str] = []
    for p in pages:
        for step in p.entry_gate_steps:
            if step not in gate_steps:
                gate_steps.append(step)
    return {
        "level": level,
        "pages_audited": audited,
        "pages_attempted": attempted,
        "elements_seen": elements_seen,
        "blocked_reason": reason,
        "blocked_pages": blocked_pages,
        "final_url": root.final_url if root else None,
        "duplicate_pages": duplicate_pages,
        "discovery_capped": bool(discovery_capped),
        "queued_pages": int(queued_pages or 0),
        # True: audited logged in with the saved test account.
        # False: a test account was saved but login failed.
        # None: no test account involved in this scan.
        "authenticated": authenticated,
        "login_failed": bool(login_failed or credentials_unavailable),
        "credentials_unavailable": credentials_unavailable,
        "budget_exceeded": budget_exceeded,
        "entry_gate": {
            "detected": any(p.entry_gate_detected for p in pages),
            "passed": (
                True if any(p.entry_gate_passed for p in pages)
                and not gate_unpassed
                else False if gate_unpassed else None
            ),
            "steps": gate_steps,
        },
    }


def _registrable_host(url: str | None) -> str:
    """Naive registrable host (last two labels): www.example.com and
    example.com match; other.com -> example.com does not. Good enough
    for a disclosure flag; never used for a security decision."""
    if not url:
        return ""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    labels = [part for part in host.split(".") if part]
    return ".".join(labels[-2:]) if len(labels) >= 2 else host


_REASON_PLAIN = {
    "captcha_or_bot_check": "it showed our test browser a bot check / captcha",
    "sign_in_redirect": "it redirected our test browser to a sign-in page",
    "near_empty_page": "the page came back almost empty",
    "root_page_unreachable": "the page could not be loaded",
    "some_pages_unreachable": "some pages could not be loaded",
    "few_interactive_elements": "very few interactive elements were visible to check",
    "consent_wall": "it showed our test browser a consent/cookie wall it could not pass",
    "redirect_interstitial": "it stopped at a redirect page instead of the site itself",
    "redirected_to_another_site": "the address redirected our test browser to a different site than the one entered",
    "load_failed": "some pages could not be loaded",
    "entry_gate": (
        "it opened with an entry gate (a country/language/cookie "
        "choice) that our test browser could not pass, so the real "
        "pages behind it could not be checked"
    ),
    "discovery_capped": (
        "the scan stopped at its page limit with more linked pages "
        "still queued, so the rest of the site was not checked"
    ),
    "request_budget": "the browser request limit was reached before all checks finished",
    "credentials_unavailable": "the saved test account could not be read. Save it again to check private pages",
    "login_failed": (
        "the saved test account could not log in, so pages behind "
        "the login were not checked — only public pages were"
    ),
}


def _reason_plain(reason: str | None) -> str:
    if not reason:
        return "it blocked our test browser"
    if reason.startswith("http_"):
        return f"it answered our test browser with HTTP {reason[5:]}"
    return _REASON_PLAIN.get(reason, "it blocked our test browser")


def reason_plain(reason: str | None) -> str:
    """Public plain-language phrase for a coverage reason code."""
    return _reason_plain(reason)


def coverage_verdict_text(coverage: dict[str, Any] | None) -> str | None:
    """Plain-language coverage sentence, or None when coverage is full."""
    if not coverage:
        return None
    level = coverage.get("level")
    if level == "full":
        return None
    audited = int(coverage.get("pages_audited") or 0)
    attempted = int(coverage.get("pages_attempted") or 0)
    reason = _reason_plain(coverage.get("blocked_reason"))
    if level == "blocked":
        return (
            "We couldn't fully check this site — "
            f"{reason}, so only {audited} of {attempted} page(s) could "
            "be checked. Scores are withheld rather than guessed: a "
            "blocked page is not a perfect page. Try again later, or "
            "verify domain ownership and scan a page that allows "
            "automated testing."
        )
    if audited < attempted:
        return (
            "We couldn't fully check this site — "
            f"{reason}; only {audited} of {attempted} page(s) could be "
            "checked. Scores reflect only what we could see."
        )
    return (
        "We couldn't fully check this site — "
        f"{reason}. Scores reflect only what we could see."
    )
