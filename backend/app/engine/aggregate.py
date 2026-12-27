"""Finding aggregation + honest verdict counts (precision pass).

A real scan (example-store.test, Safe Live) reported "20 verified bugs":
13 were the same low-contrast colour pair repeated across elements
and pages, 6 were header/footer nav labels. Counting instances as
bugs overstates and bloats the PDF to one section+screenshot each.

This module groups repeated instances of the *same* issue into one
finding before verification:

- ``low_contrast`` groups by (foreground, background, ratio,
  required ratio) — one broken colour token is one issue, however
  many elements/pages use it.
- Other static-audit kinds (missing alt, vague label, duplicate
  CTA, overflow, ...) group by kind + digit-folded title, so the
  same template issue across pages/viewports is one group.
- Persona/functional findings group only on the exact verifier
  signature: two different dead buttons are two bugs, never merged.

Verified 2/2 semantics: the group's representative (highest
severity, then first seen) is replayed; the group is verified iff
the representative reproduces. The representative keeps its
original title/selector through verification so its signature is
unchanged; ``finalize_group_titles`` appends the instance count
only after verification. Evidence carries ``instance_count``,
``pages``/``page_count`` and a capped ``instances`` list.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from app.engine.classify import normalize_text
from app.engine.schemas import Finding, FindingCategory, PersonaName, Severity
from app.engine.verifier import finding_signature

MAX_INSTANCES_LISTED = 12
MAX_PAGES_LISTED = 10

_SEVERITY_RANK = {
    Severity.CRITICAL: 0, Severity.HIGH: 1, Severity.MEDIUM: 2,
    Severity.LOW: 3, Severity.INFO: 4,
}

# Static-audit kinds where same kind + same (digit-folded) title is
# the same template issue repeated. dead_control is deliberately
# absent: it is a persona-proven functional bug per control.
_GROUPABLE_KINDS = frozenset({
    "duplicate_cta", "vague_label", "missing_alt", "unlabeled_field",
    "overflow", "missing_h1", "missing_meta_viewport",
    "small_tap_target", "console_error", "uncaught_js_error",
    "failed_asset", "duplicate_id", "heading_order",
    "truncated_text", "broken_link", "missing_security_headers",
    "cookie_flags", "device_matrix_sideways_scroll",
    "font_scaling_cut_off",
})

_FUNCTIONAL_CATEGORIES = frozenset({
    FindingCategory.FUNCTIONAL, FindingCategory.RTL,
    FindingCategory.NETWORK, FindingCategory.PERFORMANCE,
})


def _fold_title(title: str) -> str:
    return re.sub(r"\d+", "#", normalize_text(title))


def group_key(finding: Finding) -> tuple[Any, ...]:
    kind = finding.evidence.get("kind")
    if finding.persona is PersonaName.UX_AUDITOR and kind == "low_contrast":
        return (
            "low_contrast",
            str(finding.evidence.get("color") or ""),
            str(finding.evidence.get("background") or ""),
            finding.evidence.get("ratio"),
            finding.evidence.get("required"),
        )
    if finding.persona is PersonaName.UX_AUDITOR and kind in _GROUPABLE_KINDS:
        return (str(kind), _fold_title(finding.title))
    return ("signature", finding_signature(finding))


def _instance_of(finding: Finding) -> dict[str, Any]:
    instance: dict[str, Any] = {
        "page_url": finding.page_url
        or finding.evidence.get("page_url"),
        "selector": finding.selector,
        "viewport": finding.viewport,
    }
    snippet = (
        finding.evidence.get("text_snippet")
        or finding.evidence.get("label")
    )
    if snippet:
        instance["text"] = str(snippet)[:60]
    return instance


def aggregate_findings(findings: Iterable[Finding]) -> list[Finding]:
    """Collapse repeated instances into one representative finding
    per issue group, preserving first-occurrence group order.

    Every returned finding carries ``evidence.instance_count``
    (>= 1), ``evidence.pages`` (capped) and ``evidence.page_count``;
    groups with >1 instance also carry a capped ``instances`` list.
    """
    groups: dict[tuple[Any, ...], list[Finding]] = {}
    order: list[tuple[Any, ...]] = []
    for finding in findings:
        key = group_key(finding)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(finding)

    aggregated: list[Finding] = []
    for key in order:
        members = groups[key]
        # Representative: highest severity first (a mobile overflow
        # must not hide behind its desktop twin), then first seen.
        representative = min(
            enumerate(members),
            key=lambda pair: (_SEVERITY_RANK[pair[1].severity], pair[0]),
        )[1]
        pages: list[str] = []
        for member in members:
            page = member.page_url or member.evidence.get("page_url")
            if page and page not in pages:
                pages.append(str(page))
        evidence = dict(representative.evidence)
        evidence["instance_count"] = len(members)
        evidence["pages"] = pages[:MAX_PAGES_LISTED]
        evidence["page_count"] = len(pages)
        if len(members) > 1:
            evidence["instances"] = [
                _instance_of(m) for m in members[:MAX_INSTANCES_LISTED]
            ]
            if len(members) > MAX_INSTANCES_LISTED:
                evidence["instances_truncated"] = (
                    len(members) - MAX_INSTANCES_LISTED)
        aggregated.append(
            representative.model_copy(update={"evidence": evidence}))
    return aggregated


def instance_count_of(finding: Finding) -> int:
    try:
        return max(1, int(finding.evidence.get("instance_count") or 1))
    except (TypeError, ValueError):
        return 1


def finalize_group_titles(findings: Iterable[Finding]) -> list[Finding]:
    """Append instance/page counts to grouped titles.

    Called only AFTER verification: the title is part of the
    verifier signature, so renaming a candidate would make its own
    replay unmatchable. Single-instance findings keep their title.
    """
    out: list[Finding] = []
    for finding in findings:
        count = instance_count_of(finding)
        if count <= 1 or "instances on" in finding.title:
            out.append(finding)
            continue
        page_count = finding.evidence.get("page_count") or 1
        suffix = f" — {count} instances on {page_count} page(s)"
        title = (finding.title[: 255 - len(suffix)] + suffix)
        out.append(finding.model_copy(update={"title": title}))
    return out


def summarize_findings(findings: Iterable[Finding]) -> dict[str, int]:
    """Group/instance counts split functional vs UX/accessibility."""
    groups = list(findings)
    functional = [f for f in groups
                  if f.category in _FUNCTIONAL_CATEGORIES]
    ux = [f for f in groups if f.category not in _FUNCTIONAL_CATEGORIES]
    return {
        "groups": len(groups),
        "instances": sum(instance_count_of(f) for f in groups),
        "functional_groups": len(functional),
        "functional_instances": sum(
            instance_count_of(f) for f in functional),
        "ux_groups": len(ux),
        "ux_instances": sum(instance_count_of(f) for f in ux),
    }


HEALTH_SCOPE_LABEL = (
    "Health reflects functional checks on audited pages only.")


def build_summary_verdict(
    findings: Iterable[Finding],
    *,
    pages_visited: int,
    discarded: int,
    health_score: int,
    clarity_score: int,
) -> str:
    """Honest verdict: issue groups (instances), functional bugs
    distinguished from UX/accessibility issues, Health scoped.

    "20 verified bugs" for 13 repeats of one contrast pair + nav
    labels was the overstatement this replaces.
    """
    counts = summarize_findings(findings)
    verdict = (
        f"{counts['groups']} verified issue group(s) "
        f"({counts['instances']} instance(s)) across "
        f"{pages_visited} page(s): "
        f"{counts['functional_groups']} functional bug group(s) "
        f"({counts['functional_instances']} instance(s)), "
        f"{counts['ux_groups']} UX/accessibility issue group(s) "
        f"({counts['ux_instances']} instance(s)); "
        f"{discarded} candidate group(s) discarded by 2/2 "
        f"verification. Health {health_score}/100, "
        f"Clarity {clarity_score}/100. {HEALTH_SCOPE_LABEL}"
    )
    return verdict


# ---------------------------------------------------------------------------
# Per-persona outcomes: a persona that found nothing must say why.
# On the example-store scan all five personas were silent and the report
# never mentioned them — indistinguishable from "personas are
# broken". Reasons are derived only from what the run recorded
# (errors, debug trace, assigned-page flags, coverage), never
# invented after the fact.
# ---------------------------------------------------------------------------

def _debug_events(result: Any, event: str) -> list[dict[str, Any]]:
    return [d for d in (result.debug or [])
            if isinstance(d, dict) and d.get("event") == event]


def _zero_reason(
    result: Any,
    *,
    page_flags: list[dict[str, Any]],
    coverage: dict[str, Any] | None,
) -> str:
    persona = result.persona
    errors = [str(e).strip() for e in (result.errors or []) if str(e).strip()]
    for error in errors:
        if error.startswith("skipped:"):
            return error.removeprefix("skipped:").strip().capitalize()
    for error in errors:
        if error.startswith("note:"):
            return error.removeprefix("note:").strip().capitalize()
    restricted = [e for e in errors if e.startswith("restricted:")]
    if restricted:
        return restricted[0].removeprefix("restricted:").strip().capitalize()

    reason: str | None = None
    if persona is PersonaName.DOUBLE_CLICKER:
        candidates = _debug_events(result, "double_click_candidates")
        probes = _debug_events(result, "dead_probe_candidates")
        submit_seen = any(c.get("candidates") for c in candidates)
        probe_seen = any((p.get("candidate_count") or 0) > 0 for p in probes)
        exercised = len(_debug_events(result, "double_click_exercised"))
        probed = sum(
            1 for d in _debug_events(result, "dead_probe_candidate")
            if d.get("probed"))
        if not submit_seen and not probe_seen and (candidates or probes):
            reason = ("No submit controls or dead-control candidates "
                      "found on the audited pages")
        elif exercised or probed:
            reason = (f"Exercised {exercised} submit control(s) and "
                      f"probed {probed} control(s); no duplicate "
                      "submission or dead control observed")
        elif page_flags and not any(
                f.get("has_form") or f.get("has_submit")
                for f in page_flags):
            reason = "No forms or submit controls on the audited pages"
    elif persona is PersonaName.INPUT_FUZZER:
        if page_flags and not any(f.get("has_form") for f in page_flags):
            reason = "No forms found on the audited pages"
    elif persona is PersonaName.FLAKY_NETWORK:
        selections = _debug_events(result, "flaky_selection")
        if selections and not any(
                s.get("search_control") for s in selections):
            reason = ("No search control found; network-failure reload "
                      "produced no stuck or unhandled state")
        elif selections:
            reason = ("Search exercised under network failure; UI "
                      "recovered or showed an error state")
    elif persona is PersonaName.RTL_BREAKER:
        reason = ("RTL/language checks ran; no overflow or direction "
                  "failure reproduced")
    elif persona is PersonaName.IMPATIENT_NAV:
        reason = ("Rapid navigation exercised; no corrupted or blank "
                  "state reproduced")
    elif persona is PersonaName.UX_AUDITOR:
        reason = "Static UX/accessibility audit found no issues"

    if reason is None:
        if errors:
            reason = errors[0][:240]
        else:
            reason = "Ran and found no verified issues"

    level = (coverage or {}).get("level")
    if level in ("limited", "blocked"):
        blocked_reason = (coverage or {}).get("blocked_reason")
        suffix = (f" Coverage was {level}"
                  + (f" ({blocked_reason})" if blocked_reason else "")
                  + ", so pages behind the gate/login wall or beyond "
                    "the page limit were not exercised.")
        if "coverage" not in reason.lower():
            reason += suffix
    return reason


def _human_reason(text):
    t=str(text or "")
    if any(k in t for k in ("ERR_","Page.goto","Call log","persona error","http://","https://")):
        return "This check could not finish on this site (the page blocked or interrupted it)."
    return t[:240]

def build_persona_outcomes(
    persona_results: Iterable[Any],
    *,
    assigned_pages: dict[str, list[dict[str, Any]]] | None = None,
    verified_findings: Iterable[Finding] = (),
    coverage: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """One outcome row per component that was part of the scan.

    ``assigned_pages`` maps persona value -> page-flag dicts
    ({url, has_form, has_submit, has_search}) for the pages it was
    assigned. ``ran`` is False only for an explicit skip (entry-gate
    cap / timeout before any page); a persona that ran and found
    nothing gets status ``no_findings`` with a recorded reason.
    """
    assigned_pages = assigned_pages or {}
    verified = list(verified_findings)
    outcomes: list[dict[str, Any]] = []
    for result in persona_results:
        flags = assigned_pages.get(result.persona.value, [])
        pages = [str(f.get("url")) for f in flags if f.get("url")]
        errors = [str(e) for e in (result.errors or [])]
        skipped = any(e.startswith("skipped:") for e in errors) \
            and not result.findings
        verified_count = sum(
            1 for f in verified if f.persona is result.persona)
        if skipped:
            status = "skipped"
        elif verified_count or result.findings:
            status = "findings"
        elif errors and all(
                not e.startswith(("note:", "restricted:"))
                for e in errors):
            status = "error"
        else:
            status = "no_findings"
        reason = None
        if status != "findings":
            reason = _zero_reason(
                result, page_flags=flags, coverage=coverage)
        outcomes.append({
            "persona": result.persona.value,
            "ran": not skipped,
            "status": status,
            "pages": pages[:6],
            "pages_count": len(pages),
            "candidate_findings": len(result.findings or []),
            "verified_findings": verified_count,
            "reason": _human_reason(reason),
            "errors": errors[:3],
        })
    return outcomes
