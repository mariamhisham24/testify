"""Developer exports: Playwright scripts, GitHub issues, JSON.

Honesty rule for generated tests: the script reproduces the
*actions* Testify actually took (goto, viewport, click/fill on the
recorded selector) and marks the assertion as an explicit TODO with
the observed failure quoted. We do not fabricate an assertion we
never ran — a green-looking test that asserts nothing real is worse
than a skeleton that says where the human assertion goes.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit


def _clean_url(value: Any) -> str | None:
    """Strip query/fragment: tokens hide in query strings and an
    export is a file people paste into GitHub."""
    if not value:
        return None
    parts = urlsplit(str(value).strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return str(value)[:300]
    netloc = parts.hostname + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path or "/", "", ""))


def _ts(value: Any) -> str:
    """JSON string literal is a valid TS string literal."""
    return json.dumps(str(value), ensure_ascii=False)


def _viewport_size(finding: dict[str, Any]) -> tuple[int, int]:
    match = re.match(r"^(\d{3,4})px$", str(finding.get("viewport") or ""))
    width = int(match.group(1)) if match else 1440
    height = 844 if width <= 480 else 1024 if width <= 900 else 900
    return width, height


def playwright_script(
    finding: dict[str, Any], *, target_url: str | None = None
) -> str:
    page_url = _clean_url(finding.get("page_url") or target_url) or "about:blank"
    selector = finding.get("selector")
    persona = str(finding.get("persona") or "")
    evidence = finding.get("evidence") or {}
    width, height = _viewport_size(finding)
    title = str(finding.get("title") or "Verified finding")
    steps = finding.get("repro_steps") or []

    actions: list[str] = []
    if selector and persona == "double_clicker" and "dead" not in title.lower():
        actions.append(
            f"  // Rapid double-click, as the Double Clicker persona did.\n"
            f"  await page.locator({_ts(selector)}).dblclick();"
        )
    elif selector and persona == "input_fuzzer":
        payload = evidence.get("payload")
        if payload is not None:
            actions.append(
                f"  await page.locator({_ts(selector)}).fill({_ts(payload)});"
            )
        else:
            actions.append(
                f"  // TODO: fill {_ts(selector)} with the edge-case value\n"
                f"  // from the repro steps below, then submit if applicable."
            )
    elif selector and (
        "dead" in title.lower()
        or any("click" in str(s).lower() for s in steps)
    ):
        actions.append(f"  await page.locator({_ts(selector)}).click();")
    elif selector:
        actions.append(
            f"  const target = page.locator({_ts(selector)});\n"
            f"  await expect(target).toBeVisible();"
        )
    if not actions:
        actions.append(
            "  // TODO: reproduce the steps below — this finding had no\n"
            "  // single recorded selector to act on automatically."
        )

    steps_comment = "\n".join(
        f" *   {i}. {step}" for i, step in enumerate(steps, 1)
    ) or " *   (no repro steps recorded)"
    citation = finding.get("rag_citation")
    return f"""import {{ test, expect }} from '@playwright/test';

/**
 * Testify — Verified 2/2 finding reproduction
 * Finding: {title}
 * Persona: {persona} · Severity: {finding.get('severity')} · Viewport: {finding.get('viewport')}
 * Page: {page_url}
 * Selector: {selector or '(none recorded)'}
 *
 * Reproduction steps observed by Testify:
{steps_comment}
{(' * Standard: ' + str(citation)) if citation else ''}
 *
 * This skeleton performs the recorded actions. The assertion is a
 * marked TODO: replace it with the exact expectation for your app
 * (the observed failure is quoted in the TODO). Testify does not
 * invent assertions it never ran.
 */
test({_ts('Testify: ' + title[:120])}, async ({{ page }}) => {{
  await page.setViewportSize({{ width: {width}, height: {height} }});
  await page.goto({_ts(page_url)});
{chr(10).join(actions)}

  // TODO(assertion): this should NOT happen after the fix —
  // observed by Testify (verified 2/2): {title}
  // Example shapes (pick the real one for your app):
  //   await expect(page.locator('body')).not.toContainText('...');
  //   expect(orderCount).toBe(1);
  throw new Error('TODO: add the regression assertion for this finding');
}});
"""


def issue_labels(finding: dict[str, Any]) -> list[str]:
    labels = ["testify", "verified-2of2"]
    for key in ("severity", "persona", "category"):
        value = str(finding.get(key) or "").strip().lower().replace("_", "-")
        if value:
            labels.append(f"{key}:{value}")
    return labels


def _evidence_lines(finding: dict[str, Any]) -> list[str]:
    evidence = finding.get("evidence") or {}
    lines = []
    chunk = evidence.get("citation_chunk")
    if isinstance(chunk, dict) and (chunk.get("title")
                                    or chunk.get("source")):
        cited = " — ".join(
            str(chunk[k]) for k in ("source", "title") if chunk.get(k))
        lines.append(f"- `cited`: {cited}")
    for key, value in list(evidence.items())[:16]:
        if key in ("bbox", "bboxes", "page_url", "citation_chunk",
                   "citation_score", "citation_source",
                   "knowledge_pack", "matched_terms", "retrieval",
                   "vector_score", "keyword_score", "bm25_score",
                   "hybrid_score", "query_rewritten", "embedding",
                   "distance", "namespace", "user_id"):
            continue
        rendered = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
        lines.append(f"- `{key}`: {rendered[:300]}")
    return lines or ["- (no structured evidence recorded)"]


def github_issue_markdown(
    finding: dict[str, Any], *, target_url: str | None = None
) -> str:
    steps = finding.get("repro_steps") or []
    steps_md = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)) \
        or "1. (no repro steps recorded)"
    parts = [
        f"## {finding.get('title')}",
        "",
        f"- **Severity:** {finding.get('severity')} · "
        f"**Persona:** {finding.get('persona')} · "
        f"**Category:** {finding.get('category')}",
        f"- **Page:** {_clean_url(finding.get('page_url') or target_url) or '(unknown)'}",
        f"- **Viewport:** {finding.get('viewport')}",
        f"- **Selector:** `{finding.get('selector') or '(none recorded)'}`",
        "- **Verification:** reproduced 2/2 in fresh browser contexts (Testify)",
        f"- **Labels:** {', '.join('`' + label + '`' for label in issue_labels(finding))}",
        "",
        "### Steps to reproduce",
        steps_md,
        "",
        "### Evidence",
        *_evidence_lines(finding),
    ]
    if finding.get("rag_citation"):
        parts += ["", "### Standard / reference", str(finding["rag_citation"])]
    if finding.get("fix_snippet"):
        parts += [
            "", "### Suggested fix (guidance, adapt to your stack)",
            "```", str(finding["fix_snippet"]).strip(), "```",
        ]
    parts += [
        "",
        "### Regression test",
        "A Playwright reproduction skeleton is available from Testify "
        "(`GET /api/scans/{scan_id}/bugs/{bug_id}/playwright.ts`); "
        "its assertion is a marked TODO to complete for your app.",
        "",
        "_Generated by Testify — findings verified 2/2._",
    ]
    return "\n".join(parts) + "\n"


def combined_issues_markdown(report: dict[str, Any]) -> str:
    findings = report.get("findings") or []
    counts = report.get("counts") or {}
    def _score(value: Any) -> str:
        return "— (withheld)" if value is None else f"{value}/100"

    header = [
        f"# Testify report — {report.get('target_url') or 'target'}",
        "",
        f"- **Health score:** {_score(report.get('health_score'))} · "
        f"**Clarity score:** {_score(report.get('clarity_score'))}",
        f"- **Mode:** {report.get('mode')} · **Status:** {report.get('status')}",
        f"- **Verified issue groups:** "
        f"{counts.get('total', len(findings))} group(s), "
        f"{counts.get('instances', counts.get('total', len(findings)))} "
        f"instance(s) — {counts.get('functional_groups', 0)} functional, "
        f"{counts.get('ux_groups', 0)} UX/accessibility "
        f"(by severity: {counts.get('by_severity', {})})",
        "- Health reflects functional checks on audited pages only.",
    ]
    lang = "ar" if report.get("lang") == "ar" else "en"
    for check in report.get("mode_checks") or []:
        header.append(f"- **{check['label'][lang]}** — {check['reason'][lang]}")
    for outcome in report.get("persona_outcomes") or []:
        if not isinstance(outcome, dict):
            continue
        verified_n = outcome.get("verified_findings") or 0
        detail = (f"{verified_n} verified issue group(s)" if verified_n
                  else outcome.get("reason") or "no findings")
        header.append(
            f"- **Persona {outcome.get('persona')}:** "
            f"{outcome.get('pages_count') or 0} page(s); {detail}")
    coverage = report.get("coverage") or {}
    if coverage.get("level") in ("blocked", "limited"):
        header.append(
            f"- **Coverage:** {coverage.get('level')} — "
            f"{coverage.get('pages_audited')} of "
            f"{coverage.get('pages_attempted')} page(s) checked"
            + (f" (reason: {coverage.get('blocked_reason')})"
               if coverage.get("blocked_reason") else "")
            + ". Scores reflect only what could be seen; "
            "blocked coverage withholds scores entirely.")
    load = report.get("load")
    if load:
        header.append(
            f"- **Load:** breaking point {load.get('breaking_point_vus')} VU · "
            f"p95 {load.get('p95_latency_ms')}ms · "
            f"error rate {load.get('error_rate')}"
        )
        if load.get("verdict"):
            header.append(f"- **Load verdict:** {load['verdict']}")
    header += [
        "",
        "Every issue group below had its representative instance "
        "reproduced 2/2 in fresh browser contexts; repeated instances "
        "are grouped and listed in the evidence. "
        "Vision-LLM suggestions, if any, are listed separately at the "
        "end and are NOT verified.",
        "",
        "---",
        "",
    ]
    body: list[str] = []
    for finding in findings:
        body.append(github_issue_markdown(
            finding, target_url=report.get("target_url")))
        body.append("\n---\n")
    suggestions = report.get("unverified_suggestions") or []
    if suggestions:
        body.append("## Unverified AI suggestions (vision — not Verified 2/2)\n")
        for item in suggestions:
            body.append(f"- **{item.get('title')}** — {item.get('detail')}")
        body.append("")
    return "\n".join(header + body)


# Internal retrieval metadata that old scans stored inside
# evidence. It is not customer data: scores, matched terms and
# retrieval method must not leave in a JSON export, wherever in
# the structure they hide. citation_chunk keeps only its human
# identity ({title, source}).
_INTERNAL_RETRIEVAL_KEYS = frozenset({
    "citation_score", "vector_score", "keyword_score",
    "bm25_score", "hybrid_score", "matched_terms", "retrieval",
    "query_rewritten", "knowledge_pack", "embedding", "distance",
    "namespace", "user_id",
})


def strip_internal_retrieval(value: Any) -> Any:
    """Recursively drop internal retrieval metadata (old scans)."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key in _INTERNAL_RETRIEVAL_KEYS:
                continue
            if key == "citation_chunk" and isinstance(item, dict):
                chunk = {
                    part: str(item[part])[:200]
                    for part in ("title", "source") if item.get(part)
                }
                if chunk:
                    out[key] = chunk
                continue
            out[key] = strip_internal_retrieval(item)
        return out
    if isinstance(value, list):
        return [strip_internal_retrieval(item) for item in value]
    return value


def json_export(report: dict[str, Any]) -> dict[str, Any]:
    """Full scan outcome as JSON-safe dict (screenshot paths kept as
    file names only — server paths are not customer data, and
    internal retrieval metadata from old scans is stripped)."""
    exported = strip_internal_retrieval(
        json.loads(json.dumps(report, ensure_ascii=False, default=str)))
    for finding in exported.get("findings") or []:
        for key in ("screenshot_path", "annotated_screenshot_path"):
            value = finding.get(key)
            if value:
                finding[key] = str(value).replace("\\", "/").rsplit("/", 1)[-1]
    exported["export_format"] = "testify-scan-json-v1"
    return exported


_SARIF_LEVEL = {
    "critical": "error", "high": "error", "medium": "warning",
    "low": "note", "info": "note",
}


def sarif_export(report: dict[str, Any]) -> dict[str, Any]:
    """SARIF 2.1.0 for GitHub code scanning / CI consumers.

    One rule per finding kind, one result per Verified 2/2 issue
    group. The proof-of-concept framing: message carries repro
    steps; properties carry persona, severity, replay verdict.
    """
    rules: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []
    for finding in report.get("findings") or []:
        evidence = finding.get("evidence") or {}
        kind = str(evidence.get("kind") or finding.get("category")
                   or "finding")
        rule_id = f"testify/{kind}"
        if rule_id not in rules:
            rules[rule_id] = {
                "id": rule_id,
                "name": kind,
                "shortDescription": {"text": str(
                    finding.get("title") or kind)[:200]},
                "fullDescription": {"text": str(
                    evidence.get("standard")
                    or "Verified 2/2 by Testify replay.")[:400]},
                "properties": {
                    "tags": ["testify", str(finding.get("persona") or ""),
                             str(finding.get("category") or "")],
                },
            }
        steps = finding.get("repro_steps") or []
        message = str(finding.get("title") or kind)
        if steps:
            message += "\nProof of concept:\n" + "\n".join(
                f"{i}. {step}" for i, step in enumerate(steps, 1))
        results.append({
            "ruleId": rule_id,
            "level": _SARIF_LEVEL.get(
                str(finding.get("severity") or "medium").lower(),
                "warning"),
            "message": {"text": message[:2000]},
            "locations": [{
                "physicalLocation": {
                    "artifactLocation": {
                        "uri": _clean_url(finding.get("page_url"))
                        or str(report.get("target_url") or ""),
                    },
                },
            }],
            "properties": {
                "persona": finding.get("persona"),
                "severity": finding.get("severity"),
                "verified_2_of_2": bool(finding.get("verified_2_of_2")),
                "instance_count": finding.get("instance_count"),
                "citation_source": finding.get("citation_source"),
            },
        })
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {
                "name": "Testify",
                "informationUri": "https://testify.example",
                "rules": list(rules.values()),
            }},
            "results": results,
            "properties": {
                "health_score": report.get("health_score"),
                "clarity_score": report.get("clarity_score"),
                "coverage": report.get("coverage"),
            },
        }],
    }


def ci_summary(report: dict[str, Any], *,
               max_critical_high: int = 0,
               min_health: int | None = None) -> dict[str, Any]:
    """Headless/CI verdict: pass/fail against explicit thresholds.

    Blocked coverage never passes — a scan that could not audit
    the site is a failed gate, not a green build.
    """
    findings = report.get("findings") or []
    critical_high = sum(
        1 for f in findings
        if str(f.get("severity") or "").lower() in ("critical", "high"))
    coverage = report.get("coverage") or {}
    level = (coverage.get("level") if isinstance(coverage, dict)
             else str(coverage or ""))
    health = report.get("health_score")
    reasons: list[str] = []
    if level == "blocked":
        reasons.append("coverage blocked: site could not be audited")
    if critical_high > max_critical_high:
        reasons.append(
            f"{critical_high} critical/high issue group(s) exceed "
            f"threshold {max_critical_high}")
    if min_health is not None and (health is None or health < min_health):
        reasons.append(
            f"health score {health} below threshold {min_health}")
    req = report.get("requirement_coverage") or {}
    req_counts = req.get("counts") or {}
    if req_counts.get("fail"):
        reasons.append(
            f"{req_counts['fail']} requirement(s) failed verification")
    return {
        "format": "testify-ci-summary-v1",
        "passed": not reasons,
        "reasons": reasons,
        "health_score": health,
        "clarity_score": report.get("clarity_score"),
        "coverage_level": level or None,
        "verified_issue_groups": len(findings),
        "critical_high_groups": critical_high,
        "requirement_counts": req_counts or None,
        "thresholds": {
            "max_critical_high": max_critical_high,
            "min_health": min_health,
        },
    }
