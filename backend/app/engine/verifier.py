"""Verified 2/2: deterministic replay before a finding becomes a bug.

A candidate finding is replayed twice, each time in a *fresh* browser
context (the replay callable owns that guarantee — see
``make_persona_replay``). Only if the same finding signature
reproduces in both runs is it marked ``verified_2_of_2`` and allowed
into persistence/reports. Everything else is returned as discarded
*with a reason* — never silently dropped, so precision can be audited
and flaky personas can be found and fixed.

Signature = persona + category + selector (or title when no selector)
+ normalised title. Numbers in titles are folded (``overflow of
480px`` vs ``512px`` across viewports is the same bug), whitespace and
case are normalised, Arabic letter variants folded via classify's
normaliser.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Awaitable, Callable, Iterable

from app.engine.classify import normalize_text
from app.engine.schemas import Finding, PersonaName

logger = logging.getLogger(__name__)

# Given a candidate finding, re-run its persona in a fresh context and
# return whatever findings that run produced.
ReplayFn = Callable[[Finding], Awaitable[Iterable[Finding]]]


def _normalise_title(title: str) -> str:
    folded = normalize_text(title)
    return re.sub(r"\d+", "#", folded)


def _normalise_selector(selector: str | None) -> str:
    if not selector:
        return ""
    return re.sub(r"\s+", " ", selector.strip().lower())


def finding_signature(finding: Finding) -> str:
    anchor = _normalise_selector(finding.selector) or _normalise_title(finding.title)
    return "|".join((
        finding.persona.value,
        finding.category.value,
        anchor,
        _normalise_title(finding.title),
    ))


@dataclass(frozen=True)
class VerificationOutcome:
    finding: Finding  # verified copy, or the original candidate
    verified: bool
    reproductions: int  # 0, 1, or 2
    discarded_reason: str | None = None
    replay_errors: tuple[str, ...] = ()

    @property
    def signature(self) -> str:
        return finding_signature(self.finding)


async def verify_finding(finding: Finding, replay: ReplayFn) -> VerificationOutcome:
    """Replay twice; verified only on 2/2 signature reproduction."""
    signature = finding_signature(finding)
    reproductions = 0
    replay_errors: list[str] = []

    for attempt in (1, 2):
        try:
            replayed = await replay(finding)
        except Exception as exc:
            # A replay crash is a non-reproduction with a recorded
            # reason, not a scan-killing exception and not a pass.
            replay_errors.append(
                f"replay {attempt} error: {type(exc).__name__}: {exc}"[:300])
            continue
        if any(finding_signature(candidate) == signature
               for candidate in replayed):
            reproductions += 1

    if reproductions == 2:
        verified = finding.model_copy(update={"verified_2_of_2": True})
        return VerificationOutcome(
            finding=verified, verified=True, reproductions=2,
            replay_errors=tuple(replay_errors),
        )

    reason = (
        f"reproduced {reproductions}/2 in fresh-context replay; "
        "discarded as unverified (flaky, transient, or false positive)"
    )
    if replay_errors:
        reason += f"; replay errors: {'; '.join(replay_errors)}"
    logger.info(
        "Discarding unverified finding persona=%s title=%r reproductions=%d",
        finding.persona.value, finding.title, reproductions,
    )
    return VerificationOutcome(
        finding=finding, verified=False, reproductions=reproductions,
        discarded_reason=reason, replay_errors=tuple(replay_errors),
    )


async def verify_findings(
    findings: Iterable[Finding],
    replay_for_persona: Callable[[PersonaName], ReplayFn],
) -> list[VerificationOutcome]:
    """Verify a batch, grouping replay construction by persona."""
    outcomes: list[VerificationOutcome] = []
    for finding in findings:
        outcomes.append(
            await verify_finding(finding, replay_for_persona(finding.persona)))
    return outcomes


def make_persona_replay(ctx_factory: Callable[[], Awaitable[object] | object],
                        persona: PersonaName) -> ReplayFn:
    """Build a replay that re-runs one persona with a fresh context.

    ``ctx_factory`` must return a *new* PersonaContext backed by a new
    BrowserRunner (fresh browser, no cookies/storage/request budget
    carry-over) on every call; it may be sync or async. The runner is
    closed after each replay, even on error.
    """
    # Imported here to keep verifier importable without personas/runner
    # cycles and to make the dependency explicit at the call site.
    from app.engine.personas import run_persona

    async def replay(_finding: Finding) -> list[Finding]:
        ctx = ctx_factory()
        if hasattr(ctx, "__await__"):
            ctx = await ctx  # type: ignore[misc]
        try:
            result = await run_persona(persona, ctx)  # type: ignore[arg-type]
            return list(result.findings)
        finally:
            runner = getattr(ctx, "runner", None)
            close = getattr(runner, "close", None)
            if close is not None:
                await close()

    return replay
