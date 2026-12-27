"""SSRF guardrail + scan-mode policy tests.

No real DNS: every resolution goes through a fake resolver, so these
tests are deterministic and safe to run in CI.
"""

import pytest

from app.engine.guardrails import (
    BlockedTarget,
    DnsResolutionError,
    GuardrailConfig,
    InvalidTargetUrl,
    PolicyViolation,
    ScanAction,
    TargetValidationError,
    policy_for_mode,
    validate_redirect,
    validate_redirect_chain,
    validate_target_url,
)
from app.engine.schemas import PersonaName, ScanMode

PUBLIC_IP = "93.184.216.34"  # example.com's well-known public address
ALLOW_LOCAL = GuardrailConfig(allow_local_targets=True)


def resolver_for(mapping):
    def resolve(hostname, port):
        return mapping.get(hostname, [PUBLIC_IP])

    return resolve


PUBLIC = resolver_for({})


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_public_https_target_is_allowed():
    target = validate_target_url("https://example.com/pricing?x=1#frag", resolver=PUBLIC)
    assert target.hostname == "example.com"
    assert target.port == 443
    assert target.resolved_ips == (PUBLIC_IP,)
    assert target.is_local_demo is False
    assert target.url == "https://example.com/pricing?x=1"  # fragment dropped


def test_public_ipv6_target_is_allowed():
    target = validate_target_url(
        "https://[2606:4700:4700::1111]/", resolver=PUBLIC
    )
    assert target.hostname == "2606:4700:4700::1111"


def test_explicit_standard_port_is_allowed():
    target = validate_target_url("https://example.com:443/", resolver=PUBLIC)
    assert target.port == 443


# ---------------------------------------------------------------------------
# Private / non-global destinations
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ip",
    [
        "10.0.0.5",  # RFC1918
        "172.16.4.2",  # RFC1918
        "192.168.1.10",  # RFC1918 / home LAN
        "169.254.169.254",  # cloud metadata (link-local)
        "127.0.0.1",  # loopback
        "0.0.0.0",  # unspecified
        "100.64.0.1",  # CGNAT shared address space
        "224.0.0.1",  # multicast
        "::1",  # IPv6 loopback
        "fe80::1",  # IPv6 link-local
        "fd00::1",  # IPv6 unique-local
        "::ffff:127.0.0.1",  # IPv4-mapped loopback
        "::ffff:10.0.0.5",  # IPv4-mapped private
    ],
)
def test_hostname_resolving_to_non_global_ip_is_blocked(ip):
    with pytest.raises(BlockedTarget):
        validate_target_url(
            "https://sneaky.example.com/", resolver=resolver_for({"sneaky.example.com": [ip]})
        )


@pytest.mark.parametrize(
    "url",
    [
        "http://10.1.2.3/",
        "http://192.168.0.1/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[fe80::1]/",
        "http://[::ffff:127.0.0.1]/",
    ],
)
def test_non_global_ip_literal_is_blocked(url):
    with pytest.raises(BlockedTarget):
        validate_target_url(url, resolver=PUBLIC)


def test_mixed_public_and_private_dns_answer_is_blocked():
    # A rebinding-style answer: one good address must not launder a bad one.
    resolver = resolver_for({"mixed.example.com": [PUBLIC_IP, "10.0.0.5"]})
    with pytest.raises(BlockedTarget):
        validate_target_url("https://mixed.example.com/", resolver=resolver)


@pytest.mark.parametrize(
    "url",
    [
        "http://2130706433/",  # 127.0.0.1 as a single integer
        "http://0x7f000001/",  # hex
        "http://0177.0.0.1/",  # octal first label
        "http://127.1/",  # short form
    ],
)
def test_obfuscated_ip_hostnames_are_blocked(url):
    with pytest.raises(BlockedTarget):
        validate_target_url(url, resolver=PUBLIC)


def test_blocked_error_does_not_leak_resolved_ip_to_client():
    resolver = resolver_for({"internal.example.com": ["10.0.0.5"]})
    with pytest.raises(BlockedTarget) as excinfo:
        validate_target_url("https://internal.example.com/", resolver=resolver)
    assert "10.0.0.5" not in str(excinfo.value)
    assert "10.0.0.5" in excinfo.value.detail  # log-only detail keeps it


# ---------------------------------------------------------------------------
# URL structure
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "//example.com/",
        "example.com",
        "",
        "https://",
        "http://exa mple.com/",
        "http://%6cocalhost/",
        "http://[::1",  # malformed IPv6
    ],
)
def test_invalid_urls_are_rejected(url):
    with pytest.raises(InvalidTargetUrl):
        validate_target_url(url, resolver=PUBLIC)


@pytest.mark.parametrize(
    "url",
    [
        "https://user:pass@example.com/",
        "https://user@example.com/",
        "https://@example.com/",
    ],
)
def test_credentials_in_url_are_rejected(url):
    with pytest.raises(InvalidTargetUrl):
        validate_target_url(url, resolver=PUBLIC)


@pytest.mark.parametrize(
    "url",
    ["https://example.com:8443/", "http://example.com:8080/", "http://example.com:22/"],
)
def test_non_standard_ports_are_blocked_for_public_targets(url):
    with pytest.raises(BlockedTarget):
        validate_target_url(url, resolver=PUBLIC)


def test_dns_failure_is_a_clean_error():
    def failing_resolver(hostname, port):
        raise OSError("NXDOMAIN")

    with pytest.raises(DnsResolutionError):
        validate_target_url("https://nope.example.com/", resolver=failing_resolver)
    with pytest.raises(DnsResolutionError):
        validate_target_url(
            "https://nope.example.com/", resolver=resolver_for({"nope.example.com": []})
        )


# ---------------------------------------------------------------------------
# Local demo exception
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("url", ["http://localhost:3001/", "http://127.0.0.1:3001/"])
def test_localhost_rejected_by_default(url):
    with pytest.raises(BlockedTarget):
        validate_target_url(url, resolver=resolver_for({"localhost": ["127.0.0.1"]}))


@pytest.mark.parametrize("url", ["http://localhost:3001/", "http://127.0.0.1:3001/checkout"])
def test_localhost_allowed_only_with_allow_local_targets(url):
    target = validate_target_url(
        url, config=ALLOW_LOCAL, resolver=resolver_for({"localhost": ["127.0.0.1"]})
    )
    assert target.is_local_demo is True
    assert target.port == 3001


def test_allow_local_targets_never_permits_lan_addresses():
    with pytest.raises(BlockedTarget):
        validate_target_url("http://192.168.1.10:3001/", config=ALLOW_LOCAL, resolver=PUBLIC)
    with pytest.raises(BlockedTarget):
        validate_target_url(
            "http://printer.local/",
            config=ALLOW_LOCAL,
            resolver=resolver_for({"printer.local": ["192.168.1.50"]}),
        )


def test_localhost_resolving_away_from_loopback_is_blocked_even_in_demo_mode():
    with pytest.raises(BlockedTarget):
        validate_target_url(
            "http://localhost:3001/",
            config=ALLOW_LOCAL,
            resolver=resolver_for({"localhost": [PUBLIC_IP]}),
        )


# ---------------------------------------------------------------------------
# Redirects
# ---------------------------------------------------------------------------


def test_redirect_to_private_ip_is_rejected():
    resolver = resolver_for({"internal.example.com": ["169.254.169.254"]})
    with pytest.raises(BlockedTarget):
        validate_redirect_chain(
            ["https://example.com/", "https://internal.example.com/"], resolver=resolver
        )


def test_public_target_cannot_redirect_into_local_demo():
    resolver = resolver_for({"localhost": ["127.0.0.1"]})
    start = validate_target_url("https://example.com/", config=ALLOW_LOCAL, resolver=resolver)
    with pytest.raises(BlockedTarget):
        validate_redirect(start, "http://localhost:3001/admin", config=ALLOW_LOCAL, resolver=resolver)


def test_relative_redirect_stays_valid():
    start = validate_target_url("https://example.com/old", resolver=PUBLIC)
    target = validate_redirect(start, "/new", resolver=PUBLIC)
    assert target.url == "https://example.com/new"


def test_overlong_redirect_chain_is_rejected():
    chain = ["https://example.com/"] * 12
    with pytest.raises(BlockedTarget):
        validate_redirect_chain(chain, resolver=PUBLIC)


# ---------------------------------------------------------------------------
# Mode policy
# ---------------------------------------------------------------------------


def test_safe_live_forbids_destructive_actions_on_public_targets():
    policy = policy_for_mode(ScanMode.SAFE_LIVE)
    for action in (
        ScanAction.SUBMIT_FORM,
        ScanAction.INPUT_FUZZ_SUBMIT,
        ScanAction.DOUBLE_CLICK_SUBMIT,
        ScanAction.CHECKOUT_CLICK,
        ScanAction.COMPLETE_REAL_PAYMENT,
        ScanAction.LOAD_TEST,
        ScanAction.DESTRUCTIVE_ACTION,
    ):
        with pytest.raises(PolicyViolation):
            policy.assert_action_allowed(action)
    for action in (
        ScanAction.NAVIGATE,
        ScanAction.CLICK_NAVIGATION,
        ScanAction.TYPE_INPUT,
        ScanAction.NETWORK_THROTTLING,
        ScanAction.RAPID_NAVIGATION,
    ):
        policy.assert_action_allowed(action)  # must not raise
    assert policy.requires_verified_domain is False
    assert PersonaName.DOUBLE_CLICKER in policy.restricted_personas
    assert PersonaName.INPUT_FUZZER in policy.restricted_personas


def test_safe_live_on_local_demo_may_submit_but_never_load_test_or_pay():
    policy = policy_for_mode(ScanMode.SAFE_LIVE, is_local_demo=True)
    policy.assert_action_allowed(ScanAction.SUBMIT_FORM)
    policy.assert_action_allowed(ScanAction.DOUBLE_CLICK_SUBMIT)
    policy.assert_action_allowed(ScanAction.CHECKOUT_CLICK)
    with pytest.raises(PolicyViolation):
        policy.assert_action_allowed(ScanAction.LOAD_TEST)
    with pytest.raises(PolicyViolation):
        policy.assert_action_allowed(ScanAction.COMPLETE_REAL_PAYMENT)


def test_full_chaos_requires_verified_domain():
    with pytest.raises(PolicyViolation):
        policy_for_mode(ScanMode.FULL_CHAOS, domain_verified=False)


def test_full_chaos_on_verified_domain_allows_aggressive_actions_except_real_payment():
    policy = policy_for_mode(ScanMode.FULL_CHAOS, domain_verified=True)
    for action in (
        ScanAction.SUBMIT_FORM,
        ScanAction.INPUT_FUZZ_SUBMIT,
        ScanAction.DOUBLE_CLICK_SUBMIT,
        ScanAction.CHECKOUT_CLICK,
        ScanAction.LOAD_TEST,
        ScanAction.DESTRUCTIVE_ACTION,
    ):
        policy.assert_action_allowed(action)
    with pytest.raises(PolicyViolation):
        policy.assert_action_allowed(ScanAction.COMPLETE_REAL_PAYMENT)
    assert policy.requires_verified_domain is True
    assert policy.restricted_personas == frozenset()


def test_full_chaos_allowed_on_local_demo_without_domain_verification():
    policy = policy_for_mode(ScanMode.FULL_CHAOS, is_local_demo=True)
    policy.assert_action_allowed(ScanAction.LOAD_TEST)


def test_all_personas_run_in_both_modes():
    for mode in ScanMode:
        policy = policy_for_mode(mode, domain_verified=True)
        for persona in PersonaName:
            policy.assert_persona_allowed(persona)


def test_validation_errors_share_a_client_safe_base():
    for exc_type in (InvalidTargetUrl, BlockedTarget, DnsResolutionError, PolicyViolation):
        assert issubclass(exc_type, TargetValidationError)
        assert exc_type(detail="internal 10.0.0.5").user_message
        assert "10.0.0.5" not in str(exc_type(detail="internal 10.0.0.5"))
