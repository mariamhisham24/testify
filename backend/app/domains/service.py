"""Domain ownership verification via a well-known file.

Replaces the earlier unwired Antigravity router, which fetched
``http://<user-supplied-host>/...`` with no SSRF validation, no size
cap, weak hostname normalisation, and an undeclared dnspython
dependency. Rules here:

- Hostnames are strictly validated (IDNA labels, no IPs, no
  localhost/internal suffixes, no ports/credentials/paths).
- The verification fetch goes through the same SSRF guardrails as
  scan targets, re-validates every redirect hop, caps time (5s)
  and body size (4 KiB), and is HTTPS-only.
- DNS TXT is NOT checked yet (no dnspython dependency); the API
  returns the TXT value for future use and says plainly that the
  well-known file is the working method. Claiming a check we do not
  perform would be a lie in a security flow.
- Verify attempts are rate-limited per domain (in-process limiter;
  move to the DB/Redis with the worker queue before multi-instance).
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.models import Domain, User
from app.engine.guardrails import (
    GuardrailConfig,
    TargetValidationError,
    validate_redirect,
    validate_target_url,
)

logger = logging.getLogger(__name__)

MAX_DOMAINS_PER_USER = 25
VERIFY_MAX_BYTES = 4096
VERIFY_TIMEOUT_SECONDS = 5.0
VERIFY_MAX_REDIRECTS = 3
VERIFY_ATTEMPTS_PER_HOUR = 10
WELL_KNOWN_PATH = "/.well-known/testify-verify.txt"

_LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
_BLOCKED_SUFFIXES = (".local", ".internal", ".lan", ".home", ".corp", ".invalid", ".test")


def validate_hostname(raw: str) -> str:
    """Normalise + validate a domain the user claims to own.

    Accepts ``example.com`` or ``https://example.com``; rejects
    anything with a port, path, credentials, IP literal, or internal
    suffix. Returns the IDNA (punycode) hostname.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise HTTPException(status_code=422, detail="Hostname is required")
    value = raw.strip().lower()
    if "://" in value:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise HTTPException(status_code=422, detail="Enter a domain like example.com")
        if parts.port or parts.username or parts.password:
            raise HTTPException(status_code=422, detail="Enter the domain only, without port or credentials")
        if parts.path not in ("", "/") or parts.query or parts.fragment:
            raise HTTPException(status_code=422, detail="Enter the domain only, without a path")
        value = parts.hostname
    value = value.rstrip(".")
    if any(ch in value for ch in "/:@?#[]_ \t"):
        raise HTTPException(status_code=422, detail="Enter a domain like example.com")
    if value in ("localhost",) or value.endswith(_BLOCKED_SUFFIXES):
        raise HTTPException(
            status_code=422,
            detail="Local/internal hostnames cannot be verified. Full Chaos on the local demo does not need verification.",
        )
    try:
        ipaddress.ip_address(value)
    except ValueError:
        pass
    else:
        raise HTTPException(
            status_code=422,
            detail="IP addresses cannot be verified; enter the domain name you own",
        )
    labels = value.split(".")
    if len(labels) < 2:
        raise HTTPException(status_code=422, detail="Enter a full domain like example.com")
    try:
        ascii_labels = [label.encode("idna").decode("ascii") for label in labels]
    except (UnicodeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="That hostname is not valid") from exc
    if any(not _LABEL_RE.match(label) for label in ascii_labels):
        raise HTTPException(status_code=422, detail="That hostname is not valid")
    if ascii_labels[-1].isdigit():
        raise HTTPException(status_code=422, detail="That hostname is not valid")
    hostname = ".".join(ascii_labels)
    if len(hostname) > 253:
        raise HTTPException(status_code=422, detail="That hostname is too long")
    return hostname


def serialize_domain(domain: Domain) -> dict[str, Any]:
    """Owner-facing view, including how to prove ownership."""
    return {
        "id": domain.id,
        "hostname": domain.hostname,
        "is_verified": domain.is_verified,
        "verification_method": domain.verification_method,
        "verified_at": domain.verified_at.isoformat() if domain.verified_at else None,
        "created_at": domain.created_at.isoformat() if domain.created_at else None,
        "verification": {
            "method": "well_known",
            "well_known_url": f"https://{domain.hostname}{WELL_KNOWN_PATH}",
            "file_content": domain.verification_token,
            "dns_txt": {
                "name": domain.hostname,
                "value": domain.verification_token,
                "note": "DNS TXT verification is not checked yet; use the well-known file.",
            },
        },
    }


def create_domain(db: Session, user: User, raw_hostname: str) -> Domain:
    hostname = validate_hostname(raw_hostname)
    existing = (
        db.query(Domain)
        .filter(Domain.user_id == user.id, Domain.hostname == hostname)
        .first()
    )
    if existing is not None:
        return existing
    count = db.query(Domain).filter(Domain.user_id == user.id).count()
    if count >= MAX_DOMAINS_PER_USER:
        raise HTTPException(
            status_code=429,
            detail=f"Domain limit reached ({MAX_DOMAINS_PER_USER}). Remove an unused domain first.",
        )
    domain = Domain(
        user_id=user.id,
        hostname=hostname,
        verification_token=f"testify-verify={secrets.token_urlsafe(32)}",
        verification_method="well_known",
        is_verified=False,
    )
    db.add(domain)
    db.commit()
    db.refresh(domain)
    return domain


def get_own_domain(db: Session, user_id: str, domain_id: str) -> Domain:
    domain = (
        db.query(Domain)
        .filter(Domain.id == domain_id, Domain.user_id == user_id)
        .first()
    )
    if domain is None:
        raise HTTPException(status_code=404, detail="Domain not found")
    return domain


# In-process verify-attempt limiter: {domain_id: [timestamps]}.
# Single-instance only; replace with DB/Redis alongside the queue.
_attempts: dict[str, list[float]] = {}
_attempts_lock = threading.Lock()


def _check_verify_rate(domain_id: str, *, now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    with _attempts_lock:
        recent = [t for t in _attempts.get(domain_id, []) if now - t < 3600]
        if len(recent) >= VERIFY_ATTEMPTS_PER_HOUR:
            _attempts[domain_id] = recent
            raise HTTPException(
                status_code=429,
                detail="Too many verification attempts for this domain. Try again in an hour.",
            )
        recent.append(now)
        _attempts[domain_id] = recent


async def fetch_well_known(
    hostname: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Any = None,
    guardrail_config: GuardrailConfig | None = None,
) -> str | None:
    """Fetch the verification file, SSRF-guarded. None = not proven.

    Every hop (initial + redirects) is validated through guardrails
    before the request; body is capped; HTTPS only. Note the residual
    DNS TOCTOU window (validate-then-httpx-resolves) shared with the
    browser runner — egress proxy is the pre-launch defence.
    """
    guardrail_config = guardrail_config or GuardrailConfig()
    url = f"https://{hostname}{WELL_KNOWN_PATH}"
    try:
        current = await asyncio.to_thread(
            validate_target_url, url, config=guardrail_config, resolver=resolver
        )
    except TargetValidationError as exc:
        logger.info("domain verify blocked for %s: %s", hostname, exc.detail)
        return None

    timeout = httpx.Timeout(VERIFY_TIMEOUT_SECONDS)
    async with httpx.AsyncClient(
        timeout=timeout, follow_redirects=False, transport=transport
    ) as client:
        for _hop in range(VERIFY_MAX_REDIRECTS + 1):
            try:
                async with client.stream("GET", current.url) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location:
                            return None
                        try:
                            current = await asyncio.to_thread(
                                validate_redirect,
                                current,
                                location,
                                config=guardrail_config,
                                resolver=resolver,
                            )
                        except TargetValidationError as exc:
                            logger.info(
                                "domain verify redirect blocked for %s: %s",
                                hostname,
                                exc.detail,
                            )
                            return None
                        if urlsplit(current.url).scheme != "https":
                            return None  # never downgrade a proof fetch
                        continue
                    if response.status_code != 200:
                        return None
                    body = b""
                    async for chunk in response.aiter_bytes():
                        body += chunk
                        if len(body) > VERIFY_MAX_BYTES:
                            return None
                    return body.decode("utf-8", errors="ignore")
            except httpx.HTTPError:
                return None
    return None


def token_matches(body: str | None, token: str) -> bool:
    if not body:
        return False
    return any(line.strip() == token for line in body.splitlines()) or token in body


async def verify_domain(
    db: Session,
    user: User,
    domain_id: str,
    *,
    fetcher: Any = None,
) -> Domain:
    """Verify ownership via the well-known file. ``fetcher`` is
    injectable for tests: async (hostname) -> body str | None."""
    domain = get_own_domain(db, user.id, domain_id)
    if domain.is_verified:
        return domain
    _check_verify_rate(domain.id)
    fetch = fetcher or fetch_well_known
    body = await fetch(domain.hostname)
    if not token_matches(body, domain.verification_token):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Verification token not found at https://{domain.hostname}"
                f"{WELL_KNOWN_PATH}. Publish the exact file content shown "
                "for this domain, then try again."
            ),
        )
    domain.is_verified = True
    domain.verification_method = "well_known"
    domain.verified_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(domain)
    return domain
