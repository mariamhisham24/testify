"""Artifact retention cleanup, run once at backend startup.

Scan screenshots and report inputs live under
``SCAN_STORAGE_DIR/<scan_id>/``; live-view frames under
``SCAN_STORAGE_DIR/live/<scan_id>/`` (deleted at scan end — anything
left there is an orphan from a crash); captured account emails under
``EMAIL_OUTBOX_DIR`` (local proof only, never used in production).

Policy: scan artifact directories older than
``ARTIFACT_RETENTION_DAYS`` are deleted (the scan row and findings
stay in the database; only files go, so old PDF downloads lose their
screenshots after the retention window — that trade-off is stated in
the privacy copy's retention line), orphaned live frames older than
``LIVE_FRAME_RETENTION_HOURS``, and outbox captures older than the
artifact window.

Safety: only direct children of the configured roots with
scan-id-shaped names are touched, symlinks are never followed or
deleted, and nothing outside the two configured directories can be
reached. Deletion failures are counted, not raised — retention must
never stop the API from booting.
"""

from __future__ import annotations

import logging
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import Settings

logger = logging.getLogger(__name__)

_SCAN_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")


def _is_old(path: Path, cutoff: datetime) -> bool:
    try:
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    except OSError:
        return False
    return mtime < cutoff


def _sweep_dirs(root: Path, cutoff: datetime, *, skip: frozenset[str]) -> int:
    """Delete old scan-id-shaped child directories of ``root``."""
    removed = 0
    if not root.is_dir():
        return 0
    resolved_root = root.resolve()
    for child in root.iterdir():
        if child.name in skip or not _SCAN_ID_RE.match(child.name):
            continue
        if child.is_symlink() or not child.is_dir():
            continue
        if child.resolve().parent != resolved_root:
            continue
        if not _is_old(child, cutoff):
            continue
        try:
            shutil.rmtree(child)
            removed += 1
        except OSError:
            logger.warning("retention: could not remove %s", child, exc_info=True)
    return removed


def _sweep_outbox(root: Path, cutoff: datetime) -> int:
    removed = 0
    if not root.is_dir():
        return 0
    for child in root.iterdir():
        if child.is_symlink() or not child.is_file() or child.suffix != ".json":
            continue
        if not _is_old(child, cutoff):
            continue
        try:
            child.unlink()
            removed += 1
        except OSError:
            logger.warning("retention: could not remove %s", child, exc_info=True)
    return removed


def cleanup_old_artifacts(
    cfg: Settings, *, now: datetime | None = None
) -> dict[str, int]:
    """Run one retention sweep; returns removal counts by kind."""
    moment = now or datetime.now(timezone.utc)
    artifact_cutoff = moment - timedelta(days=cfg.ARTIFACT_RETENTION_DAYS)
    live_cutoff = moment - timedelta(hours=cfg.LIVE_FRAME_RETENTION_HOURS)
    scan_root = Path(cfg.SCAN_STORAGE_DIR)
    counts = {
        "scan_artifact_dirs": _sweep_dirs(
            scan_root, artifact_cutoff,
            skip=frozenset({"live", "reports", "benchmark"})
        ),
        # Legacy cached PDFs (pre-2026-12-26 reports were cached
        # under scans/reports/<scan_id>/; new downloads stream
        # on demand and write nothing). Sweep those per-scan dirs
        # on the same window so the cache cannot grow forever.
        "report_cache_dirs": _sweep_dirs(
            scan_root / "reports", artifact_cutoff, skip=frozenset()
        ),
        "live_frame_dirs": _sweep_dirs(
            scan_root / "live", live_cutoff, skip=frozenset()
        ),
        "outbox_files": _sweep_outbox(Path(cfg.EMAIL_OUTBOX_DIR), artifact_cutoff),
    }
    if any(counts.values()):
        logger.info("retention sweep removed %s", counts)
    return counts
