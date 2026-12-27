"""Config guard tests + benchmark ground-truth matching tests."""

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.engine.schemas import Finding, PersonaName, Severity
from benchmark.ground_truth import (
    GROUND_TRUTH,
    match_findings,
    precision_report,
    recall_precision,
    split_genuine_nonseeded,
)

# Settings reads process env even with _env_file=None, and the laptop
# benchmark launcher exports ALLOW_LOCAL_TARGETS=true / ENVIRONMENT=demo.
# Default-asserting tests must not depend on the shell they run in.
_SETTINGS_ENV_VARS = (
    "ENVIRONMENT", "DATABASE_URL", "JWT_SECRET", "JWT_ALGORITHM",
    "JWT_EXPIRE_MINUTES", "STORAGE_DIR", "GROQ_API_KEY", "DEMO_STORE_URL",
    "CORS_ORIGINS", "ALLOW_LOCAL_TARGETS", "SCAN_STORAGE_DIR",
    "CHROMIUM_EXECUTABLE_PATH", "MAX_CONCURRENT_SCANS_PER_USER",
    "MAX_CONCURRENT_SCANS_GLOBAL", "SCAN_RATE_LIMIT_FREE_PER_HOUR",
)


@pytest.fixture(autouse=True)
def _clean_settings_env(monkeypatch):
    for name in _SETTINGS_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def test_allow_local_targets_refused_in_production():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None, ENVIRONMENT="production", ALLOW_LOCAL_TARGETS=True,
            JWT_SECRET="x" * 40, DATABASE_URL="postgresql://db/testify",
            CORS_ORIGINS="https://testify.example.com",
        )


def test_allow_local_targets_allowed_in_demo_and_development():
    demo = Settings(_env_file=None, ENVIRONMENT="demo", ALLOW_LOCAL_TARGETS=True)
    assert demo.is_demo and demo.ALLOW_LOCAL_TARGETS
    dev = Settings(_env_file=None, ENVIRONMENT="development", ALLOW_LOCAL_TARGETS=True)
    assert dev.ALLOW_LOCAL_TARGETS


def test_unknown_environment_refused_so_typos_cannot_bypass_guards():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, ENVIRONMENT="prod", ALLOW_LOCAL_TARGETS=True)


def test_scan_caps_defaults():
    settings = Settings(_env_file=None, ENVIRONMENT="test")
    assert settings.ALLOW_LOCAL_TARGETS is False
    assert settings.MAX_CONCURRENT_SCANS_PER_USER == 1
    assert settings.MAX_CONCURRENT_SCANS_GLOBAL == 2
    assert settings.SCAN_RATE_LIMIT_FREE_PER_HOUR == 3
    assert settings.SCAN_STORAGE_DIR.endswith("scans")


def _verified(persona, title, selector=None):
    return Finding(
        persona=persona, title=title, severity=Severity.HIGH,
        page_url="http://localhost:3001/", selector=selector,
        repro_steps=["Open", "Observe"], verified_2_of_2=True)


def test_ground_truth_has_25_bugs_with_load_out_of_scope():
    # 1-10 original; 11-23 added 2026-12-26 strengthening round;
    # 24-25 added 2026-12-26 device-matrix / font-scaling round.
    assert len(GROUND_TRUTH) == 25
    in_scope = [b for b in GROUND_TRUTH if b.in_scope]
    assert len(in_scope) == 24
    assert [b.bug_id for b in GROUND_TRUTH if not b.in_scope] == [10]


def test_matching_is_strict_on_persona_and_keywords():
    findings = [
        _verified(PersonaName.DOUBLE_CLICKER,
                  "Double-click on 'Place Order' created duplicate submissions",
                  "#place-order-btn"),
        _verified(PersonaName.UX_AUDITOR,
                  "Duplicate CTA 'sign up' appears 2 times", "#signup-cta-1"),
        # Right keywords, wrong component: must not count for bug 5.
        _verified(PersonaName.DOUBLE_CLICKER,
                  "Duplicate CTA 'sign up' appears 2 times", "#signup-cta-2"),
        # Genuine non-seeded issue: unmatched, reported honestly.
        _verified(PersonaName.UX_AUDITOR,
                  "Form field without an accessible label (text input)",
                  "#search-input"),
    ]
    matches, unmatched = match_findings(findings)
    detected = {m.bug.bug_id for m in matches if m.detected}
    assert detected == {1, 5}
    assert len(unmatched) == 2
    recall, precision = recall_precision(matches, unmatched, len(findings))
    assert recall == pytest.approx(2 / 24)  # 24 in-scope seeded
    assert precision == pytest.approx(2 / 4)


def test_genuine_nonseeded_labelled_and_precision_both_ways():
    findings = [
        _verified(PersonaName.DOUBLE_CLICKER,
                  "Double-click on 'Place Order' created duplicate submissions",
                  "#place-order-btn"),
        _verified(PersonaName.RTL_BREAKER,
                  'Arabic content rendered without dir="rtl"', "html"),
        _verified(PersonaName.UX_AUDITOR,
                  "Form field without an accessible label (text input)",
                  "#search-input"),
    ]
    matches, unmatched = match_findings(findings)
    genuine, rest = split_genuine_nonseeded(unmatched)
    assert [entry.label for entry, _f in genuine] == [
        'Arabic content rendered without dir="rtl"']
    assert len(rest) == 1
    report = precision_report(matches, unmatched, len(findings))
    assert report["precision_vs_seeded"] == pytest.approx(1 / 3)
    assert report["precision_incl_genuine"] == pytest.approx(2 / 3)
    assert report["genuine_nonseeded"] == 1
