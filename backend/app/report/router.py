"""Report download endpoints. Auth + tenant scope on every route:
another user's scan/bug id is a 404, never a 403 (no existence leak).

PDFs are generated on demand and streamed from memory — nothing
is cached on disk (2026-12-26 storage round). Screenshot reads go
through storage containment in
``app.report.pdf`` — a poisoned path on a Bug row cannot read
arbitrary files.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from sqlalchemy.orm import Session

from app.auth.security import get_current_user
from app.config import settings as default_settings
from app.db.database import get_db
from app.db.models import User
from app.report.data import report_from_scan
from app.report.exports import (
    ci_summary,
    combined_issues_markdown,
    github_issue_markdown,
    json_export,
    playwright_script,
    sarif_export,
)
from app.report.pdf import generate_report_pdf_bytes
from app.scans import service as scans_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/scans", tags=["reports"])

_FINISHED = ("completed", "partial_timeout")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _own_finished_scan(db: Session, user: User, scan_id: str):
    scan = scans_service.get_own_scan(db, user.id, scan_id)  # 404 if not own
    if scan.status not in _FINISHED:
        raise HTTPException(
            status_code=409,
            detail=f"Scan is {scan.status}; report is available when it finishes.",
        )
    return scan


@router.get("/{scan_id}/report.pdf")
def download_report_pdf(
    scan_id: str,
    lang: str = "en",
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Response:
    scan = _own_finished_scan(db, current_user, scan_id)
    report = report_from_scan(scan)
    # Report language follows the UI language (?lang=ar for the
    # fully Arabic RTL report); anything else is English.
    report["lang"] = "ar" if str(lang).lower().startswith("ar") else "en"
    try:
        pdf_bytes, _info = generate_report_pdf_bytes(
            report,
            storage_root=default_settings.SCAN_STORAGE_DIR,
        )
    except Exception as exc:
        logger.exception("report generation failed for scan %s", scan.id)
        raise HTTPException(
            status_code=500,
            detail="Report generation failed; the scan results are "
                   "still available via the API.",
        ) from exc
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition":
                f'attachment; filename="testify-report-{str(scan.id)[:8]}.pdf"'
        },
    )


@router.get("/{scan_id}/export.json")
def download_export_json(
    scan_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> JSONResponse:
    scan = _own_finished_scan(db, current_user, scan_id)
    return JSONResponse(
        json_export(report_from_scan(scan)),
        headers={
            "Content-Disposition":
                f'attachment; filename="testify-scan-{str(scan.id)[:8]}.json"'
        },
    )


@router.get("/{scan_id}/export.sarif")
def download_export_sarif(
    scan_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> JSONResponse:
    scan = _own_finished_scan(db, current_user, scan_id)
    return JSONResponse(
        sarif_export(report_from_scan(scan)),
        media_type="application/sarif+json",
        headers={
            "Content-Disposition":
                f'attachment; filename="testify-scan-{str(scan.id)[:8]}.sarif"'
        },
    )


@router.get("/{scan_id}/ci.json")
def download_ci_summary(
    scan_id: str,
    max_critical_high: int = 0,
    min_health: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> JSONResponse:
    scan = _own_finished_scan(db, current_user, scan_id)
    return JSONResponse(ci_summary(
        report_from_scan(scan),
        max_critical_high=max(0, min(max_critical_high, 1000)),
        min_health=min_health,
    ))


@router.get("/{scan_id}/issues.md")
def download_issues_markdown(
    scan_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PlainTextResponse:
    scan = _own_finished_scan(db, current_user, scan_id)
    return PlainTextResponse(
        combined_issues_markdown(report_from_scan(scan)),
        media_type="text/markdown",
        headers={
            "Content-Disposition":
                f'attachment; filename="testify-issues-{str(scan.id)[:8]}.md"'
        },
    )


@router.get("/{scan_id}/bugs/{bug_id}/playwright.ts")
def download_playwright_script(
    scan_id: str,
    bug_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PlainTextResponse:
    scan = _own_finished_scan(db, current_user, scan_id)
    report = report_from_scan(scan)
    finding = next(
        (f for f in report["findings"] if str(f.get("id")) == bug_id), None)
    if finding is None:
        raise HTTPException(status_code=404, detail="Bug not found")
    return PlainTextResponse(
        playwright_script(finding, target_url=report.get("target_url")),
        media_type="text/typescript",
        headers={
            "Content-Disposition":
                f'attachment; filename="testify-{bug_id[:8]}.spec.ts"'
        },
    )


@router.get("/{scan_id}/bugs/{bug_id}/issue.md")
def download_bug_issue_markdown(
    scan_id: str,
    bug_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PlainTextResponse:
    scan = _own_finished_scan(db, current_user, scan_id)
    report = report_from_scan(scan)
    finding = next(
        (f for f in report["findings"] if str(f.get("id")) == bug_id), None)
    if finding is None:
        raise HTTPException(status_code=404, detail="Bug not found")
    return PlainTextResponse(
        github_issue_markdown(finding, target_url=report.get("target_url")),
        media_type="text/markdown",
        headers={
            "Content-Disposition":
                f'attachment; filename="testify-issue-{bug_id[:8]}.md"'
        },
    )
