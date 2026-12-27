"""SSRF guardrails and scan-mode policy for the QA engine.

Testify drives a real browser at a user-supplied URL, which makes it an
SSRF primitive if this module is wrong. Rules enforced here, before any
request is made:

- http/https only; no credentials in the URL; no obfuscated IP forms
  (``2130706433``, ``0x7f000001``, ``0177.0.0.1``, ``127.1``) that browsers
  and ``inet_aton`` would interpret as loopback.
- Standard ports only (80/443) for public targets.
- The hostname is resolved and *every* resolved address must be a global
  unicast IP. One private/loopback/link-local (incl. the cloud metadata
  address 169.254.169.254)/multicast/reserved/unspecified/CGNAT address in
  the answer rejects the whole target: a mixed answer is what DNS
  rebinding looks like. IPv4-mapped / 6to4 / Teredo IPv6 forms are
  unwrapped and their embedded IPv4 is checked too.
- The only local exception is the built-in Broken Store demo:
  ``allow_local_targets=True`` (server config, default False, never set
  from user input) permits ``localhost`` / ``127.0.0.1`` on any port, and
  only while they resolve to loopback. It never permits LAN addresses,
  and a public target may not redirect into a local one.
- Redirects are re-validated hop by hop (``validate_redirect_chain``).

DNS-rebinding / TOCTOU note: validating DNS here and letting the browser
resolve again later leaves a window where the second answer differs.
The Playwright runner (chunk 2) must therefore re-validate *every*
request the page makes (route interception: main frame, subresources,
XHR/fetch, websockets), block service workers, and treat this module as
the per-request check, not a one-time gate. Where an HTTP client allows
it (plain fetches outside the browser), pin the validated IP and send
the original Host/SNI. An egress proxy that refuses non-global
destinations is the defence-in-depth layer to add before public launch.

Error messages: ``str(exc)`` / ``exc.user_message`` are safe to return to
API clients and never contain resolved IPs or resolver detail. The
internal reason is on ``exc.detail`` for server logs only.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Iterable
from urllib.parse import urljoin, urlsplit, urlunsplit

from app.engine.schemas import PersonaName, ScanMode

logger = logging.getLogger(__name__)

MAX_URL_LENGTH = 2048
MAX_REDIRECT_HOPS = 10
STANDARD_PORTS = {"http": 80, "https": 443}
LOCAL_DEMO_HOSTNAMES = frozenset({"localhost", "127.0.0.1"})

# (hostname, port) -> iterable of IP strings. Injectable for tests.
Resolver = Callable[[str, int], Iterable[str]]


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------


class TargetValidationError(Exception):
    """Base class. ``user_message`` is client-safe; ``detail`` is log-only."""

    code = "target_invalid"
    user_message = "That target URL cannot be scanned."

    def __init__(self, detail: str = "", user_message: str | None = None) -> None:
        self.detail = detail
        if user_message:
            self.user_message = user_message
        super().__init__(self.user_message)


class InvalidTargetUrl(TargetValidationError):
    code = "target_url_invalid"
    user_message = "Enter a valid http(s) URL without embedded credentials."


class BlockedTarget(TargetValidationError):
    code = "target_blocked"
    user_message = (
        "That target points to a private or otherwise non-public address, "
        "so it cannot be scanned."
    )


class DnsResolutionError(TargetValidationError):
    code = "target_dns_failed"
    user_message = "We could not resolve that hostname. Check the URL and try again."


class PolicyViolation(TargetValidationError):
    code = "scan_policy_violation"
    user_message = "That action is not allowed for this scan mode."


# --------------------------------------------------------------------------
# Configuration (server-side only)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class GuardrailConfig:
    """Server configuration for target validation.

    ``allow_local_targets`` exists solely so the built-in Broken Store
    demo (localhost) can be scanned in development and in the public
    demo. It must come from server environment config, default False,
    be refused in production except for the demo deployment, and never
    be influenced by request data.
    """

    allow_local_targets: bool = False


@dataclass(frozen=True)
class ValidatedTarget:
    url: str  # normalized: fragment removed, path defaults to "/"
    scheme: str
    hostname: str  # lower-case, IDNA/punycode for DNS names
    port: int  # effective port
    resolved_ips: tuple[str, ...]
    is_local_demo: bool = False


def _default_resolver(hostname: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(hostname, port, proto=socket.IPPROTO_TCP)
    # sockaddr[0] is the IP for both AF_INET and AF_INET6.
    return sorted({info[4][0] for info in infos})


# --------------------------------------------------------------------------
# Hostname / IP helpers
# --------------------------------------------------------------------------

_NUMERIC_LABEL = re.compile(r"^(0[xX][0-9a-fA-F]+|\d+)$")


def _is_obfuscated_ip(hostname: str) -> bool:
    """True for numeric host forms browsers parse as IPs but that are not
    canonical dotted-quad IPv4: single integers, hex, octal-looking or
    short forms (``127.1``), and dotted quads with leading zeros."""
    labels = hostname.split(".")
    if not all(_NUMERIC_LABEL.match(label) for label in labels):
        return False
    if len(labels) != 4:
        return True
    for label in labels:
        if label.lower().startswith("0x"):
            return True
        if len(label) > 1 and label.startswith("0"):
            return True  # leading zero: octal in inet_aton semantics
        if int(label) > 255:
            return True
    return False


def _normalize_hostname(raw: str) -> str:
    hostname = raw.strip().rstrip(".").lower()
    if not hostname or len(hostname) > 253:
        raise InvalidTargetUrl(detail=f"hostname length invalid: {raw!r}")
    # IP literals pass through (canonical form checked by caller).
    try:
        return str(ipaddress.ip_address(hostname))
    except ValueError:
        pass
    if _is_obfuscated_ip(hostname):
        raise BlockedTarget(detail=f"obfuscated IP hostname: {hostname!r}")
    if "_" in hostname or "%" in hostname:
        # "%6cocalhost" is percent-decoded to "localhost" by browsers;
        # never let an encoded host reach the resolver as a different name.
        raise InvalidTargetUrl(detail=f"underscore/percent in hostname: {hostname!r}")
    labels = hostname.split(".")
    for label in labels:
        if not label or len(label) > 63 or label.startswith("-") or label.endswith("-"):
            raise InvalidTargetUrl(detail=f"bad DNS label in {hostname!r}")
    try:
        ascii_hostname = hostname.encode("idna").decode("ascii")
    except (UnicodeError, ValueError) as exc:
        raise InvalidTargetUrl(detail=f"IDNA encoding failed for {hostname!r}") from exc
    if not re.fullmatch(r"[a-z0-9.-]+", ascii_hostname):
        raise InvalidTargetUrl(detail=f"illegal characters in hostname: {hostname!r}")
    return ascii_hostname


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    embedded: list[ipaddress.IPv4Address] = []
    if ip.ipv4_mapped is not None:
        embedded.append(ip.ipv4_mapped)
    if ip.sixtofour is not None:
        embedded.append(ip.sixtofour)
    if ip.teredo is not None:
        embedded.extend(ip.teredo)  # (server, client)
    return embedded


def _ip_block_reason(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str | None:
    """None if the address is a global unicast IP we may connect to."""
    candidates: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [ip]
    if isinstance(ip, ipaddress.IPv6Address):
        candidates.extend(_embedded_ipv4(ip))
    for candidate in candidates:
        if candidate.is_unspecified:
            return "unspecified address"
        if candidate.is_loopback:
            return "loopback address"
        if candidate.is_link_local:
            return "link-local address"
        if candidate.is_multicast:
            return "multicast address"
        if candidate.is_reserved:
            return "reserved address"
        if candidate.is_private:
            return "private address"
        if not candidate.is_global:
            # Covers CGNAT 100.64.0.0/10 and other special registries
            # that are neither private nor globally routable.
            return "non-global address"
    return None


# --------------------------------------------------------------------------
# Target validation
# --------------------------------------------------------------------------


def validate_target_url(
    url: str,
    *,
    config: GuardrailConfig | None = None,
    resolver: Resolver | None = None,
) -> ValidatedTarget:
    """Validate a scan target. Raises a TargetValidationError subclass.

    Must be called for the initial URL and again for every redirect hop
    and (in the runner) every subresource request host.
    """
    config = config or GuardrailConfig()
    resolve = resolver or _default_resolver

    if not isinstance(url, str) or not url.strip():
        raise InvalidTargetUrl(detail="empty URL")
    url = url.strip()
    if len(url) > MAX_URL_LENGTH:
        raise InvalidTargetUrl(detail="URL too long")
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in url) or "\\" in url:
        raise InvalidTargetUrl(detail="URL contains whitespace/control/backslash")

    try:
        parts = urlsplit(url)
        raw_hostname = parts.hostname
    except ValueError as exc:  # e.g. malformed IPv6 literal
        raise InvalidTargetUrl(detail=f"unparseable URL: {exc}") from exc
    scheme = parts.scheme.lower()
    if scheme not in STANDARD_PORTS:
        raise InvalidTargetUrl(detail=f"scheme not allowed: {scheme!r}")
    if not parts.netloc or not raw_hostname:
        raise InvalidTargetUrl(detail="URL has no hostname")
    if parts.username or parts.password or "@" in parts.netloc:
        raise InvalidTargetUrl(detail="URL contains credentials")
    try:
        explicit_port = parts.port
    except ValueError as exc:
        raise InvalidTargetUrl(detail=f"invalid port: {exc}") from exc
    if explicit_port is not None and not (1 <= explicit_port <= 65535):
        raise InvalidTargetUrl(detail=f"port out of range: {explicit_port}")

    hostname = _normalize_hostname(raw_hostname)
    is_local_name = hostname in LOCAL_DEMO_HOSTNAMES
    local_demo = bool(config.allow_local_targets and is_local_name)

    if is_local_name and not config.allow_local_targets:
        raise BlockedTarget(detail=f"local hostname without demo exception: {hostname}")

    port = explicit_port or STANDARD_PORTS[scheme]
    if explicit_port is not None and explicit_port != STANDARD_PORTS[scheme] and not local_demo:
        raise BlockedTarget(
            detail=f"non-standard port {explicit_port} for {scheme} on {hostname}",
            user_message=(
                "Only standard web ports (80 for http, 443 for https) can be scanned."
            ),
        )

    # Resolve. IP literals need no DNS.
    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        resolved = [str(literal_ip)]
    else:
        try:
            resolved = sorted({str(ipaddress.ip_address(ip)) for ip in resolve(hostname, port)})
        except TargetValidationError:
            raise
        except Exception as exc:  # DNS failure, bad resolver output, timeout...
            raise DnsResolutionError(detail=f"resolution failed for {hostname}: {exc!r}") from exc
        if not resolved:
            raise DnsResolutionError(detail=f"no addresses for {hostname}")

    for ip_str in resolved:
        ip = ipaddress.ip_address(ip_str)
        if local_demo:
            # The demo exception is loopback-only, even if local DNS has
            # been tampered with to point localhost elsewhere.
            unwrapped = _embedded_ipv4(ip) if isinstance(ip, ipaddress.IPv6Address) else []
            if not (ip.is_loopback or any(e.is_loopback for e in unwrapped)):
                raise BlockedTarget(
                    detail=f"local demo host {hostname} resolved to non-loopback {ip_str}"
                )
            continue
        reason = _ip_block_reason(ip)
        if reason is not None:
            logger.warning(
                "Blocked scan target host=%s ip=%s reason=%s", hostname, ip_str, reason
            )
            raise BlockedTarget(detail=f"{hostname} resolves to {reason} {ip_str}")

    netloc = f"[{hostname}]" if ":" in hostname else hostname
    if explicit_port is not None:
        netloc = f"{netloc}:{explicit_port}"
    normalized = urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))
    return ValidatedTarget(
        url=normalized,
        scheme=scheme,
        hostname=hostname,
        port=port,
        resolved_ips=tuple(resolved),
        is_local_demo=local_demo,
    )


def validate_redirect(
    current: ValidatedTarget,
    location: str,
    *,
    config: GuardrailConfig | None = None,
    resolver: Resolver | None = None,
) -> ValidatedTarget:
    """Validate one redirect hop from an already-validated target.

    A public target may never redirect the scanner into the local demo
    exception, even when that exception is enabled server-side.
    """
    next_url = urljoin(current.url, location)
    target = validate_target_url(next_url, config=config, resolver=resolver)
    if target.is_local_demo and not current.is_local_demo:
        raise BlockedTarget(
            detail=f"public target {current.hostname} redirected to local {target.hostname}"
        )
    return target


def validate_redirect_chain(
    urls: Iterable[str],
    *,
    config: GuardrailConfig | None = None,
    resolver: Resolver | None = None,
) -> list[ValidatedTarget]:
    """Validate a full redirect chain (initial URL first), hop by hop."""
    chain = list(urls)
    if not chain:
        raise InvalidTargetUrl(detail="empty redirect chain")
    if len(chain) > MAX_REDIRECT_HOPS + 1:
        raise BlockedTarget(
            detail=f"redirect chain too long: {len(chain)}",
            user_message="That site redirected too many times to scan safely.",
        )
    validated = [validate_target_url(chain[0], config=config, resolver=resolver)]
    for next_url in chain[1:]:
        validated.append(
            validate_redirect(validated[-1], next_url, config=config, resolver=resolver)
        )
    return validated


# --------------------------------------------------------------------------
# Safe Live vs Full Chaos policy
# --------------------------------------------------------------------------


class ScanAction(str, Enum):
    NAVIGATE = "navigate"
    CLICK_NAVIGATION = "click_navigation"
    CLICK_CTA = "click_cta"
    TYPE_INPUT = "type_input"  # typing without submitting
    SUBMIT_FORM = "submit_form"
    INPUT_FUZZ_SUBMIT = "input_fuzz_submit"
    DOUBLE_CLICK_SUBMIT = "double_click_submit"
    CHECKOUT_CLICK = "checkout_click"
    COMPLETE_REAL_PAYMENT = "complete_real_payment"
    NETWORK_THROTTLING = "network_throttling"
    RAPID_NAVIGATION = "rapid_navigation"
    LOAD_TEST = "load_test"
    DESTRUCTIVE_ACTION = "destructive_action"  # delete, cancel, revoke...


# Never allowed in any mode: Testify proves a checkout can be double-
# submitted, it does not spend a customer's (or a stranger's) money.
_ALWAYS_FORBIDDEN = frozenset({ScanAction.COMPLETE_REAL_PAYMENT})

_SAFE_LIVE_PUBLIC_ACTIONS = frozenset(
    {
        ScanAction.NAVIGATE,
        ScanAction.CLICK_NAVIGATION,
        ScanAction.CLICK_CTA,
        ScanAction.TYPE_INPUT,
        ScanAction.NETWORK_THROTTLING,
        ScanAction.RAPID_NAVIGATION,
    }
)

# On our own Broken Store demo, Safe Live may exercise submit paths:
# the data is fake and the bugs (double-submit etc.) live there.
_SAFE_LIVE_DEMO_EXTRA = frozenset(
    {
        ScanAction.SUBMIT_FORM,
        ScanAction.INPUT_FUZZ_SUBMIT,
        ScanAction.DOUBLE_CLICK_SUBMIT,
        ScanAction.CHECKOUT_CLICK,
    }
)


@dataclass(frozen=True)
class ModePolicy:
    mode: ScanMode
    allowed_personas: frozenset[PersonaName]
    # Personas that run, but only within allowed_actions (e.g. the
    # Double Clicker double-clicks CTAs, never a payment button).
    restricted_personas: frozenset[PersonaName]
    allowed_actions: frozenset[ScanAction]
    requires_verified_domain: bool
    max_requests_per_scan: int
    notes: str = field(default="")

    @property
    def forbidden_actions(self) -> frozenset[ScanAction]:
        return frozenset(ScanAction) - self.allowed_actions

    def assert_action_allowed(self, action: ScanAction) -> None:
        if action in _ALWAYS_FORBIDDEN or action not in self.allowed_actions:
            raise PolicyViolation(
                detail=f"action {action.value} not allowed in mode {self.mode.value}"
            )

    def assert_persona_allowed(self, persona: PersonaName) -> None:
        if persona not in self.allowed_personas:
            raise PolicyViolation(
                detail=f"persona {persona.value} not allowed in mode {self.mode.value}"
            )


def policy_for_mode(
    mode: ScanMode,
    *,
    domain_verified: bool = False,
    is_local_demo: bool = False,
) -> ModePolicy:
    """Policy for a scan. ``domain_verified`` and ``is_local_demo`` are
    server-derived facts (domain table / validated target), never client
    input. Full Chaos requires a verified domain, except on our own
    local Broken Store demo.
    """
    all_personas = frozenset(PersonaName)

    if mode is ScanMode.SAFE_LIVE:
        actions = _SAFE_LIVE_PUBLIC_ACTIONS
        if is_local_demo:
            actions = actions | _SAFE_LIVE_DEMO_EXTRA
        return ModePolicy(
            mode=mode,
            allowed_personas=all_personas,
            restricted_personas=frozenset(
                {PersonaName.DOUBLE_CLICKER, PersonaName.INPUT_FUZZER}
            ),
            allowed_actions=actions,
            requires_verified_domain=False,
            max_requests_per_scan=20000,
            notes=(
                "Read-safe checks for live sites: no form submission, "
                "checkout/payment clicks, destructive actions or load "
                "testing against non-demo targets."
            ),
        )

    if mode is ScanMode.FULL_CHAOS:
        if not domain_verified and not is_local_demo:
            raise PolicyViolation(
                detail="full_chaos requested for unverified domain",
                user_message=(
                    "Full Chaos is only available for domains you have "
                    "verified ownership of. Verify the domain or run Safe Live."
                ),
            )
        return ModePolicy(
            mode=mode,
            allowed_personas=all_personas,
            restricted_personas=frozenset(),
            allowed_actions=frozenset(ScanAction) - _ALWAYS_FORBIDDEN,
            requires_verified_domain=True,
            max_requests_per_scan=40000,
            notes=(
                "Aggressive fuzzing, rapid state mutation and load "
                "testing; verified domains (or the local demo) only."
            ),
        )

    raise PolicyViolation(detail=f"unknown scan mode: {mode!r}")
