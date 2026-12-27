"""Bounded, safe-by-default security checks (2026-12-26).

Bounded checks without becoming a pentest tool: the checks
a non-developer owner actually needs, passive only — security
headers, cookie flags, mixed content, secrets exposed in public
JavaScript. No exploitation, no credential attacks, no payloads.
Active probes (reflected markup) stay policy-gated to demo /
verified domains / Full Chaos in the Input Fuzzer. Two-account
IDOR checks need owner-provided test accounts and are not
faked here.

Secret scanning reports only the pattern kind and file path —
never the matched value.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from app.engine.runner import sanitize_url
from app.engine.schemas import (
    DESKTOP, Finding, FindingCategory, PersonaName, Severity)

_REQUIRED_HEADERS = (
    ("content-security-policy", "Content-Security-Policy"),
    ("x-content-type-options", "X-Content-Type-Options"),
    ("referrer-policy", "Referrer-Policy"),
)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("AWS access key id", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("private key block", re.compile(r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----")),
    ("generic API key assignment", re.compile(
        r"(?:api[_-]?key|secret[_-]?key|access[_-]?token)\s*[:=]\s*"
        r"['\"][A-Za-z0-9_\-]{20,}['\"]", re.IGNORECASE)),
    ("bearer token literal", re.compile(
        r"Bearer\s+[A-Za-z0-9_\-\.]{24,}")),
)


def _finding(title: str, severity: Severity, page_url: str,
             kind: str, evidence: dict[str, Any],
             repro: list[str]) -> Finding:
    return Finding(
        persona=PersonaName.SECURITY_AUDITOR,
        title=title,
        severity=severity,
        category=FindingCategory.SECURITY,
        viewport=DESKTOP.label,
        page_url=sanitize_url(page_url),
        selector=None,
        repro_steps=repro,
        evidence={"kind": kind, **evidence,
                  "standard": "OWASP ASVS / secure headers guidance",
                  "knowledge_pack": "security-headers-cookies"},
        verified_2_of_2=False,
    )


def security_findings(
    *,
    page_url: str,
    headers: dict[str, str] | None,
    set_cookies: list[str] | None,
    resource_urls: list[str] | None,
    script_texts: dict[str, str] | None = None,
) -> list[Finding]:
    """Passive findings from one page load. Pure and unit-testable."""
    findings: list[Finding] = []
    scheme = (urlsplit(page_url).scheme or "").lower()
    lowered = {k.lower(): v for k, v in (headers or {}).items()}

    missing = [label for key, label in _REQUIRED_HEADERS
               if key not in lowered]
    if scheme == "https" and "strict-transport-security" not in lowered:
        missing.append("Strict-Transport-Security")
    frame_protected = (
        "x-frame-options" in lowered
        or "frame-ancestors" in lowered.get("content-security-policy", ""))
    if not frame_protected:
        missing.append("X-Frame-Options / frame-ancestors")
    if missing:
        findings.append(_finding(
            "Missing security headers: " + ", ".join(missing),
            Severity.MEDIUM, page_url, "missing_security_headers",
            {"missing_headers": missing},
            [f"Open {sanitize_url(page_url)}",
             "Inspect the document response headers",
             "Observe the missing headers listed in the evidence"],
        ))

    for cookie in set_cookies or []:
        name = cookie.split("=", 1)[0].strip() or "cookie"
        low = cookie.lower()
        problems = []
        if "httponly" not in low:
            problems.append("no HttpOnly")
        if scheme == "https" and "secure" not in low:
            problems.append("no Secure")
        if "samesite" not in low:
            problems.append("no SameSite")
        if problems:
            findings.append(_finding(
                f"Cookie '{name}' missing flags ({', '.join(problems)})",
                Severity.MEDIUM, page_url, "cookie_flags",
                {"cookie_name": name, "problems": problems},
                [f"Open {sanitize_url(page_url)}",
                 "Inspect Set-Cookie response headers",
                 f"Observe cookie '{name}' without the listed flags"],
            ))

    if scheme == "https":
        mixed = [u for u in (resource_urls or [])
                 if u.lower().startswith("http://")]
        if mixed:
            findings.append(_finding(
                f"Mixed content: {len(mixed)} resource(s) loaded over "
                "plain HTTP on an HTTPS page",
                Severity.HIGH, page_url, "mixed_content",
                {"mixed_count": len(mixed),
                 "examples": [sanitize_url(u) for u in mixed[:3]]},
                [f"Open {sanitize_url(page_url)}",
                 "Watch network requests",
                 "Observe http:// subresources on the https page"],
            ))

    for path, text in (script_texts or {}).items():
        for label, pattern in _SECRET_PATTERNS:
            if pattern.search(text or ""):
                findings.append(_finding(
                    f"Possible exposed secret in public JavaScript "
                    f"({label}) at {path}",
                    Severity.CRITICAL, page_url, "exposed_secret",
                    {"pattern": label, "script_path": path,
                     "note": "value deliberately not recorded"},
                    [f"Open {sanitize_url(page_url)}",
                     f"Download the public script {path}",
                     f"Observe a {label} pattern in the source"],
                ))
                break
    return findings
