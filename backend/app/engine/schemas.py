"""Shared schemas for the QA engine.

These models are the contract between the strategist, the personas, the
verifier, persistence (``app.db.models.Bug`` / ``Scan``) and the report.

Security note: ``ScanConfig`` is an *internal* object built by the server.
Never bind it directly to a request body. Fields that decide how aggressive
a scan may be (domain verification, local-demo exception) are deliberately
absent here: they are derived server-side and passed to
``app.engine.guardrails.policy_for_mode`` separately, so a client can never
grant itself Full Chaos by sending ``{"domain_verified": true}``.
"""

from __future__ import annotations

import json
from enum import Enum
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_EVIDENCE_JSON_CHARS = 20_000


class ScanMode(str, Enum):
    SAFE_LIVE = "safe_live"
    FULL_CHAOS = "full_chaos"


class PersonaName(str, Enum):
    """Engine components that can be credited with a finding.

    The first five are the adversarial personas (deterministic scripts
    that act on the page). ``UX_AUDITOR`` is a sixth, distinct component:
    the static UX/accessibility audit over DOM snapshots (duplicate
    CTAs, vague labels, contrast, missing alt, unlabeled fields,
    overflow). It is not a persona and never clicks; findings it emits
    are attributed to it honestly instead of being dressed up as a
    persona discovery. Existing values are unchanged for backward
    compatibility with persisted Bug rows.
    """

    DOUBLE_CLICKER = "double_clicker"
    RTL_BREAKER = "rtl_breaker"
    FLAKY_NETWORK = "flaky_network"
    INPUT_FUZZER = "input_fuzzer"
    IMPATIENT_NAV = "impatient_nav"
    UX_AUDITOR = "ux_auditor"
    SECURITY_AUDITOR = "security_auditor"


#: The five adversarial personas, in run order. UX_AUDITOR is excluded:
#: the orchestrator runs the static audit itself per page/viewport.
ADVERSARIAL_PERSONAS: tuple[PersonaName, ...] = (
    PersonaName.DOUBLE_CLICKER,
    PersonaName.RTL_BREAKER,
    PersonaName.FLAKY_NETWORK,
    PersonaName.INPUT_FUZZER,
    PersonaName.IMPATIENT_NAV,
)


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class FindingCategory(str, Enum):
    FUNCTIONAL = "functional"
    UX = "ux"
    ACCESSIBILITY = "accessibility"
    RTL = "rtl"
    NETWORK = "network"
    PERFORMANCE = "performance"
    SECURITY = "security"


class Viewport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,31}$")
    width: int = Field(ge=240, le=3840)
    height: int = Field(ge=320, le=2160)

    @property
    def label(self) -> str:
        """Label stored on Bug.viewport, e.g. ``1440px``."""
        return f"{self.width}px"


DESKTOP = Viewport(name="desktop", width=1440, height=900)
TABLET = Viewport(name="tablet", width=768, height=1024)
MOBILE = Viewport(name="mobile", width=390, height=844)
# Device-matrix widths (app.engine.device_checks): a small phone
# below the audited mobile width, plus a laptop width between
# tablet and desktop. Layout that only breaks at one of these is
# invisible to the desktop/mobile audit pair.
SMALL_PHONE = Viewport(name="small_phone", width=360, height=740)
LAPTOP = Viewport(name="laptop", width=1280, height=800)


class Finding(BaseModel):
    """One candidate bug. Only ``verified_2_of_2`` findings may be
    persisted as bugs or shown in a customer report; everything else is a
    candidate the verifier still has to confirm (or discard)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    persona: PersonaName
    title: str = Field(min_length=1, max_length=255)
    severity: Severity = Severity.MEDIUM
    category: FindingCategory = FindingCategory.FUNCTIONAL
    viewport: str = Field(default=DESKTOP.label, pattern=r"^\d{3,4}px$")
    page_url: str | None = Field(default=None, max_length=2048)
    selector: str | None = Field(default=None, max_length=1000)
    repro_steps: list[str] = Field(default_factory=list, max_length=50)
    evidence: dict[str, Any] = Field(default_factory=dict)
    verified_2_of_2: bool = False
    screenshot_path: str | None = Field(default=None, max_length=1024)
    rag_citation: str | None = Field(default=None, max_length=2000)
    fix_snippet: str | None = Field(default=None, max_length=10_000)

    @field_validator("repro_steps")
    @classmethod
    def _steps_are_bounded(cls, steps: list[str]) -> list[str]:
        for step in steps:
            if not step.strip():
                raise ValueError("repro_steps must not contain blank steps")
            if len(step) > 500:
                raise ValueError("each repro step must be at most 500 characters")
        return steps

    @field_validator("evidence")
    @classmethod
    def _evidence_is_small_json(cls, evidence: dict[str, Any]) -> dict[str, Any]:
        # Evidence is for facts (status codes, counts, bounding boxes),
        # never blobs: screenshots go to storage and are referenced by path.
        try:
            encoded = json.dumps(evidence)
        except (TypeError, ValueError) as exc:
            raise ValueError("evidence must be JSON-serializable") from exc
        if len(encoded) > MAX_EVIDENCE_JSON_CHARS:
            raise ValueError(
                f"evidence must serialize to at most {MAX_EVIDENCE_JSON_CHARS} characters"
            )
        return evidence

    @model_validator(mode="after")
    def _verified_findings_must_be_reproducible(self) -> "Finding":
        if self.verified_2_of_2 and not self.repro_steps:
            raise ValueError("a verified_2_of_2 finding must carry repro_steps")
        return self


MAX_DEBUG_ENTRIES = 100
MAX_DEBUG_JSON_CHARS = 30_000


class PersonaResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    persona: PersonaName
    findings: list[Finding] = Field(default_factory=list, max_length=200)
    duration_ms: int = Field(default=0, ge=0, le=30 * 60 * 1000)
    errors: list[str] = Field(default_factory=list, max_length=50)
    # Bounded, JSON-safe transparency trace: what the persona
    # considered, what policy decided, what it clicked, and what it
    # observed. This is a product feature (scan transparency) and
    # the first place to look when a persona misses a bug — a miss
    # with no trace is undebuggable. Entries must never carry
    # secrets or full URLs with query strings (sanitize first).
    debug: list[dict[str, Any]] = Field(
        default_factory=list, max_length=MAX_DEBUG_ENTRIES)

    @field_validator("debug")
    @classmethod
    def _debug_is_small_json(
        cls, debug: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        try:
            encoded = json.dumps(debug)
        except (TypeError, ValueError) as exc:
            raise ValueError("debug must be JSON-serializable") from exc
        if len(encoded) > MAX_DEBUG_JSON_CHARS:
            raise ValueError(
                f"debug must serialize to at most "
                f"{MAX_DEBUG_JSON_CHARS} characters"
            )
        return debug

    @property
    def verified_findings(self) -> list[Finding]:
        return [f for f in self.findings if f.verified_2_of_2]


class ScanConfig(BaseModel):
    """Internal, server-built scan configuration with hard caps.

    Caps exist for cost and abuse control: a scan is browser minutes and
    outbound requests against someone else's site, so nothing here is
    unbounded even if a plan later raises the defaults.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    target_url: str = Field(min_length=1, max_length=2048)
    mode: ScanMode = ScanMode.SAFE_LIVE
    # Default: the five adversarial personas. UX_AUDITOR may be listed
    # explicitly to request the static audit; the orchestrator also runs
    # it by default (see orchestrator.run_scan) because Phase 5 clarity
    # findings should not depend on a client remembering to ask.
    personas: list[PersonaName] = Field(
        default_factory=lambda: list(ADVERSARIAL_PERSONAS),
        min_length=1,
        max_length=7,  # 5 personas + UX + Security auditors
    )
    viewports: list[Viewport] = Field(
        default_factory=lambda: [DESKTOP, MOBILE], min_length=1, max_length=3
    )
    max_pages: int = Field(default=3, ge=1, le=10)
    page_timeout_ms: int = Field(default=30_000, ge=1_000, le=60_000)
    persona_timeout_ms: int = Field(default=120_000, ge=5_000, le=300_000)
    scan_timeout_ms: int = Field(default=600_000, ge=30_000, le=1_800_000)

    @field_validator("target_url")
    @classmethod
    def _target_url_is_structurally_sane(cls, value: str) -> str:
        # Structural check only. Full SSRF validation (DNS resolution,
        # private-IP blocking, port policy) is mandatory before any
        # request and lives in app.engine.guardrails.validate_target_url,
        # because it needs server-side config a schema must not carry.
        parts = urlsplit(value)
        if parts.scheme.lower() not in ("http", "https"):
            raise ValueError("target_url must use http or https")
        if not parts.hostname:
            raise ValueError("target_url must contain a hostname")
        if parts.username or parts.password:
            raise ValueError("target_url must not contain credentials")
        return value

    @field_validator("personas")
    @classmethod
    def _personas_are_unique(cls, personas: list[PersonaName]) -> list[PersonaName]:
        if len(set(personas)) != len(personas):
            raise ValueError("personas must not contain duplicates")
        return personas

    @field_validator("viewports")
    @classmethod
    def _viewports_are_unique(cls, viewports: list[Viewport]) -> list[Viewport]:
        names = [v.name for v in viewports]
        if len(set(names)) != len(names):
            raise ValueError("viewports must not contain duplicates")
        return viewports

    @model_validator(mode="after")
    def _timeouts_nest(self) -> "ScanConfig":
        if self.page_timeout_ms > self.persona_timeout_ms:
            raise ValueError("page_timeout_ms must not exceed persona_timeout_ms")
        if self.persona_timeout_ms > self.scan_timeout_ms:
            raise ValueError("persona_timeout_ms must not exceed scan_timeout_ms")
        return self
