"""Page-load runtime checks: console/page errors + failed assets.

These run in the orchestrator's per-page audit (and again in the
Verified 2/2 replay, which re-loads the page in a fresh context and
re-collects the same records), attributed to ``ux_auditor`` — the
orchestrator's audit component. No persona "discovered" them by
acting; claiming otherwise would be dishonest attribution.

False-positive discipline:

- Uncaught ``pageerror`` (a real JS exception) is MEDIUM/functional.
- ``console.error`` is LOW/functional, excluding "Failed to load
  resource" noise (the failed-asset check below owns that fact, with
  status codes) and a short benign list (ResizeObserver loop
  warnings are a browser quirk, not a site bug).
- Failed assets: same-origin only (a third-party tracker 404 is not
  the site owner's bug to fix in this report), resource types
  image/script/stylesheet/font/media, status >= 400 or a network
  failure, ``/favicon.ico`` excluded (its absence is ubiquitous and
  harmless). Aggregated into ONE finding per page-load audit with
  the asset list as evidence; dedupe folds repeats across
  pages/viewports into one scan-level finding.
- Titles are generic (message/asset detail lives in evidence) so
  the verifier signature is stable across replays even when an
  error message embeds ids or counts.
"""

from __future__ import annotations

import re
from typing import Any, Iterable
from urllib.parse import urlsplit

from app.engine.runner import sanitize_url
from app.engine.schemas import (
    Finding,
    FindingCategory,
    PersonaName,
    Severity,
    Viewport,
)

_ASSET_RESOURCE_TYPES = frozenset(
    {"image", "script", "stylesheet", "font", "media"})
_BENIGN_CONSOLE_RE = re.compile(
    r"ResizeObserver loop|Failed to load resource", re.IGNORECASE)
_MAX_MESSAGES = 5
_MAX_ASSETS = 10


def _record_field(record: Any, name: str) -> Any:
    if isinstance(record, dict):
        return record.get(name)
    return getattr(record, name, None)


def _dedupe_messages(messages: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for message in messages:
        text = " ".join(str(message or "").split())[:300]
        if not text:
            continue
        # Fold volatile bits (ids, numbers, urls) for dedupe only;
        # evidence keeps the first original wording.
        key = re.sub(r"https?://\S+", "<url>", text.lower())
        key = re.sub(r"\d+", "#", key)
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= _MAX_MESSAGES:
            break
    return out


def console_error_findings(
    console_records: Iterable[Any],
    *,
    page_url: str,
    viewport: Viewport,
) -> list[Finding]:
    """Uncaught page errors + console errors observed during load."""
    pageerrors: list[str] = []
    console_errors: list[str] = []
    for record in console_records or []:
        level = str(_record_field(record, "level") or "")
        text = str(_record_field(record, "text") or "")
        if level == "pageerror":
            pageerrors.append(text)
        elif level == "error" and not _BENIGN_CONSOLE_RE.search(text):
            console_errors.append(text)

    findings: list[Finding] = []
    clean_url = sanitize_url(page_url)
    pageerrors = _dedupe_messages(pageerrors)
    if pageerrors:
        findings.append(Finding(
            persona=PersonaName.UX_AUDITOR,
            title="Uncaught JavaScript error on page load",
            severity=Severity.MEDIUM,
            category=FindingCategory.FUNCTIONAL,
            viewport=viewport.label,
            page_url=clean_url,
            selector=None,
            repro_steps=[
                f"Open {clean_url} at {viewport.width}px viewport "
                "with the browser console open",
                "Observe an uncaught JavaScript exception during load",
            ],
            evidence={
                "kind": "uncaught_js_error",
                "page_url": clean_url,
                "messages": pageerrors,
                "detection": "pageerror captured during audit load, "
                             "replay-verified",
            },
        ))
    console_errors = _dedupe_messages(console_errors)
    if console_errors:
        findings.append(Finding(
            persona=PersonaName.UX_AUDITOR,
            title="Console error on page load",
            severity=Severity.LOW,
            category=FindingCategory.FUNCTIONAL,
            viewport=viewport.label,
            page_url=clean_url,
            selector=None,
            repro_steps=[
                f"Open {clean_url} at {viewport.width}px viewport "
                "with the browser console open",
                "Observe console.error output during load",
            ],
            evidence={
                "kind": "console_error",
                "page_url": clean_url,
                "messages": console_errors,
                "detection": "console.error captured during audit "
                             "load, replay-verified",
            },
        ))
    return findings


def failed_asset_findings(
    request_records: Iterable[Any],
    *,
    page_url: str,
    viewport: Viewport,
) -> list[Finding]:
    """Same-origin assets that answered 4xx/5xx or failed to load."""
    page_parts = urlsplit(page_url)
    assets: dict[str, dict[str, Any]] = {}
    for record in request_records or []:
        if _record_field(record, "blocked"):
            continue  # our guardrails/budget, not the site's failure
        resource_type = str(
            _record_field(record, "resource_type") or "").lower()
        if resource_type not in _ASSET_RESOURCE_TYPES:
            continue
        url = str(_record_field(record, "url") or "")
        parts = urlsplit(url)
        if parts.netloc.lower() != page_parts.netloc.lower():
            continue  # third-party asset: not this site's bug report
        path = parts.path or "/"
        if path.lower().endswith("/favicon.ico") or path.lower() == "/favicon.ico":
            continue
        status = _record_field(record, "status")
        failure = str(_record_field(record, "failure") or "")
        if failure.startswith("injected network fault"):
            continue  # flaky-network persona's doing, never the site's
        if not ((isinstance(status, int) and status >= 400) or failure):
            continue
        if path not in assets:
            assets[path] = {
                "path": path[:300],
                "status": status if isinstance(status, int) else None,
                "resource_type": resource_type,
                **({"failure": failure[:160]} if failure and not status else {}),
            }
    if not assets:
        return []

    asset_list = list(assets.values())[:_MAX_ASSETS]
    critical_types = {"script", "stylesheet"}
    severity = (
        Severity.MEDIUM
        if any(a["resource_type"] in critical_types for a in assets.values())
        else Severity.LOW
    )
    clean_url = sanitize_url(page_url)
    return [Finding(
        persona=PersonaName.UX_AUDITOR,
        title=f"{len(assets)} same-origin asset(s) failed to load "
              "(4xx/5xx or network failure)",
        severity=severity,
        category=FindingCategory.NETWORK,
        viewport=viewport.label,
        page_url=clean_url,
        selector=None,
        repro_steps=[
            f"Open {clean_url} at {viewport.width}px viewport with "
            "the browser network tab open",
            "Observe same-origin asset requests failing "
            "(see evidence for paths and status codes)",
        ],
        evidence={
            "kind": "failed_asset",
            "page_url": clean_url,
            "assets": asset_list,
            "total_failed": len(assets),
            "detection": "response/request-failure records during "
                         "audit load, replay-verified",
        },
    )]


def runtime_findings_from_handle(
    handle: Any,
    *,
    page_url: str,
    viewport: Viewport,
) -> list[Finding]:
    """Both runtime checks from a PageHandle (duck-typed for fakes)."""
    return [
        *console_error_findings(
            getattr(handle, "console", None) or [],
            page_url=page_url, viewport=viewport),
        *failed_asset_findings(
            getattr(handle, "requests", None) or [],
            page_url=page_url, viewport=viewport),
    ]
