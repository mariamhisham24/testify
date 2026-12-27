"""Ground truth for the Broken Store benchmark (demo-store/).

The 25 seeded bugs (1-10 original, 11-23 added 2026-12-26
persona-strengthening round, 24-25 added 2026-12-26 device-matrix /
font-scaling round), mapped from demo-store/public/index.html,
checkout.html and server.js. Bug 10 (load bottleneck) is Phase 5
scope and is marked out_of_scope: it must not count against Phase 4
recall, and claiming it now would be dishonest.

Matching is deliberately strict: a verified finding counts for a bug
only if the credited component matches AND every keyword in one of
the bug's keyword groups appears in the finding's title/selector/
evidence. Unmatched verified findings are reported as unmatched —
some may be genuine non-seeded issues (e.g. unlabeled search/coupon
fields), which a human judges from the printed titles; precision
here is "precision against the seeded set", stated as such.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from app.engine.schemas import Finding, PersonaName


@dataclass(frozen=True)
class GroundTruthBug:
    bug_id: int
    title: str
    page: str
    expected_personas: tuple[PersonaName, ...]
    # Each group is an AND of substrings; any one group matching counts.
    keyword_groups: tuple[tuple[str, ...], ...]
    in_scope: bool = True
    notes: str = ""


GROUND_TRUTH: tuple[GroundTruthBug, ...] = (
    GroundTruthBug(
        bug_id=1,
        title="Double-submit race: Place Order creates duplicate orders",
        page="/checkout",
        expected_personas=(PersonaName.DOUBLE_CLICKER,),
        keyword_groups=(("duplicate",), ("double-click", "duplicate")),
        notes="checkout.html #place-order-btn never disabled; POST /api/orders has no idempotency",
    ),
    GroundTruthBug(
        bug_id=2,
        title="Negative quantity accepted, produces negative total",
        page="/",
        expected_personas=(PersonaName.INPUT_FUZZER,),
        keyword_groups=(("negative",),),
        notes="index.html #qty-input has no min; syncCart multiplies raw value",
    ),
    GroundTruthBug(
        bug_id=3,
        title="Arabic RTL mobile horizontal overflow (480px card)",
        page="/",
        expected_personas=(PersonaName.RTL_BREAKER, PersonaName.UX_AUDITOR),
        keyword_groups=(("overflow",),),
        notes="html[dir=rtl] #rtl-overflow-card fixed 480px + nowrap; needs RTL toggle at mobile width",
    ),
    GroundTruthBug(
        bug_id=4,
        title="Dead Apply Coupon button (no handler)",
        page="/",
        expected_personas=(PersonaName.DOUBLE_CLICKER,),
        keyword_groups=(("dead control", "coupon"), ("dead", "apply-coupon")),
        notes="index.html #apply-coupon-btn has no event listener; requires observed click probe",
    ),
    GroundTruthBug(
        bug_id=5,
        title="Redundant duplicate Sign Up CTAs in one viewport",
        page="/",
        expected_personas=(PersonaName.UX_AUDITOR,),
        keyword_groups=(("duplicate cta", "sign up"),),
        notes="#signup-cta-1 in header + #signup-cta-2 in hero",
    ),
    GroundTruthBug(
        bug_id=6,
        title="Low-contrast hero copy below WCAG 4.5:1",
        page="/",
        expected_personas=(PersonaName.UX_AUDITOR,),
        keyword_groups=(("contrast",),),
        notes="#low-contrast-copy #c9cdd4 on #e5e7eb",
    ),
    GroundTruthBug(
        bug_id=7,
        title="Vague 'Click Here' button label",
        page="/",
        expected_personas=(PersonaName.UX_AUDITOR,),
        keyword_groups=(("vague", "click here"),),
        notes="#vague-cta-btn",
    ),
    GroundTruthBug(
        bug_id=8,
        title="Unhandled slow/failed network state in search (stuck 'Searching...')",
        page="/",
        expected_personas=(PersonaName.FLAKY_NETWORK,),
        keyword_groups=(
            ("stuck in loading",),
            ("unhandled error when network",),
            ("loading state after network",),
        ),
        notes="search fetch has no try/catch, timeout, or error UI; /api/search delay",
    ),
    GroundTruthBug(
        bug_id=9,
        title="Corrupted cart state after navigation ($NaN / undefined total)",
        page="/checkout",
        expected_personas=(PersonaName.IMPATIENT_NAV,),
        keyword_groups=(("corrupted",), ("blank screen",)),
        notes="checkout renderCart with cleared localStorage shows 'Cart state corrupted: $NaN'",
    ),
    GroundTruthBug(
        bug_id=11,
        title="Broken internal link: /returns-policy returns 404",
        page="/",
        expected_personas=(PersonaName.UX_AUDITOR,),
        keyword_groups=(("broken internal link",),),
        notes="footer link to a route the demo server does not have",
    ),
    GroundTruthBug(
        bug_id=12,
        title="Duplicate element id 'promo-badge'",
        page="/",
        expected_personas=(PersonaName.UX_AUDITOR,),
        keyword_groups=(("duplicate element id",),),
        notes="two spans share id=promo-badge",
    ),
    GroundTruthBug(
        bug_id=13,
        title="Heading order skips h1 -> h3",
        page="/",
        expected_personas=(PersonaName.UX_AUDITOR,),
        keyword_groups=(("heading order skips",),),
        notes="hero h1 followed by product h3 titles before any h2",
    ),
    GroundTruthBug(
        bug_id=14,
        title="Truncated promo text with no way to read it in full",
        page="/",
        expected_personas=(PersonaName.UX_AUDITOR,),
        keyword_groups=(("clipped", "truncated"), ("truncated",)),
        notes="#promo-strip fixed 150px overflow hidden nowrap, no title",
    ),
    GroundTruthBug(
        bug_id=15,
        title="Phone number in RTL without bidi isolation",
        page="/",
        expected_personas=(PersonaName.RTL_BREAKER,),
        keyword_groups=(("bidi isolation",),),
        notes="#support-phone inside RTL card, no dir=ltr/isolate",
    ),
    GroundTruthBug(
        bug_id=16,
        title="Search query reflected as raw HTML (markup injection)",
        page="/",
        expected_personas=(PersonaName.INPUT_FUZZER,),
        keyword_groups=(("reflected as raw html",),),
        notes="search status uses innerHTML with the raw query",
    ),
    GroundTruthBug(
        bug_id=17,
        title="Zero quantity accepted, produces $0 total",
        page="/",
        expected_personas=(PersonaName.INPUT_FUZZER,),
        keyword_groups=(("zero quantity",),),
        notes="qty 0 -> total $0, same missing validation as bug 2",
    ),
    GroundTruthBug(
        bug_id=18,
        title="Reviews loader crashes on HTTP 500 (abort is handled)",
        page="/",
        expected_personas=(PersonaName.FLAKY_NETWORK,),
        keyword_groups=(("http 500",),),
        notes="load-reviews handler rethrows non-TypeError, loading sticks",
    ),
    GroundTruthBug(
        bug_id=19,
        title="Keyboard focus trap on Member Perks button",
        page="/",
        expected_personas=(PersonaName.IMPATIENT_NAV,),
        keyword_groups=(("focus trap",),),
        notes="#focus-trap-btn preventDefault on Tab keydown",
    ),
    GroundTruthBug(
        bug_id=20,
        title="Enter in coupon field reloads page (implicit submit)",
        page="/",
        expected_personas=(PersonaName.DOUBLE_CLICKER,),
        keyword_groups=(("enter key", "reloads"),),
        notes="#coupon-form has no submit handler or submit control",
    ),
    GroundTruthBug(
        bug_id=21,
        title="Missing security headers (CSP, XCTO, Referrer-Policy, "
              "frame protection)",
        page="/",
        expected_personas=(PersonaName.SECURITY_AUDITOR,),
        keyword_groups=(("missing security headers",),),
        notes="server.js sets no security headers (seeded 2026-12-26)",
    ),
    GroundTruthBug(
        bug_id=22,
        title="Session cookie without HttpOnly/SameSite flags",
        page="/",
        expected_personas=(PersonaName.SECURITY_AUDITOR,),
        keyword_groups=(("cookie", "missing flags"),),
        notes="server.js Set-Cookie session=demo-session; Path=/ only",
    ),
    GroundTruthBug(
        bug_id=23,
        title="Fake API key exposed in public JavaScript",
        page="/public-config.js",
        expected_personas=(PersonaName.SECURITY_AUDITOR,),
        keyword_groups=(("exposed secret", "public javascript"),),
        notes="/public-config.js ships api_key literal (fake value)",
    ),
    GroundTruthBug(
        bug_id=24,
        title="Fixed 380px banner scrolls sideways at 360px device width",
        page="/",
        expected_personas=(PersonaName.UX_AUDITOR,),
        keyword_groups=(("device width", "sideways"),),
        notes="#device-promo-banner width:380px fits audited 390px "
              "mobile + 768/1280/1440, breaks only at 360px matrix width",
    ),
    GroundTruthBug(
        bug_id=25,
        title="Price-list label cut off at 200% text size (font scaling)",
        page="/",
        expected_personas=(PersonaName.UX_AUDITOR,),
        keyword_groups=(("200%", "text size"), ("font scaling",)),
        notes="#price-list-link font-size:1rem in height:44px "
              "overflow:hidden box; fits at 100%, cut off when the "
              "root font-size doubles",
    ),
    GroundTruthBug(
        bug_id=10,
        title="Load bottleneck: >5% errors past 10 concurrent heavy-catalog requests",
        page="/api/heavy-catalog",
        expected_personas=(),
        keyword_groups=(("load",), ("breaking point",)),
        in_scope=False,
        notes="Phase 5 load testing; out of scope for the Phase 4 benchmark gate",
    ),
)


@dataclass
class BugMatch:
    bug: GroundTruthBug
    finding: Finding | None

    @property
    def detected(self) -> bool:
        return self.finding is not None


def _finding_haystack(finding: Finding) -> str:
    return " ".join(
        [
            finding.title,
            finding.selector or "",
            finding.page_url or "",
            json.dumps(finding.evidence, ensure_ascii=False, default=str),
        ]
    ).lower()


def match_findings(
    findings: list[Finding],
) -> tuple[list[BugMatch], list[Finding]]:
    """Match verified findings to ground truth.

    Returns (per-bug matches for in-scope bugs, unmatched findings).
    Each finding can satisfy at most one bug (first match wins, in
    bug-id order) so one generic finding cannot inflate recall.
    """
    remaining = list(findings)
    matches: list[BugMatch] = []
    for bug in GROUND_TRUTH:
        if not bug.in_scope:
            continue
        matched: Finding | None = None
        for finding in remaining:
            if finding.persona not in bug.expected_personas:
                continue
            haystack = _finding_haystack(finding)
            if any(
                all(keyword.lower() in haystack for keyword in group)
                for group in bug.keyword_groups
            ):
                matched = finding
                break
        if matched is not None:
            remaining.remove(matched)
        matches.append(BugMatch(bug=bug, finding=matched))
    return matches, remaining


def recall_precision(
    matches: list[BugMatch], unmatched: list[Finding], total_verified: int
) -> tuple[float, float]:
    """(recall over in-scope seeded bugs, precision vs seeded set)."""
    detected = sum(1 for match in matches if match.detected)
    recall = detected / len(matches) if matches else 0.0
    precision = (detected / total_verified) if total_verified else 0.0
    return recall, precision


@dataclass(frozen=True)
class GenuineNonSeeded:
    """A real defect in the demo store that was not one of the 10
    seeded bugs. Labelled explicitly so precision can be reported
    both ways without silently inflating the headline number."""

    label: str
    expected_personas: tuple[PersonaName, ...]
    keyword_groups: tuple[tuple[str, ...], ...]
    notes: str = ""


GENUINE_NONSEEDED: tuple[GenuineNonSeeded, ...] = (
    GenuineNonSeeded(
        label="Arabic content rendered without dir=\"rtl\"",
        expected_personas=(PersonaName.RTL_BREAKER,),
        keyword_groups=(("arabic", "dir"), ("without dir",)),
        notes="index.html ships lang=en dir=ltr with Arabic toggle label "
              "content; confirmed genuine in the 2026-12-24 benchmark run",
    ),
    GenuineNonSeeded(
        label="Mobile tap targets below 40px (demo .btn padding 9px/10px, "
              "~35-37px tall)",
        expected_personas=(PersonaName.UX_AUDITOR,),
        keyword_groups=(("tap target",),),
        notes="index.html .btn padding 9px 16px and checkout.html .btn "
              "padding 10px 18px at 14px font render ~35-37px tall on "
              "mobile: genuinely below the 40px floor (WCAG 2.5.8 AA is "
              "24px, AAA/HIG 44px). Aggregated to one finding per scan "
              "by signature dedupe. Expected from the 2026-12-24 "
              "coverage/new-checks round; precision vs seeded drops by "
              "this one true positive, precision incl. genuine holds.",
    ),
)


def split_genuine_nonseeded(
    unmatched: list[Finding],
) -> tuple[list[tuple[GenuineNonSeeded, Finding]], list[Finding]]:
    """(labelled genuine non-seeded, remaining unmatched)."""
    genuine: list[tuple[GenuineNonSeeded, Finding]] = []
    remaining = list(unmatched)
    for entry in GENUINE_NONSEEDED:
        for finding in remaining:
            if finding.persona not in entry.expected_personas:
                continue
            haystack = _finding_haystack(finding)
            if any(
                all(keyword.lower() in haystack for keyword in group)
                for group in entry.keyword_groups
            ):
                genuine.append((entry, finding))
                remaining.remove(finding)
                break
    return genuine, remaining


def precision_report(
    matches: list[BugMatch], unmatched: list[Finding], total_verified: int
) -> dict:
    """Precision both ways: vs the seeded set (headline), and counting
    labelled genuine non-seeded findings as true positives."""
    detected = sum(1 for match in matches if match.detected)
    genuine, rest = split_genuine_nonseeded(unmatched)
    total = total_verified or 0
    return {
        "detected_seeded": detected,
        "genuine_nonseeded": len(genuine),
        "unmatched_unlabelled": len(rest),
        "total_verified": total,
        "precision_vs_seeded": (detected / total) if total else 0.0,
        "precision_incl_genuine": (
            (detected + len(genuine)) / total) if total else 0.0,
    }
