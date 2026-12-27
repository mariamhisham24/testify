"""Scan service layer: gating, credits, lifecycle, persistence.

Security/abuse rules enforced here, before any browser starts:

- Target URL is validated through SSRF guardrails (DNS resolution,
  private-IP blocking, standard ports, local-demo exception only
  when the server enables it).
- Full Chaos requires a verified domain row owned by the requesting
  user for that exact hostname, or the local Broken Store demo.
  ``domain_verified`` is derived from the database, never the body.
- Credits are decremented atomically
  (``UPDATE ... WHERE credits_remaining > 0`` + rowcount check) in
  the same transaction that creates the Scan row, so concurrent
  requests cannot spend one credit twice. Local-demo scans are free
  (our own store; rate/concurrency caps still apply). A scan that
  fails before it starts refunds the credit.
- Per-user concurrency, global concurrency, and per-plan hourly
  creation rate caps bound browser minutes and outbound load.
- Reads are tenant-scoped by ``user_id``; another user's scan id is
  a 404, not a 403 (no existence leak).

Execution runs as a FastAPI BackgroundTask behind the ``ScanQueue``
interface. TODO(pre-launch): replace BackgroundTaskQueue with a
real queue + worker process (Redis/RQ or similar) so scans survive
API restarts and concurrency caps are enforced across instances;
the in-DB status counts already assume that model.
"""

from __future__ import annotations

from app.engine.scope import scope_rows

import asyncio
import logging
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

from fastapi import BackgroundTasks, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, update
from sqlalchemy.orm import Session

from app.config import Settings, settings as default_settings
from app.db.models import Bug, Domain, Scan, User
from app.engine.guardrails import (
    GuardrailConfig,
    PolicyViolation,
    TargetValidationError,
    policy_for_mode,
    validate_target_url,
)
from app.security.credentials import CredentialDecryptError
from app.domains.service import get_test_account_credentials
from app.engine.live import read_live_meta
from app.engine.login import TestAccountCredentials
from app.engine.loadtest import LoadProfile
from app.engine.orchestrator import ScanExecutionError, ScanOutcome, run_scan
from app.engine.runner import BrowserLaunchError, PlaywrightNotInstalledError
from app.engine.vision import MAX_SCREENSHOT_BYTES, analyze_screenshot
from app.engine.schemas import (
    ADVERSARIAL_PERSONAS,
    DESKTOP,
    MOBILE,
    TABLET,
    PersonaName,
    ScanConfig,
    ScanMode,
    Viewport,
)

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = ("queued", "running")
_VIEWPORTS_BY_NAME = {"desktop": DESKTOP, "tablet": TABLET, "mobile": MOBILE}
# Scans/hour by plan. Free comes from settings; paid values are
# placeholders until billing exists (Phase 7 / post-beta).
PLAN_SCAN_RATE_PER_HOUR = {"pro": 20, "team": 60, "enterprise": 200}
MAX_TRACE_ENTRIES = 100
MAX_DISCARDED_TRACE = 50
# Vision clutter audit cost cap: at most this many provider calls
# per scan, however many screenshots exist. Suggestions are
# unverified opinions — they never become Bug rows, never move
# scores/counts, and a vision failure never fails the scan.
MAX_VISION_IMAGES = 2
MAX_VISION_SUGGESTIONS = 10
DEFAULT_VISION_TIMEOUT_S = 45.0
# Per-scan PRD cap. Matches the extraction budget in
# app.requirements.core (criteria come from at most this much
# text); a bigger document must be trimmed by the customer, not
# silently truncated here.
MAX_PRD_CHARS = 60_000
MIN_PRD_CHARS = 10


class LoadTestOptions(BaseModel):
    """Client-requested load profile. Caps are re-validated by
    LoadProfile construction in create_scan; ownership gating
    (verified domain or local demo) is server-derived, never here."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: str = Field(default="ramp", pattern="^(ramp|spike)$")
    steps: list[int] = Field(default=[10, 25, 50, 100], min_length=1, max_length=8)
    step_duration_s: float = Field(default=10.0, ge=0.5, le=30.0)
    paths: list[str] = Field(default=["/"], min_length=1, max_length=5)

    def to_profile(self) -> LoadProfile:
        return LoadProfile(
            kind=self.kind,
            steps=tuple(self.steps),
            step_duration_s=self.step_duration_s,
            paths=tuple(self.paths),
        )


class ScanCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    target_url: str = Field(min_length=1, max_length=2048)
    mode: ScanMode = ScanMode.SAFE_LIVE
    max_pages: int = Field(default=3, ge=1, le=10)
    # 5 adversarial personas + UX + Security auditors (frontend sends all 7)
    personas: list[PersonaName] | None = Field(default=None, max_length=7)
    viewports: list[str] | None = Field(default=None, max_length=3)
    # Optional HTTP load test (Phase 5). Default off; honoured only
    # for verified domains / the local demo, else 403 in create_scan.
    load_test: LoadTestOptions | None = None
    # Optional PRD for THIS scan's target only: pasted text, or
    # text the client read from an uploaded .md/.txt file. Stored
    # on the scan row tied to the target hostname; requirement
    # coverage for this scan reads it and nothing else. It is
    # never reused for another site and never echoed back.
    prd_text: str | None = Field(default=None, max_length=MAX_PRD_CHARS)
    prd_title: str | None = Field(default=None, max_length=255)

    @field_validator("prd_text")
    @classmethod
    def _prd_text_meaningful(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if not text:
            return None
        if len(text) < MIN_PRD_CHARS:
            raise ValueError(
                "prd_text is too short to contain requirements; "
                f"paste at least {MIN_PRD_CHARS} characters or omit it")
        return text

    @field_validator("prd_title")
    @classmethod
    def _prd_title_clean(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None

    @field_validator("personas")
    @classmethod
    def _personas_unique(cls, value: list[PersonaName] | None) -> list[PersonaName] | None:
        if value is not None and len(set(value)) != len(value):
            raise ValueError("personas must not contain duplicates")
        return value

    @field_validator("viewports")
    @classmethod
    def _viewports_known(cls, value: list[str] | None) -> list[str] | None:
        if value is not None:
            unknown = [v for v in value if v not in _VIEWPORTS_BY_NAME]
            if unknown:
                raise ValueError(f"unknown viewports: {unknown}; use desktop, tablet, mobile")
            if len(set(value)) != len(value):
                raise ValueError("viewports must not contain duplicates")
        return value


# ---------------------------------------------------------------------------
# Queue abstraction
# ---------------------------------------------------------------------------


class ScanQueue(Protocol):
    def enqueue(self, background_tasks: BackgroundTasks, scan_id: str) -> None:
        ...


class BackgroundTaskQueue:
    """In-process execution for now. See module TODO: a worker queue
    replaces this before public launch; callers only see enqueue()."""

    def __init__(self, executor: Callable[[str], Awaitable[None]] | None = None) -> None:
        # Default executor resolved lazily: execute_scan is defined
        # below in this module.
        self._executor = executor

    def enqueue(self, background_tasks: BackgroundTasks, scan_id: str) -> None:
        background_tasks.add_task(self._executor or execute_scan, scan_id)


scan_queue: ScanQueue = BackgroundTaskQueue()


# ---------------------------------------------------------------------------
# Gating helpers
# ---------------------------------------------------------------------------


def _rate_limit_for_plan(plan: str, settings: Settings) -> int:
    if plan == "free":
        return settings.SCAN_RATE_LIMIT_FREE_PER_HOUR
    return PLAN_SCAN_RATE_PER_HOUR.get(plan, settings.SCAN_RATE_LIMIT_FREE_PER_HOUR)


def _check_rate_limit(db: Session, user: User, settings: Settings) -> None:
    since = datetime.now(timezone.utc) - timedelta(hours=1)
    recent = (
        db.query(func.count(Scan.id))
        .filter(Scan.user_id == user.id, Scan.created_at >= since)
        .scalar()
        or 0
    )
    limit = _rate_limit_for_plan(user.plan, settings)
    if recent >= limit:
        raise HTTPException(
            status_code=429,
            detail=f"Scan rate limit reached ({limit}/hour on the {user.plan} plan). Try again later.",
        )


def _check_concurrency(db: Session, user: User, settings: Settings) -> None:
    user_active = (
        db.query(func.count(Scan.id))
        .filter(Scan.user_id == user.id, Scan.status.in_(ACTIVE_STATUSES))
        .scalar()
        or 0
    )
    if user_active >= settings.MAX_CONCURRENT_SCANS_PER_USER:
        raise HTTPException(
            status_code=409,
            detail="A scan is already running for your account. Wait for it to finish before starting another.",
        )
    global_active = (
        db.query(func.count(Scan.id)).filter(Scan.status.in_(ACTIVE_STATUSES)).scalar() or 0
    )
    if global_active >= settings.MAX_CONCURRENT_SCANS_GLOBAL:
        raise HTTPException(
            status_code=503,
            detail="Scan capacity is full right now. Try again in a few minutes.",
        )


def try_decrement_credit(db: Session, user_id: str) -> bool:
    """Atomically spend one credit. False when balance is empty.

    The WHERE clause is the lock: two concurrent transactions cannot
    both decrement the last credit, on Postgres or SQLite.
    """
    result = db.execute(
        update(User)
        .where(User.id == user_id, User.credits_remaining > 0)
        .values(credits_remaining=User.credits_remaining - 1)
    )
    return (result.rowcount or 0) == 1


def refund_credit(db: Session, user_id: str) -> None:
    db.execute(
        update(User)
        .where(User.id == user_id)
        .values(credits_remaining=User.credits_remaining + 1)
    )


def refund_credit_once(db: Session, scan: Scan) -> bool:
    """Refund a charged scan's credit exactly once.

    The conditional UPDATE claiming credit_refunded false->true is
    the lock: retries/reprocessing can never refund twice. Demo
    scans were never charged, so they never gain a credit. Caller
    commits; claim + increment share the transaction.
    """
    if not scan.user_id or not (scan.checks_config or {}).get("credit_charged"):
        return False
    claimed = db.execute(
        update(Scan)
        .where(Scan.id == scan.id, Scan.credit_refunded.is_(False))
        .values(credit_refunded=True)
    )
    if (claimed.rowcount or 0) != 1:
        return False
    scan.credit_refunded = True
    refund_credit(db, scan.user_id)
    return True


_SCAN_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")


def live_dir_for(scan_id: str, settings: Settings | None = None) -> Path | None:
    """Live-frame dir for a scan, or None for a malformed id.

    The id is server-generated, but it also arrives from the URL on
    the frame endpoint — never let it traverse out of storage.
    """
    if not _SCAN_ID_RE.match(scan_id or ""):
        return None
    cfg = settings or default_settings
    return Path(cfg.SCAN_STORAGE_DIR) / "live" / scan_id


def is_domain_verified(db: Session, user_id: str, hostname: str) -> bool:
    return (
        db.query(Domain.id)
        .filter(
            Domain.user_id == user_id,
            Domain.hostname == hostname.lower(),
            Domain.is_verified.is_(True),
        )
        .first()
        is not None
    )


# ---------------------------------------------------------------------------
# Creation
# ---------------------------------------------------------------------------


def create_scan(
    db: Session,
    user: User,
    payload: ScanCreateRequest,
    *,
    settings: Settings | None = None,
    resolver: Any = None,
) -> Scan:
    """Validate, gate, charge, and persist a queued scan.

    Raises HTTPException with client-safe detail. Does not enqueue;
    the router enqueues after commit so a worker never sees an
    uncommitted row.
    """
    settings = settings or default_settings
    guardrail_config = GuardrailConfig(allow_local_targets=settings.ALLOW_LOCAL_TARGETS)
    try:
        target = validate_target_url(
            payload.target_url, config=guardrail_config, resolver=resolver
        )
    except TargetValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.user_message) from exc

    domain_verified = False
    if not target.is_local_demo:
        domain_verified = is_domain_verified(db, user.id, target.hostname)
    try:
        policy_for_mode(
            payload.mode,
            domain_verified=domain_verified,
            is_local_demo=target.is_local_demo,
        )
    except PolicyViolation as exc:
        raise HTTPException(status_code=403, detail=exc.user_message) from exc

    load_profile: LoadProfile | None = None
    if payload.load_test is not None:
        if not target.is_local_demo and (not domain_verified or payload.mode.value != "full_chaos"):
            raise HTTPException(
                status_code=403,
                detail=(
                    "Load testing requires Full Chaos on a verified domain."
                ),
            )
        try:
            load_profile = payload.load_test.to_profile()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    _check_rate_limit(db, user, settings)
    _check_concurrency(db, user, settings)

    personas = payload.personas or [*ADVERSARIAL_PERSONAS, PersonaName.UX_AUDITOR]
    viewport_names = payload.viewports or ["desktop", "mobile"]
    # Validate the internal config now so a queued scan cannot fail
    # later on a config the API accepted.
    ScanConfig(
        target_url=target.url,
        mode=payload.mode,
        personas=personas,
        viewports=[_VIEWPORTS_BY_NAME[name] for name in viewport_names],
        max_pages=payload.max_pages,
    )

    credit_charged = not target.is_local_demo
    if credit_charged and not try_decrement_credit(db, user.id):
        db.rollback()
        raise HTTPException(
            status_code=402,
            detail="No scan credits remaining on your account.",
        )

    scan = Scan(
        user_id=user.id,
        target_url=target.url,
        mode=payload.mode.value,
        status="queued",
        checks_config={
            "max_pages": payload.max_pages,
            "personas": [p.value for p in personas],
            "viewports": viewport_names,
            "credit_charged": credit_charged,
            "is_local_demo": target.is_local_demo,
            "domain_verified": domain_verified,
            "hostname": target.hostname,
            "load_test": load_profile.to_dict() if load_profile else None,
            # Metadata only — the PRD text lives in its own column,
            # never duplicated into checks_config.
            "prd": (
                {
                    "provided": True,
                    "title": payload.prd_title,
                    "hostname": target.hostname,
                    "chars": len(payload.prd_text),
                    "source": "per_scan",
                }
                if payload.prd_text
                else None
            ),
        },
        prd_text=payload.prd_text,
        prd_title=payload.prd_title if payload.prd_text else None,
        prd_hostname=target.hostname if payload.prd_text else None,
        trace_logs=[],
    )
    db.add(scan)
    try:
        db.commit()
    except Exception:
        db.rollback()  # credit decrement rolls back with the insert
        raise
    db.refresh(scan)
    return scan


def mark_enqueue_failed(db: Session, scan: Scan) -> None:
    """Enqueue blew up after creation: fail the scan, refund credit."""
    scan.status = "failed"
    scan.completed_at = datetime.now(timezone.utc)
    scan.summary_verdict = "Scan could not be queued; credit refunded."
    refund_credit_once(db, scan)
    db.commit()


def fail_interrupted_scans(db: Session) -> int:
    """Fail scans a previous process left queued/running; refund once.

    Scans execute in-process (BackgroundTask), so any scan still in
    an active status at startup belongs to a process that died —
    container restart, deploy, crash. Without this sweep it would
    sit "running" forever, hold the user's concurrency slot, and
    keep the spent credit. Charged scans are refunded through the
    same once-only claim as every other failure path.

    Single-instance assumption: correct for the one-VM beta. When a
    real queue/worker lands, this sweep must only fail scans whose
    worker lease expired, not every active scan.
    """
    interrupted = (
        db.query(Scan).filter(Scan.status.in_(ACTIVE_STATUSES)).all()
    )
    now = datetime.now(timezone.utc)
    for scan in interrupted:
        charged = bool((scan.checks_config or {}).get("credit_charged"))
        scan.status = "failed"
        scan.completed_at = now
        scan.summary_verdict = (
            "Scan was interrupted by a server restart; credit refunded."
            if charged
            else "Scan was interrupted by a server restart. Please run it again."
        )
        refund_credit_once(db, scan)
    if interrupted:
        db.commit()
        logger.warning(
            "startup sweep failed %d interrupted scan(s)", len(interrupted)
        )
    return len(interrupted)


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


def _config_from_scan(scan: Scan) -> ScanConfig:
    checks = scan.checks_config or {}
    personas = [PersonaName(p) for p in checks.get("personas") or []]
    if not personas:
        personas = [*ADVERSARIAL_PERSONAS, PersonaName.UX_AUDITOR]
    viewports: list[Viewport] = [
        _VIEWPORTS_BY_NAME[name]
        for name in (checks.get("viewports") or ["desktop", "mobile"])
        if name in _VIEWPORTS_BY_NAME
    ] or [DESKTOP, MOBILE]
    return ScanConfig(
        target_url=scan.target_url,
        mode=ScanMode(scan.mode),
        personas=personas,
        viewports=viewports,
        max_pages=int(checks.get("max_pages") or 3),
    )


def make_rag_search(
    db: Session, user_id: str | None = None,
    hostname: str | None = None,
):
    """RAG lookup for citation enrichment, tenant-scoped.

    Searches platform knowledge (``standards``/``fixes``,
    user_id IS NULL) plus — when ``user_id`` AND ``hostname`` are
    given — that user's own ``prd`` documents saved for that exact
    hostname, and only theirs: another tenant's PRD, and a PRD
    saved for a different website, are never retrievable here.
    Legacy PRD chunks with no hostname are not used for any scan.
    Each side gets its own top-3 query so a strong platform match
    cannot crowd the user's document out of the candidate set (or
    vice versa); app.engine.enrich ranks the merged hits and labels
    the winner "standard" or "your_doc" (user doc wins only when
    clearly more relevant — see USER_DOC_MARGIN there).

    Imported lazily: embeddings pull fastembed, which the scan API
    must not require just to import. Any failure at call time
    propagates to enrich, which falls back to templates.
    """

    def search(query: str) -> list[dict[str, Any]]:
        from sqlalchemy import select

        from app.db.models import RagDocument
        from app.rag.embeddings import embed_query

        q_vec = embed_query(query)

        def top_pool(where_clause) -> list[dict[str, Any]]:
            stmt = (
                select(
                    RagDocument.namespace,
                    RagDocument.title,
                    RagDocument.source,
                    RagDocument.content,
                    RagDocument.user_id,
                    RagDocument.embedding.cosine_distance(q_vec).label(
                        "distance"
                    ),
                )
                .where(where_clause)
                .order_by("distance")
                .limit(12)
            )
            return [
                {
                    "namespace": row.namespace,
                    "title": row.title,
                    "source": row.source,
                    "content": row.content,
                    "user_id": row.user_id,
                    "citation_source": (
                        "your_doc" if row.user_id else "standard"
                    ),
                    "score": round(1.0 - float(row.distance), 4),
                }
                for row in db.execute(stmt).all()
            ]

        hits = top_pool(
            RagDocument.user_id.is_(None)
            & RagDocument.namespace.in_(("standards", "fixes"))
        )
        if user_id and hostname:
            hits += top_pool(
                (RagDocument.user_id == user_id)
                & (RagDocument.namespace == "prd")
                & (RagDocument.hostname == hostname.lower())
            )
        # Advanced RAG: BM25 keyword rerank over a synonym-rewritten
        # query (app.rag.advanced), measured in backend/rag_eval.
        from app.rag.advanced import hybrid_rank

        return hybrid_rank(query, hits, top_k=6)

    return search


def make_platform_rag_search(db: Session):
    """Back-compat alias: platform-only search (no user documents)."""
    return make_rag_search(db)


def prd_metadata(scan: Scan) -> dict[str, Any] | None:
    """Customer-safe PRD metadata for a scan (never the text)."""
    text = getattr(scan, "prd_text", None)
    if text:
        return {
            "provided": True,
            "title": getattr(scan, "prd_title", None),
            "hostname": getattr(scan, "prd_hostname", None),
            "chars": len(text),
            "source": "per_scan",
        }
    stored = (scan.checks_config or {}).get("prd")
    return stored if isinstance(stored, dict) else None


def prd_for_scan(
    db: Session, scan: Scan, hostname: str | None,
) -> tuple[str, str | None, str] | None:
    """(text, title, source) of the PRD that belongs to this scan.

    Per-scan text supplied at creation wins. Otherwise a saved PRD
    is used only when it was saved for this exact hostname by this
    tenant. Legacy global uploads (hostname NULL) and documents
    for other websites are never reused — that reuse is exactly
    what made coverage judge one site by another site's document.
    """
    text = (getattr(scan, "prd_text", None) or "").strip()
    if text:
        return text[:MAX_PRD_CHARS], getattr(scan, "prd_title", None), \
            "per_scan"
    if not scan.user_id or not hostname:
        return None
    from app.db.models import RagDocument

    rows = (
        db.query(RagDocument)
        .filter(
            RagDocument.user_id == scan.user_id,
            RagDocument.namespace == "prd",
            RagDocument.hostname == hostname.lower(),
        )
        .order_by(RagDocument.created_at)
        .limit(200)
        .all()
    )
    saved = "\n\n".join(row.content for row in rows).strip()
    if not saved:
        return None
    title = rows[0].title if rows else None
    return saved[:MAX_PRD_CHARS], title, "saved_for_domain"


# ---------------------------------------------------------------------------
# Vision clutter audit (unverified suggestions; never scored)
# ---------------------------------------------------------------------------


def _vision_candidates(
    outcome: ScanOutcome, storage_dir: Path
) -> list[tuple[Path, str | None]]:
    """Existing page screenshots, best first, deduped, contained.

    Verified findings' screenshots first (they are audited pages),
    then audit frames left in the scan storage dir (covers clean
    scans with no verified findings), then any other frame. Paths
    must resolve inside the scan's storage dir — screenshot paths
    are server-generated, and anything outside is not ours to read
    or send to a provider.
    """
    root = storage_dir.resolve()
    ordered: list[tuple[str, str | None]] = []
    for finding in outcome.verified_findings:
        if finding.screenshot_path:
            ordered.append((finding.screenshot_path, finding.page_url))
    if root.is_dir():
        frames = sorted(root.glob("evidence-*.jpg")) + sorted(
            p for p in root.glob("*.jpg")
            if not p.name.startswith("evidence-")) + sorted(
            root.glob("*.png"))  # pre-2026-12-26 PNG evidence
        ordered.extend((str(p), None) for p in frames)
    seen: set[Path] = set()
    candidates: list[tuple[Path, str | None]] = []
    for raw, page_url in ordered:
        try:
            path = Path(raw).resolve()
        except (OSError, RuntimeError):
            continue
        if path in seen or root not in path.parents:
            continue
        seen.add(path)
        candidates.append((path, page_url))
    return candidates


async def collect_vision_suggestions(
    outcome: ScanOutcome,
    *,
    storage_dir: str | Path,
    settings: Settings,
    analyzer: Callable[..., Awaitable[Any]] | None = None,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """Run the vision audit over <= MAX_VISION_IMAGES screenshots.

    Returns the trace entry persisted on the scan:
    ``{"type": "vision", "status": ok|partial|disabled|error|skipped,
    "reason": str, "images_attempted": int, "images_analyzed": int,
    "images": [...per-image status/reason...],
    "unverified_suggestions": [{title, detail, severity,
    severity_hint, verified: False, source, screenshot, page_url}]}``
    — the shape report/data.py, the PDF, and the scan-detail page
    already render. This function never raises and never touches
    findings, scores, or counts: quota/model/parse/timeout/missing
    key all land as a plain ``reason`` in the trace.
    """
    entry: dict[str, Any] = {
        "type": "vision",
        "status": "skipped",
        "reason": "",
        "images_attempted": 0,
        "images_analyzed": 0,
        "images": [],
        "unverified_suggestions": [],
    }
    try:
        coverage = outcome.coverage or {}
        if coverage.get("level") == "blocked":
            entry["reason"] = (
                "coverage blocked; no audited page screenshot to review"
            )
            return entry
        if timeout_s is None:
            timeout_s = float(
                getattr(settings, "VISION_TIMEOUT_S", DEFAULT_VISION_TIMEOUT_S)
                or DEFAULT_VISION_TIMEOUT_S
            )
        analyze = analyzer or analyze_screenshot
        suggestions: list[dict[str, Any]] = []
        seen_titles: set[str] = set()
        skip_reasons: list[str] = []
        for path, page_url in _vision_candidates(outcome, Path(storage_dir)):
            if entry["images_attempted"] >= MAX_VISION_IMAGES:
                break
            try:
                if not path.is_file():
                    skip_reasons.append(f"{path.name}: file missing")
                    continue
                if path.stat().st_size > MAX_SCREENSHOT_BYTES:
                    skip_reasons.append(
                        f"{path.name}: over "
                        f"{MAX_SCREENSHOT_BYTES // (1024 * 1024)}MB cap"
                    )
                    continue
                image_bytes = path.read_bytes()
            except OSError as exc:
                skip_reasons.append(f"{path.name}: unreadable ({type(exc).__name__})")
                continue
            entry["images_attempted"] += 1
            image_record: dict[str, Any] = {
                "screenshot": path.name,
                "page_url": page_url,
                "status": "error",
                "reason": "",
                "suggestions": 0,
            }
            try:
                result = analyze(image_bytes, settings=settings)
                if asyncio.iscoroutine(result):
                    result = await asyncio.wait_for(result, timeout=timeout_s)
            except TimeoutError:
                image_record["reason"] = (
                    f"vision call timed out after {timeout_s:g}s"
                )
                entry["images"].append(image_record)
                continue
            except Exception as exc:  # analyzer contract is no-raise; belt+braces
                logger.warning("vision audit raised: %s", type(exc).__name__)
                image_record["reason"] = (
                    f"vision call failed ({type(exc).__name__})"
                )
                entry["images"].append(image_record)
                continue
            payload = (
                result.to_dict() if hasattr(result, "to_dict") else dict(result)
            )
            image_record["status"] = str(payload.get("status") or "error")
            image_record["reason"] = str(payload.get("reason") or "")[:300]
            if image_record["status"] == "ok":
                entry["images_analyzed"] += 1
                for item in payload.get("unverified_suggestions") or []:
                    if not isinstance(item, dict):
                        continue
                    title = str(item.get("title") or "").strip()
                    if not title or title.lower() in seen_titles:
                        continue
                    seen_titles.add(title.lower())
                    hint = str(
                        item.get("severity_hint") or item.get("severity")
                        or "medium"
                    ).lower()
                    if hint not in ("low", "medium", "high"):
                        hint = "medium"
                    suggestions.append({
                        "title": title[:200],
                        "detail": str(item.get("detail") or "")[:600],
                        # Report view reads "severity"; vision calls it
                        # a hint. Carry both, labelled unverified.
                        "severity": hint,
                        "severity_hint": hint,
                        "verified": False,
                        "source": "vision_llm_unverified",
                        "screenshot": path.name,
                        "page_url": page_url,
                    })
                    image_record["suggestions"] += 1
                    if len(suggestions) >= MAX_VISION_SUGGESTIONS:
                        break
            entry["images"].append(image_record)
            if image_record["status"] == "disabled":
                break  # same flag/key/model answer for every image
            if len(suggestions) >= MAX_VISION_SUGGESTIONS:
                break
        entry["unverified_suggestions"] = suggestions
        statuses = [img["status"] for img in entry["images"]]
        if entry["images_attempted"] == 0:
            entry["status"] = "skipped"
            entry["reason"] = (
                "no usable page screenshots captured for this scan"
                + (f" ({'; '.join(skip_reasons[:3])})" if skip_reasons else "")
            )
        elif statuses and all(s == "disabled" for s in statuses):
            entry["status"] = "disabled"
            entry["reason"] = entry["images"][0]["reason"]
        elif entry["images_analyzed"] == entry["images_attempted"]:
            entry["status"] = "ok"
        elif entry["images_analyzed"]:
            entry["status"] = "partial"
            entry["reason"] = "; ".join(
                img["reason"] for img in entry["images"]
                if img["status"] != "ok" and img["reason"]
            )[:300]
        else:
            entry["status"] = "error"
            entry["reason"] = "; ".join(
                img["reason"] for img in entry["images"] if img["reason"]
            )[:300] or "vision audit failed"
        return entry
    except Exception as exc:  # a suggestion channel must never fail a scan
        logger.exception("vision audit collection failed")
        entry["status"] = "error"
        entry["reason"] = f"vision audit failed ({type(exc).__name__})"
        return entry


async def execute_scan(
    scan_id: str,
    *,
    session_factory: Callable[[], Session] | None = None,
    orchestrator: Callable[..., Awaitable[ScanOutcome]] | None = None,
    settings: Settings | None = None,
    vision_analyzer: Callable[..., Awaitable[Any]] | None = None,
    vision_timeout_s: float | None = None,
) -> None:
    """Run one queued scan to completion and persist the outcome.

    Only Verified 2/2 findings become Bug rows. Discarded candidates
    are recorded (capped) in trace_logs with their reasons so
    precision stays auditable. Failure before any page was audited
    refunds the credit; a partial/timeout scan that did work does not.
    """
    settings = settings or default_settings
    orchestrator = orchestrator or run_scan
    if session_factory is None:
        from app.db.database import SessionLocal

        if SessionLocal is None:
            logger.error("execute_scan %s: DATABASE_URL not configured", scan_id)
            return
        session_factory = SessionLocal

    db = session_factory()
    try:
        scan = db.query(Scan).filter(Scan.id == scan_id).first()
        if scan is None or scan.status not in ACTIVE_STATUSES:
            return
        scan.status = "running"
        trace: list[dict[str, Any]] = list(scan.trace_logs or [])
        trace.append(
            {"type": "progress", "stage": "starting", "message": "Scan started", "percent": 1}
        )
        scan.trace_logs = trace[-MAX_TRACE_ENTRIES:]
        db.commit()

        checks = scan.checks_config or {}
        # Re-derive trust facts at execution time: a domain verified
        # at creation could have been unverified since, and the local
        # exception must still be enabled on this server.
        domain_verified = False
        if scan.user_id and checks.get("hostname"):
            domain_verified = is_domain_verified(db, scan.user_id, str(checks["hostname"]))

        def on_progress(event: dict[str, Any]) -> None:
            trace.append({"type": "progress", **event})
            scan.trace_logs = trace[-MAX_TRACE_ENTRIES:]
            db.commit()

        storage_dir = str(Path(settings.SCAN_STORAGE_DIR) / scan.id)
        load_profile = None
        load_options = checks.get("load_test")
        if load_options:
            # Re-gate at execution time with fresh trust facts: a
            # domain unverified since creation loses load testing.
            if domain_verified or checks.get("is_local_demo"):
                try:
                    load_profile = LoadProfile(
                        kind=load_options.get("kind", "ramp"),
                        steps=tuple(load_options.get("steps") or (10, 25, 50, 100)),
                        step_duration_s=float(
                            load_options.get("step_duration_s") or 10.0
                        ),
                        paths=tuple(load_options.get("paths") or ("/",)),
                    )
                except (ValueError, TypeError):
                    logger.warning("scan %s: stored load profile invalid", scan_id)
                    load_profile = None
            else:
                trace.append(
                    {
                        "type": "load_test_skipped",
                        "reason": "domain no longer verified at execution time",
                    }
                )
        # Saved test account: only for a domain still verified at
        # execution time, decrypted in memory here and handed to
        # the engine. Never stored in checks_config/trace/report.
        # Safe Live on an unverified site never sees credentials.
        login_credentials = None
        credentials_unavailable = False
        if domain_verified and scan.user_id and checks.get("hostname"):
            try:
                saved = get_test_account_credentials(
                    db, scan.user_id, str(checks["hostname"]),
                    settings=settings,
                )
            except CredentialDecryptError:
                saved = None
                credentials_unavailable = True
            if saved is not None:
                login_credentials = TestAccountCredentials(
                    username=saved[0], password=saved[1],
                    login_url=saved[2],
                )
        try:
            outcome = await orchestrator(
                _config_from_scan(scan),
                domain_verified=domain_verified,
                guardrail_config=GuardrailConfig(
                    allow_local_targets=settings.ALLOW_LOCAL_TARGETS
                ),
                storage_dir=storage_dir,
                executable_path=settings.CHROMIUM_EXECUTABLE_PATH or None,
                progress=on_progress,
                load_profile=load_profile,
                # Tenant- and site-scoped: platform standards/fixes
                # + this user's PRD docs saved for this hostname
                # (never another tenant's, never another site's).
                rag_search=make_rag_search(
                    db, user_id=scan.user_id,
                    hostname=str(checks.get("hostname") or "") or None),
                live_dir=str(live_dir_for(scan.id, settings)),
                login_credentials=login_credentials,
                **({"credentials_unavailable": True} if credentials_unavailable else {}),
            )
        except (ScanExecutionError, PlaywrightNotInstalledError, BrowserLaunchError,
                TargetValidationError, PolicyViolation) as exc:
            # Failed before producing audited results: refund.
            logger.warning("scan %s failed before start: %s", scan_id, exc)
            scan.status = "failed"
            scan.completed_at = datetime.now(timezone.utc)
            detail = getattr(exc, "user_message", None) or str(exc)
            scan.summary_verdict = f"Scan failed before it could run: {detail}"[:500]
            trace.append({"type": "error", "message": str(exc)[:500]})
            scan.trace_logs = trace[-MAX_TRACE_ENTRIES:]
            refund_credit_once(db, scan)
            db.commit()
            return
        except Exception as exc:  # never leave a scan stuck "running"
            logger.exception("scan %s crashed", scan_id)
            scan.status = "failed"
            scan.completed_at = datetime.now(timezone.utc)
            scan.summary_verdict = "Scan failed with an internal error; credit refunded."
            trace.append({"type": "error", "message": f"{type(exc).__name__}: {exc}"[:500]})
            scan.trace_logs = trace[-MAX_TRACE_ENTRIES:]
            refund_credit_once(db, scan)
            db.commit()
            return

        for finding in outcome.verified_findings:
            db.add(
                Bug(
                    scan_id=scan.id,
                    persona=finding.persona.value,
                    title=finding.title,
                    severity=finding.severity.value,
                    category=finding.category.value,
                    verified_2_of_2=True,
                    viewport=finding.viewport,
                    repro_steps=list(finding.repro_steps),
                    screenshot_path=finding.screenshot_path,
                    rag_citation=finding.rag_citation,
                    fix_snippet=finding.fix_snippet,
                    playwright_script=None,  # Phase 6 export
                )
            )
            # Bug has no evidence column yet (Phase 6 migration);
            # keep the evidence auditable in the trace, capped.
            trace.append(
                {
                    "type": "bug_evidence",
                    "persona": finding.persona.value,
                    "title": finding.title,
                    "page_url": finding.page_url,
                    "selector": finding.selector,
                    # standard | your_doc | template (see enrich.py);
                    # stored in trace JSON, not a Bug column — the
                    # schema is create_all-only, no migrations.
                    "citation_source": (finding.evidence or {}).get(
                        "citation_source"
                    ),
                    "evidence": finding.evidence,
                }
            )
        for discarded in outcome.discarded[:MAX_DISCARDED_TRACE]:
            trace.append(
                {
                    "type": "discarded",
                    "persona": discarded.finding.persona.value,
                    "title": discarded.finding.title,
                    "reproductions": discarded.reproductions,
                    "reason": discarded.discarded_reason,
                }
            )
        if len(outcome.discarded) > MAX_DISCARDED_TRACE:
            trace.append(
                {
                    "type": "discarded_overflow",
                    "count": len(outcome.discarded) - MAX_DISCARDED_TRACE,
                }
            )
        # Blocked coverage (root blocked, 0 pages audited): we did
        # no work the customer can use, so the credit returns.
        # Limited coverage did real work — no refund.
        coverage = outcome.coverage or {}
        if (coverage.get("level") == "blocked"
                and not coverage.get("pages_audited")):
            if refund_credit_once(db, scan):
                trace.append({"type": "credit_refunded",
                              "reason": "coverage_blocked"})
        # Vision clutter audit: <=2 screenshots, unverified
        # suggestions into their own trace entry. Runs after
        # verification/scoring, cannot affect either, and any
        # failure is recorded as a reason — never a failed scan.
        trace.append(
            await collect_vision_suggestions(
                outcome,
                storage_dir=storage_dir,
                settings=settings,
                analyzer=vision_analyzer,
                timeout_s=vision_timeout_s,
            )
        )
        # Requirement coverage: this scan's own PRD becomes the
        # test plan — the text supplied at creation for this
        # target, or a saved PRD for this exact hostname. Never a
        # global document reused across sites. Failure here never
        # fails the scan; absence of a PRD skips the section.
        try:
            hostname = str(checks.get("hostname") or "") or None
            prd = prd_for_scan(db, scan, hostname)
            if prd is not None:
                from app.requirements.core import (
                    evaluate_coverage, extract_criteria)

                prd_text, prd_title, prd_source = prd
                criteria, meta = await asyncio.to_thread(
                    extract_criteria, prd_text, settings=settings)
                if criteria:
                    trace.append(evaluate_coverage(
                        criteria,
                        verified_findings=[
                            {"title": f.title,
                             "persona": f.persona.value,
                             "evidence": f.evidence}
                            for f in outcome.verified_findings
                        ],
                        persona_outcomes=outcome.persona_outcomes,
                        pages_visited=outcome.pages_visited,
                        load_ran=outcome.load_result is not None,
                        extraction_meta=meta,
                        prd={
                            "title": prd_title,
                            "hostname": hostname,
                            "chars": len(prd_text),
                            "source": prd_source,
                        },
                    ))
        except Exception:
            logger.exception(
                "requirement coverage failed for scan %s", scan_id)
        try:
            from app.triage.core import triage_findings

            if outcome.verified_findings:
                trace.append(await asyncio.to_thread(
                    triage_findings,
                    [{"title": f.title, "persona": f.persona.value,
                      "severity": f.severity.value,
                      "evidence": f.evidence,
                      "repro_steps": f.repro_steps,
                      "fix_snippet": f.fix_snippet}
                     for f in outcome.verified_findings],
                    settings=settings,
                ))
        except Exception:
            logger.exception("triage failed for scan %s", scan_id)
        trace.append({"type": "outcome", **outcome.summary_dict()})
        if outcome.persona_debug_dict():
            trace.append({
                "type": "persona_debug",
                "debug": outcome.persona_debug_dict(),
            })
        scan.trace_logs = trace[-MAX_TRACE_ENTRIES:]
        scan.status = outcome.status  # completed | partial_timeout
        scan.health_score = outcome.health_score
        scan.clarity_score = outcome.clarity_score
        scan.breaking_point_vus = outcome.breaking_point_vus
        scan.p95_latency_ms = outcome.p95_latency_ms
        scan.error_rate = outcome.error_rate
        scan.completed_at = datetime.now(timezone.utc)
        scan.summary_verdict = outcome.summary_verdict or (
            f"{len(outcome.verified_findings)} verified issue "
            f"group(s) across {len(outcome.pages_visited)} page(s); "
            f"{len(outcome.discarded)} candidate group(s) discarded "
            "by 2/2 verification. Health reflects functional checks "
            "on audited pages only."
        )
        db.commit()
    finally:
        # Live frames are for watching, not keeping: delete on any
        # terminal path (completed, failed, crashed).
        live_dir = live_dir_for(scan_id, settings)
        if live_dir is not None:
            shutil.rmtree(live_dir, ignore_errors=True)
        db.close()


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------


def serialize_bug(bug: Bug) -> dict[str, Any]:
    return {
        "id": bug.id,
        "persona": bug.persona,
        "title": bug.title,
        "severity": bug.severity,
        "category": bug.category,
        "verified_2_of_2": bug.verified_2_of_2,
        "viewport": bug.viewport,
        "repro_steps": bug.repro_steps or [],
        # Never leak the server filesystem path to clients; the
        # evidence image is served through the report/PDF only.
        "screenshot_path": (
            Path(bug.screenshot_path).name if bug.screenshot_path else None),
        "has_screenshot": bool(bug.screenshot_path),
        "rag_citation": bug.rag_citation,
        # Filled from the bug_evidence trace in serialize_scan;
        # Bug has no such column (create_all-only schema).
        "citation_source": getattr(bug, "citation_source", None),
        "fix_snippet": bug.fix_snippet,
        "created_at": bug.created_at.isoformat() if bug.created_at else None,
    }


def serialize_scan(scan: Scan, *, include_bugs: bool = False,
                   db: Session | None = None) -> dict[str, Any]:
    trace = scan.trace_logs or []
    progress = next(
        (entry for entry in reversed(trace) if entry.get("type") == "progress"),
        None,
    )
    # Coverage honesty (full|limited|blocked + counts + reason),
    # persisted in the outcome trace entry. None for scans that ran
    # before coverage tracking existed — frontend treats null as
    # "unknown", never as full.
    outcome_entry = next(
        (entry for entry in reversed(trace)
         if isinstance(entry, dict) and entry.get("type") == "outcome"),
        {},
    )
    coverage = outcome_entry.get("coverage")
    if not isinstance(coverage, dict):
        coverage = None
    # Per-persona outcomes incl. zero-result reasons; [] on scans
    # that ran before this existed (frontend hides the section).
    persona_outcomes = outcome_entry.get("persona_outcomes")
    if not isinstance(persona_outcomes, list):
        persona_outcomes = []
    data: dict[str, Any] = {
        "id": scan.id,
        "target_url": scan.target_url,
        "mode": scan.mode,
        "status": scan.status,
        "checks_config": {
            key: (scan.checks_config or {}).get(key)
            for key in (
                "max_pages", "personas", "viewports", "is_local_demo",
                "load_test",
            )
        },
        "health_score": scan.health_score,
        "clarity_score": scan.clarity_score,
        "breaking_point_vus": scan.breaking_point_vus,
        "p95_latency_ms": scan.p95_latency_ms,
        "error_rate": scan.error_rate,
        "summary_verdict": scan.summary_verdict,
        "credit_refunded": bool(getattr(scan, "credit_refunded", False)),
        "live": (
            read_live_meta(live_dir_for(scan.id))
            if scan.status in ACTIVE_STATUSES and live_dir_for(scan.id)
            else None
        ),
        "coverage": coverage,
        "mode_checks": scope_rows(coverage),
        "persona_outcomes": persona_outcomes,
        "triage": next(
            (entry for entry in reversed(trace)
             if isinstance(entry, dict)
             and entry.get("type") == "triage"),
            None,
        ),
        # PRD metadata only (title/hostname/size/source); the text
        # itself is never returned. requirement_coverage below
        # carries per-criterion pass/fail/not_tested + source
        # quotes extracted from that document.
        "prd": prd_metadata(scan),
        "requirement_coverage": next(
            (entry for entry in reversed(trace)
             if isinstance(entry, dict)
             and entry.get("type") == "requirement_coverage"),
            None,
        ),
        "progress": progress,
        "created_at": scan.created_at.isoformat() if scan.created_at else None,
        "completed_at": scan.completed_at.isoformat() if scan.completed_at else None,
    }
    if include_bugs:
        bugs = sorted(scan.bugs, key=lambda b: b.created_at or datetime.min.replace(tzinfo=timezone.utc))
        serialized = [serialize_bug(bug) for bug in bugs]
        # citation_source lives in bug_evidence trace entries,
        # matched by (persona, title) in order — same join as
        # report/data.py. Unverified vision suggestions are exposed
        # separately, never merged into bugs.
        from collections import defaultdict, deque

        labels: dict[tuple[str, str], deque] = defaultdict(deque)
        vision_entry: dict[str, Any] = {}
        for entry in trace:
            if not isinstance(entry, dict):
                continue
            if entry.get("type") == "bug_evidence":
                label = entry.get("citation_source") or (
                    (entry.get("evidence") or {}).get("citation_source")
                    if isinstance(entry.get("evidence"), dict)
                    else None
                )
                labels[(str(entry.get("persona")), str(entry.get("title")))].append(
                    label if label in ("standard", "your_doc", "template") else None
                )
            elif entry.get("type") == "vision":
                vision_entry = entry
        for bug_dict in serialized:
            queue = labels.get((bug_dict["persona"], bug_dict["title"]))
            if queue:
                bug_dict["citation_source"] = queue.popleft()
        data["bugs"] = serialized
        data["unverified_suggestions"] = (
            vision_entry.get("unverified_suggestions") or []
        )
        data["vision"] = (
            {
                "status": vision_entry.get("status"),
                "reason": vision_entry.get("reason") or "",
                "images_attempted": vision_entry.get("images_attempted", 0),
                "images_analyzed": vision_entry.get("images_analyzed", 0),
            }
            if vision_entry
            else None
        )
        data["discarded"] = [
            entry for entry in trace if entry.get("type") in ("discarded", "discarded_overflow")
        ]
        data["regression"] = None
        if db is not None and scan.status in ("completed",
                                              "partial_timeout"):
            try:
                from app.scans.regression import compare_scans

                previous = (
                    db.query(Scan)
                    .filter(Scan.user_id == scan.user_id,
                            Scan.target_url == scan.target_url,
                            Scan.id != scan.id,
                            Scan.status.in_(("completed",
                                             "partial_timeout")),
                            Scan.created_at < scan.created_at)
                    .order_by(Scan.created_at.desc())
                    .first()
                )
                if previous is not None:
                    data["regression"] = compare_scans(
                        [{"persona": b.persona, "title": b.title}
                         for b in scan.bugs],
                        [{"persona": b.persona, "title": b.title}
                         for b in previous.bugs],
                        previous_scan_id=previous.id,
                        previous_completed_at=(
                            previous.completed_at.isoformat()
                            if previous.completed_at else None),
                    )
            except Exception:
                logger.exception("regression compare failed")
    return data


def get_own_scan(db: Session, user_id: str, scan_id: str) -> Scan:
    scan = (
        db.query(Scan)
        .filter(Scan.id == scan_id, Scan.user_id == user_id)
        .first()
    )
    if scan is None:
        # 404 for both missing and someone else's scan: no leak.
        raise HTTPException(status_code=404, detail="Scan not found")
    return scan


def list_own_scans(
    db: Session, user_id: str, *, limit: int = 20, offset: int = 0
) -> tuple[list[Scan], int]:
    query = db.query(Scan).filter(Scan.user_id == user_id)
    total = query.count()
    rows = (
        query.order_by(Scan.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return rows, total
