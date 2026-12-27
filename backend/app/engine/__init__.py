"""Testify QA engine: guardrails, schemas, classify, dom, runner,
personas, verifier, orchestrator (discovery + static UX audit +
personas + Verified 2/2), loadtest, scoring, enrich, vision."""

from app.engine.guardrails import (
    BlockedTarget,
    DnsResolutionError,
    GuardrailConfig,
    InvalidTargetUrl,
    ModePolicy,
    PolicyViolation,
    ScanAction,
    TargetValidationError,
    ValidatedTarget,
    policy_for_mode,
    validate_redirect,
    validate_redirect_chain,
    validate_target_url,
)
from app.engine.classify import ActionClass, Classification, classify_control
from app.engine.coverage import (
    PageCoverageFacts,
    compute_coverage,
    coverage_verdict_text,
    detect_blocked_reason,
)
from app.engine.dom import PageSnapshot, analyze_snapshot, extract_snapshot
from app.engine.personas import PERSONAS, PersonaContext, run_all_personas, run_persona
from app.engine.runner import (
    BrowserLaunchError,
    BrowserRunner,
    PageHandle,
    PlaywrightNotInstalledError,
)
from app.engine.orchestrator import (
    ScanExecutionError,
    ScanOutcome,
    run_scan,
    static_findings_from_snapshot,
)
from app.engine.schemas import (
    ADVERSARIAL_PERSONAS,
    DESKTOP,
    MOBILE,
    TABLET,
    Finding,
    FindingCategory,
    PersonaName,
    PersonaResult,
    ScanConfig,
    ScanMode,
    Severity,
    Viewport,
)
from app.engine.enrich import enrich_finding, enrich_findings
from app.engine.loadtest import (
    LoadProfile,
    LoadResult,
    StepMetrics,
    run_load_test,
)
from app.engine.scoring import ScoreResult, compute_scores
from app.engine.vision import VisionResult, VisionSuggestion, analyze_screenshot
from app.engine.verifier import (
    VerificationOutcome,
    finding_signature,
    make_persona_replay,
    verify_finding,
    verify_findings,
)

__all__ = [
    "ADVERSARIAL_PERSONAS",
    "DESKTOP",
    "MOBILE",
    "TABLET",
    "BlockedTarget",
    "DnsResolutionError",
    "Finding",
    "FindingCategory",
    "GuardrailConfig",
    "InvalidTargetUrl",
    "ModePolicy",
    "PersonaName",
    "PersonaResult",
    "PolicyViolation",
    "ScanAction",
    "ScanConfig",
    "ScanMode",
    "Severity",
    "TargetValidationError",
    "ValidatedTarget",
    "Viewport",
    "policy_for_mode",
    "validate_redirect",
    "validate_redirect_chain",
    "validate_target_url",
    "ActionClass",
    "Classification",
    "classify_control",
    "PageSnapshot",
    "analyze_snapshot",
    "PageCoverageFacts",
    "compute_coverage",
    "coverage_verdict_text",
    "detect_blocked_reason",
    "extract_snapshot",
    "PERSONAS",
    "PersonaContext",
    "run_all_personas",
    "run_persona",
    "BrowserLaunchError",
    "BrowserRunner",
    "PageHandle",
    "PlaywrightNotInstalledError",
    "VerificationOutcome",
    "finding_signature",
    "make_persona_replay",
    "verify_finding",
    "verify_findings",
    "ScanExecutionError",
    "ScanOutcome",
    "run_scan",
    "static_findings_from_snapshot",
]
