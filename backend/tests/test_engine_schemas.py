import pytest
from pydantic import ValidationError

from app.engine.schemas import (
    ADVERSARIAL_PERSONAS,
    Finding,
    PersonaName,
    PersonaResult,
    ScanConfig,
    ScanMode,
    Severity,
)


def test_enum_values_match_db_strings():
    assert ScanMode.SAFE_LIVE.value == "safe_live"
    assert ScanMode.FULL_CHAOS.value == "full_chaos"
    assert {p.value for p in PersonaName} == {
        "double_clicker",
        "rtl_breaker",
        "flaky_network",
        "input_fuzzer",
        "impatient_nav",
        # Sixth component: static UX audit, not an adversarial persona.
        "ux_auditor",
        # Seventh: passive security audit (2026-12-26).
        "security_auditor",
    }


def test_scan_config_defaults_are_safe_and_capped():
    config = ScanConfig(target_url="https://example.com")
    assert config.mode is ScanMode.SAFE_LIVE
    # Default is the five adversarial personas; ux_auditor is opt-in
    # in config (the orchestrator runs the static audit regardless).
    assert config.personas == list(ADVERSARIAL_PERSONAS)
    assert PersonaName.UX_AUDITOR not in config.personas
    assert [v.name for v in config.viewports] == ["desktop", "mobile"]
    assert config.max_pages == 3


@pytest.mark.parametrize(
    "kwargs",
    [
        {"target_url": "ftp://example.com"},
        {"target_url": "https://user:pass@example.com"},
        {"target_url": "https://example.com", "max_pages": 0},
        {"target_url": "https://example.com", "max_pages": 11},
        {"target_url": "https://example.com", "page_timeout_ms": 999},
        {"target_url": "https://example.com", "scan_timeout_ms": 10_000_000},
        {
            "target_url": "https://example.com",
            "personas": [PersonaName.RTL_BREAKER, PersonaName.RTL_BREAKER],
        },
        {"target_url": "https://example.com", "personas": []},
        # Timeouts must nest: page <= persona <= scan.
        {
            "target_url": "https://example.com",
            "page_timeout_ms": 60_000,
            "persona_timeout_ms": 30_000,
        },
        # Unknown fields (e.g. a client trying to self-verify) are refused.
        {"target_url": "https://example.com", "domain_verified": True},
        {"target_url": "https://example.com", "allow_local_targets": True},
    ],
)
def test_scan_config_rejects_unsafe_or_unbounded_values(kwargs):
    with pytest.raises(ValidationError):
        ScanConfig(**kwargs)


def test_finding_defaults_to_unverified():
    finding = Finding(persona=PersonaName.RTL_BREAKER, title="Horizontal overflow on mobile")
    assert finding.verified_2_of_2 is False
    assert finding.severity is Severity.MEDIUM
    assert finding.viewport == "1440px"


def test_verified_finding_must_carry_repro_steps():
    with pytest.raises(ValidationError):
        Finding(
            persona=PersonaName.DOUBLE_CLICKER,
            title="Duplicate order on double submit",
            verified_2_of_2=True,
        )
    finding = Finding(
        persona=PersonaName.DOUBLE_CLICKER,
        title="Duplicate order on double submit",
        verified_2_of_2=True,
        repro_steps=["Open /checkout", "Double-click Place order", "Observe two orders"],
    )
    assert finding.verified_2_of_2 is True


def test_finding_evidence_must_be_small_json():
    with pytest.raises(ValidationError):
        Finding(
            persona=PersonaName.FLAKY_NETWORK,
            title="Frozen spinner",
            evidence={"screenshot_base64": "x" * 50_000},
        )
    with pytest.raises(ValidationError):
        Finding(
            persona=PersonaName.FLAKY_NETWORK,
            title="Frozen spinner",
            evidence={"not_json": object()},
        )


def test_persona_result_exposes_only_verified_findings_for_reporting():
    result = PersonaResult(
        persona=PersonaName.INPUT_FUZZER,
        duration_ms=1234,
        findings=[
            Finding(persona=PersonaName.INPUT_FUZZER, title="Candidate only"),
            Finding(
                persona=PersonaName.INPUT_FUZZER,
                title="Negative quantity accepted",
                verified_2_of_2=True,
                repro_steps=["Set quantity to -5", "Submit", "Order total goes negative"],
            ),
        ],
    )
    assert [f.title for f in result.verified_findings] == ["Negative quantity accepted"]
