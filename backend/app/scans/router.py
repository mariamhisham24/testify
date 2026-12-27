"""Scan endpoints. Every route requires auth and is tenant-scoped."""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.auth.security import get_current_user
from app.db.database import get_db
from app.db.models import User
from app.scans import service
from app.scans.service import ScanCreateRequest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/scans", tags=["scans"])


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def create_scan(
    payload: ScanCreateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    scan = service.create_scan(db, current_user, payload)
    try:
        service.scan_queue.enqueue(background_tasks, scan.id)
    except Exception as exc:
        logger.exception("failed to enqueue scan %s", scan.id)
        service.mark_enqueue_failed(db, scan)
        raise HTTPException(
            status_code=500,
            detail="Scan could not be queued; your credit was refunded.",
        ) from exc
    return {
        "id": scan.id,
        "status": scan.status,
        "target_url": scan.target_url,
        "mode": scan.mode,
        # Per-scan PRD metadata (never the text itself).
        "prd": service.prd_metadata(scan),
        "created_at": scan.created_at.isoformat() if scan.created_at else None,
    }


@router.get("")
def list_scans(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    rows, total = service.list_own_scans(
        db, current_user.id, limit=limit, offset=offset
    )
    return {
        "scans": [service.serialize_scan(scan) for scan in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{scan_id}")
def get_scan(
    scan_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    scan = service.get_own_scan(db, current_user.id, scan_id)
    return service.serialize_scan(scan, include_bugs=True, db=db)


@router.get("/{scan_id}/live-frame")
def get_live_frame(
    scan_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FileResponse:
    """Latest live-view frame. Tenant-scoped like every scan read:
    another user's scan is a 404, and so is "no frame yet"."""
    scan = service.get_own_scan(db, current_user.id, scan_id)
    live_dir = service.live_dir_for(scan.id)
    frame_path = live_dir / "latest.jpg" if live_dir else None
    if frame_path is None or not frame_path.is_file():
        raise HTTPException(status_code=404, detail="No live frame yet")
    meta = service.read_live_meta(live_dir) or {}
    return FileResponse(
        frame_path,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store",
            "X-Live-Frame": str(meta.get("frame", "")),
        },
    )
