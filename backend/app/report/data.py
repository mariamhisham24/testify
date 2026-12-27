"""Report data assembly: one normalized dict for PDF/JSON/issues.

Two sources feed the same shape:

- a live ``ScanOutcome`` (benchmark, future worker), and
- persisted ``Scan`` + ``Bug`` rows (API downloads). Bug rows have no
  page_url/selector/evidence columns yet, so those facts are joined
  back from the ``bug_evidence`` trace entries written at persistence
  time, matched by (persona, title) in order. Score breakdown and
  load detail come from the ``outcome`` trace entry.

Everything leaving this module is sanitized for a customer artifact:
URLs lose query strings/fragments (tokens hide there), evidence keys
that look like secrets are dropped, and strings are length-capped.
Only Verified 2/2 findings enter ``findings``; vision suggestions, if
present in scan data, stay in their own ``unverified_suggestions``
list and are never merged in.
"""

from __future__ import annotations

from app.engine.scope import scope_rows
from app.report import i18n

import re
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit, urlunsplit

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
_SECRET_KEY_RE = re.compile(
    r"token|secret|password|passwd|cookie|authorization|api[_-]?key|session",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://[^\s\"'<>]+")
_MAX_STR = 600
_MAX_EVIDENCE_ITEMS = 24
# Internal retrieval metadata. Old scans stored these inside
# evidence (scores, matched terms, method, chunk internals); they
# are not customer evidence and must never reach a report, PDF,
# or JSON export. citation_chunk survives only as {title, source}
# — the human citation identity.
INTERNAL_RETRIEVAL_KEYS = frozenset({
    "citation_score", "vector_score", "keyword_score",
    "bm25_score", "hybrid_score", "matched_terms", "retrieval",
    "query_rewritten", "knowledge_pack", "embedding", "distance",
})


def sanitize_url(value: Any) -> str | None:
    if not value or not isinstance(value, str):
        return None
    parts = urlsplit(value.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return value.strip()[:_MAX_STR] if "://" not in value else None
    netloc = parts.hostname
    if parts.port:
        netloc = f"{netloc}:{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path or "/", "", ""))


def _sanitize_text(value: str) -> str:
    def repl(match: re.Match) -> str:
        return sanitize_url(match.group(0)) or "[url removed]"

    return _URL_RE.sub(repl, value)[:_MAX_STR]


def sanitize_evidence(value: Any, *, depth: int = 0,
                      max_depth: int = 3) -> Any:
    """Bounded, secret-free copy of an evidence structure."""
    if depth > max_depth:
        return "[truncated]"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in list(value.items())[:_MAX_EVIDENCE_ITEMS]:
            key = str(key)[:80]
            if key in INTERNAL_RETRIEVAL_KEYS:
                continue
            if key == "citation_chunk" and isinstance(item, dict):
                chunk = {
                    part: _sanitize_text(str(item[part]))[:200]
                    for part in ("title", "source") if item.get(part)
                }
                if chunk:
                    out[key] = chunk
                continue
            if _SECRET_KEY_RE.search(key):
                out[key] = "[redacted]"
                continue
            out[key] = sanitize_evidence(item, depth=depth + 1,
                                         max_depth=max_depth)
        return out
    if isinstance(value, (list, tuple)):
        return [sanitize_evidence(v, depth=depth + 1,
                                  max_depth=max_depth)
                for v in list(value)[:_MAX_EVIDENCE_ITEMS]]
    if isinstance(value, str):
        return _sanitize_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _sanitize_text(str(value))


def _finding_view(raw: dict[str, Any]) -> dict[str, Any]:
    evidence = sanitize_evidence(raw.get("evidence") or {})
    if not isinstance(evidence, dict):
        evidence = {"value": evidence}
    return {
        "id": raw.get("id"),
        "persona": str(raw.get("persona") or "unknown"),
        "title": _sanitize_text(str(raw.get("title") or "Untitled finding")),
        "title_ar": i18n.translate_finding_title(_sanitize_text(str(raw.get("title") or ""))),
        "category_ar": i18n.category_label("ar", raw.get("category") or "functional"),
        "severity": str(raw.get("severity") or "medium").lower(),
        "category": str(raw.get("category") or "functional"),
        "viewport": str(raw.get("viewport") or "1440px"),
        "page_url": sanitize_url(raw.get("page_url") or evidence.get("page_url")),
        "selector": (str(raw["selector"])[:300] if raw.get("selector") else None),
        "repro_steps": [_sanitize_text(str(s)) for s in (raw.get("repro_steps") or [])][:20],
        "evidence": evidence,
        "rag_citation": (_sanitize_text(str(raw["rag_citation"]))
                         if raw.get("rag_citation") else None),
        # standard | your_doc | template; stored in evidence/trace
        # JSON (no Bug column — create_all-only schema). Anything
        # else (older scans, junk) exports as None, never guessed.
        "citation_source": (
            raw.get("citation_source")
            if raw.get("citation_source")
            in ("standard", "your_doc", "template")
            else evidence.get("citation_source")
            if evidence.get("citation_source")
            in ("standard", "your_doc", "template")
            else None
        ),
        "fix_snippet": (str(raw["fix_snippet"])[:4000]
                        if raw.get("fix_snippet") else None),
        "screenshot_path": raw.get("screenshot_path"),
        "annotated_screenshot_path": raw.get("annotated_screenshot_path"),
        "verified_2_of_2": bool(raw.get("verified_2_of_2", True)),
        # Aggregation: one row per issue group; instances behind it.
        "instance_count": _instance_count(evidence),
        "instance_pages": [
            sanitize_url(u) for u in (evidence.get("pages") or [])
        ][:10],
    }


def _sort_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        findings,
        key=lambda f: (
            SEVERITY_ORDER.get(f["severity"], 5),
            f["persona"],
            f["title"].lower(),
        ),
    )


_FUNCTIONAL_CATEGORIES = frozenset(
    {"functional", "rtl", "network", "performance"})


def _instance_count(evidence: dict[str, Any]) -> int:
    try:
        return max(1, int(evidence.get("instance_count") or 1))
    except (TypeError, ValueError):
        return 1


def _counts(findings: list[dict[str, Any]]) -> dict[str, Any]:
    functional = [f for f in findings
                  if f["category"] in _FUNCTIONAL_CATEGORIES]
    ux = [f for f in findings
          if f["category"] not in _FUNCTIONAL_CATEGORIES]
    return {
        # total = verified issue GROUPS; instances = occurrences.
        "total": len(findings),
        "instances": sum(f.get("instance_count") or 1 for f in findings),
        "functional_groups": len(functional),
        "functional_instances": sum(
            f.get("instance_count") or 1 for f in functional),
        "ux_groups": len(ux),
        "ux_instances": sum(f.get("instance_count") or 1 for f in ux),
        "by_severity": dict(Counter(f["severity"] for f in findings)),
        "by_persona": dict(Counter(f["persona"] for f in findings)),
        "by_category": dict(Counter(f["category"] for f in findings)),
    }


def _persona_outcomes_view(raw: Any) -> list[dict[str, Any]]:
    # Per-persona outcome rows, sanitized; [] for older scans.
    out = []
    for item in (raw or [])[:10]:
        if not isinstance(item, dict) or not item.get("persona"):
            continue
        out.append({
            "persona": str(item["persona"])[:40],
            "ran": bool(item.get("ran", True)),
            "status": str(item.get("status") or "")[:20],
            "pages": [sanitize_url(u) for u in (item.get("pages") or [])][:6],
            "pages_count": item.get("pages_count"),
            "candidate_findings": item.get("candidate_findings"),
            "verified_findings": item.get("verified_findings"),
            "reason_ar": i18n.persona_reason_ar(_sanitize_text(str(item.get("reason") or ""))),
            "reason": (_sanitize_text(str(item["reason"]))
                       if item.get("reason") else None),
        })
    return out


def _load_view(load: dict[str, Any] | None, scan: Any = None) -> dict[str, Any] | None:
    if load:
        return {
            "verdict": load.get("verdict"),
            "verdict_ar": i18n.load_verdict_ar(load.get("verdict")),
            "breaking_point_vus": load.get("breaking_point_vus"),
            "crossed_threshold": load.get("crossed_threshold"),
            "p95_latency_ms": load.get(
                "peak_p95_ms", load.get("p95_ms", load.get("p95_latency_ms"))),
            "error_rate": load.get("overall_error_rate", load.get("error_rate")),
            "max_vus_tested": load.get("max_vus_tested") or max(
                (int(step.get("vus") or 0) for step in load.get("steps") or []
                 if isinstance(step, dict)),
                default=None,
            ),
            "steps": load.get("steps") or [],
        }
    if scan is not None and (
        getattr(scan, "breaking_point_vus", None) is not None
        or getattr(scan, "p95_latency_ms", None) is not None
    ):
        return {
            "verdict": None,
            "breaking_point_vus": scan.breaking_point_vus,
            "crossed_threshold": None,
            "p95_latency_ms": scan.p95_latency_ms,
            "error_rate": scan.error_rate,
            "max_vus_tested": None,
            "steps": [],
        }
    return None



def _coverage_view(coverage: Any) -> dict[str, Any] | None:
    """Normalized coverage dict, or None for pre-coverage scans."""
    if not isinstance(coverage, dict) or not coverage.get("level"):
        return None
    blocked_pages = []
    for entry in coverage.get("blocked_pages") or []:
        if isinstance(entry, dict):
            blocked_pages.append({
                "url": sanitize_url(entry.get("url")),
                "reason": str(entry.get("reason") or "")[:80] or None,
            })
    return {
        "level": str(coverage.get("level")),
        "pages_audited": coverage.get("pages_audited"),
        "pages_attempted": coverage.get("pages_attempted"),
        "elements_seen": coverage.get("elements_seen"),
        "blocked_reason": coverage.get("blocked_reason"),
        "blocked_pages": blocked_pages[:10],
        "final_url": sanitize_url(coverage.get("final_url")),
        "discovery_capped": bool(coverage.get("discovery_capped")),
        "queued_pages": coverage.get("queued_pages"),
        "entry_gate": coverage.get("entry_gate")
        if isinstance(coverage.get("entry_gate"), dict) else None,
    }


def _requirement_coverage_view(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or not raw.get("criteria"):
        return None
    criteria = []
    for item in (raw.get("criteria") or [])[:30]:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "not_tested")
        if status not in ("pass", "fail", "not_tested"):
            status = "not_tested"
        criteria.append({
            "id": _sanitize_text(str(item.get("id") or ""))[:16],
            "text": _sanitize_text(str(item.get("text") or ""))[:400],
            "kind": str(item.get("kind") or "functional")[:32],
            # Exact quote from the customer's PRD that this
            # criterion came from — stored at extraction, kept
            # through scan results and report data.
            "source_quote": _sanitize_text(
                str(item.get("source_quote") or ""))[:400],
            "status": status,
            "check": _sanitize_text(str(item.get("check") or ""))[:120]
                     or None,
            "evidence": _sanitize_text(
                str(item.get("evidence") or ""))[:400],
            "finding_title": (
                _sanitize_text(str(item["finding_title"]))[:300]
                if item.get("finding_title") else None),
        })
    if not criteria:
        return None
    counts = raw.get("counts") if isinstance(raw.get("counts"), dict) else {}
    extraction = raw.get("extraction") if isinstance(
        raw.get("extraction"), dict) else {}
    prd = raw.get("prd") if isinstance(raw.get("prd"), dict) else {}
    return {
        "criteria": criteria,
        "counts": {
            "pass": int(counts.get("pass") or 0),
            "fail": int(counts.get("fail") or 0),
            "not_tested": int(counts.get("not_tested") or 0),
        },
        "total": len(criteria),
        "extraction_method": str(extraction.get("method") or "")[:64],
        # Which document judged this site (metadata only).
        "prd": (
            {
                "title": (_sanitize_text(str(prd["title"]))[:255]
                          if prd.get("title") else None),
                "hostname": (str(prd["hostname"])[:255]
                             if prd.get("hostname") else None),
                "chars": prd.get("chars"),
                "source": prd.get("source")
                if prd.get("source") in ("per_scan", "saved_for_domain")
                else None,
            }
            if prd else None
        ),
    }


def _triage_view(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or not raw.get("records"):
        return None
    records = []
    for item in (raw.get("records") or [])[:50]:
        if not isinstance(item, dict):
            continue
        records.append({
            "finding_title": _sanitize_text(
                str(item.get("finding_title") or ""))[:300],
            "severity": str(item.get("severity") or "")[:16],
            "root_cause_hypothesis": _sanitize_text(
                str(item.get("root_cause_hypothesis") or ""))[:500],
            "user_impact_ar": i18n.user_impact_ar(str(item.get("user_impact") or "")),
            "user_impact": _sanitize_text(
                str(item.get("user_impact") or ""))[:500],
            "fix_guidance": _sanitize_text(
                str(item.get("fix_guidance") or ""))[:800],
            "confidence": item.get("confidence"),
            "method": str(item.get("method") or "")[:40],
        })
    if not records:
        return None
    return {"records": records,
            "severity_agreement": raw.get("severity_agreement")}

def report_from_outcome(
    outcome: Any,
    *,
    load_section: dict[str, Any] | None = None,
    unverified_suggestions: list[dict[str, Any]] | None = None,
    requirement_coverage: dict[str, Any] | None = None,
    triage: dict[str, Any] | None = None,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    """Normalize a live ScanOutcome (benchmark path)."""
    findings = _sort_findings([
        _finding_view(f.model_dump(mode="json"))
        for f in outcome.verified_findings
    ])
    coverage = getattr(outcome, "coverage", None)
    load = None
    if load_section:
        # The benchmark runs load separately. Reflect it in the combined
        # report without rewriting the browser-only scan's evidence.
        if isinstance(coverage, dict) and isinstance(coverage.get("mode_checks"), dict):
            checks = dict(coverage["mode_checks"])
            checks["load"] = ("stopped" if load_section.get("aborted") else "ran"
                              ) if load_section.get("total_requests") else "unknown"
            coverage = {**coverage, "mode_checks": checks}
        load = _load_view(load_section)
        # Benchmark load runs after the scan; fold its headline
        # numbers in so the cover tells the whole story.
        if load and outcome.breaking_point_vus is None:
            outcome_breaking = load.get("breaking_point_vus")
        else:
            outcome_breaking = outcome.breaking_point_vus
    else:
        load = _load_view(getattr(outcome, "load_result", None))
        outcome_breaking = outcome.breaking_point_vus
    if load is not None:
        if load.get("breaking_point_vus") is None:
            load["breaking_point_vus"] = outcome_breaking
        if load.get("p95_latency_ms") is None:
            load["p95_latency_ms"] = outcome.p95_latency_ms
        if load.get("error_rate") is None:
            load["error_rate"] = outcome.error_rate
    return {
        "scan_id": None,
        "target_url": sanitize_url(outcome.target_url),
        "mode": outcome.mode,
        "internal_test": getattr(outcome, "is_local_demo", False) is True,
        "status": outcome.status,
        "generated_at": (generated_at or datetime.now(timezone.utc)).isoformat(),
        "health_score": outcome.health_score,
        "clarity_score": outcome.clarity_score,
        "score_breakdown": sanitize_evidence(
            outcome.score_breakdown or {}, max_depth=6),
        "summary_verdict": outcome.summary_verdict,
        "coverage": _coverage_view(getattr(outcome, "coverage", None)),
        "pages_visited": [sanitize_url(u) for u in outcome.pages_visited],
        "duration_ms": outcome.duration_ms,
        "request_count": outcome.request_count,
        "candidates_found": outcome.candidates_found,
        "candidate_instances": getattr(
            outcome, "candidate_instances", None),
        "mode_checks": scope_rows(coverage),
        "persona_outcomes": _persona_outcomes_view(
            getattr(outcome, "persona_outcomes", None)),
        "discarded_count": len(outcome.discarded),
        "load": load,
        "findings": findings,
        "counts": _counts(findings),
        "unverified_suggestions": _suggestions_view(unverified_suggestions),
        "requirement_coverage": _requirement_coverage_view(
            requirement_coverage),
        "triage": _triage_view(triage),
    }


def _suggestions_view(
    suggestions: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    out = []
    for item in (suggestions or [])[:20]:
        if not isinstance(item, dict):
            continue
        out.append({
            "title": _sanitize_text(str(item.get("title") or "Vision suggestion")),
            "detail": _sanitize_text(str(item.get("detail") or item.get("description") or "")),
            "severity": str(
                item.get("severity") or item.get("severity_hint") or "info"
            ).lower(),
            "severity_hint": str(
                item.get("severity_hint") or item.get("severity") or "info"
            ).lower(),
            "screenshot": (
                str(item["screenshot"]).replace("\\", "/").rsplit("/", 1)[-1]
                if item.get("screenshot") else None
            ),
            "page_url": sanitize_url(item.get("page_url")),
            "source": "vision_llm_unverified",
            "verified": False,
        })
    return out


def report_from_scan(scan: Any) -> dict[str, Any]:
    """Normalize persisted Scan + Bug rows + trace (API path)."""
    trace = list(getattr(scan, "trace_logs", None) or [])
    evidence_by_key: dict[tuple[str, str], deque] = defaultdict(deque)
    outcome_entry: dict[str, Any] = {}
    requirement_coverage: dict[str, Any] | None = None
    triage: dict[str, Any] | None = None
    suggestions: list[dict[str, Any]] = []
    for entry in trace:
        if not isinstance(entry, dict):
            continue
        if entry.get("type") == "bug_evidence":
            evidence_by_key[(str(entry.get("persona")), str(entry.get("title")))].append(entry)
        elif entry.get("type") == "outcome":
            outcome_entry = entry
        elif entry.get("type") == "requirement_coverage":
            requirement_coverage = entry
        elif entry.get("type") == "triage":
            triage = entry
        elif entry.get("type") in ("vision", "unverified_suggestions"):
            raw = entry.get("unverified_suggestions") or entry.get("suggestions") or []
            if isinstance(raw, list):
                suggestions.extend(raw)

    findings = []
    for bug in getattr(scan, "bugs", []) or []:
        joined = {}
        queue = evidence_by_key.get((bug.persona, bug.title))
        if queue:
            joined = queue.popleft()
        findings.append(_finding_view({
            "id": bug.id,
            "persona": bug.persona,
            "title": bug.title,
            "severity": bug.severity,
            "category": bug.category,
            "viewport": bug.viewport,
            "page_url": joined.get("page_url"),
            "selector": joined.get("selector"),
            "repro_steps": bug.repro_steps or [],
            "evidence": joined.get("evidence") or {},
            "rag_citation": bug.rag_citation,
            "citation_source": joined.get("citation_source"),
            "fix_snippet": bug.fix_snippet,
            "screenshot_path": bug.screenshot_path,
            "annotated_screenshot_path": bug.annotated_screenshot_path,
            "verified_2_of_2": bug.verified_2_of_2,
        }))
    findings = _sort_findings([f for f in findings if f["verified_2_of_2"]])

    load = _load_view(outcome_entry.get("load_result"), scan=scan)
    generated = getattr(scan, "completed_at", None) or getattr(scan, "created_at", None)
    return {
        "scan_id": scan.id,
        "target_url": sanitize_url(scan.target_url),
        "mode": scan.mode,
        "internal_test": outcome_entry.get("is_local_demo") is True,
        "status": scan.status,
        "generated_at": (generated.isoformat() if generated
                         else datetime.now(timezone.utc).isoformat()),
        "health_score": scan.health_score,
        "clarity_score": scan.clarity_score,
        "score_breakdown": sanitize_evidence(
            outcome_entry.get("score_breakdown") or {}, max_depth=6),
        "summary_verdict": scan.summary_verdict,
        "coverage": _coverage_view(outcome_entry.get("coverage")),
        "pages_visited": [sanitize_url(u)
                          for u in outcome_entry.get("pages_visited") or []],
        "duration_ms": outcome_entry.get("duration_ms"),
        "request_count": outcome_entry.get("request_count"),
        "candidates_found": outcome_entry.get("candidates_found"),
        "candidate_instances": outcome_entry.get("candidate_instances"),
        "mode_checks": scope_rows(outcome_entry.get("coverage")),
        "persona_outcomes": _persona_outcomes_view(
            outcome_entry.get("persona_outcomes")),
        "discarded_count": outcome_entry.get("discarded_count"),
        "load": load,
        "findings": findings,
        "counts": _counts(findings),
        "unverified_suggestions": _suggestions_view(suggestions),
        # Per-scan PRD metadata (never the text); None for scans
        # created without one / before per-scan PRDs existed.
        "prd": (
            {
                "provided": True,
                "title": getattr(scan, "prd_title", None),
                "hostname": getattr(scan, "prd_hostname", None),
                "chars": len(getattr(scan, "prd_text")),
                "source": "per_scan",
            }
            if getattr(scan, "prd_text", None)
            else None
        ),
        "requirement_coverage": _requirement_coverage_view(
            requirement_coverage),
        "triage": _triage_view(triage),
    }
