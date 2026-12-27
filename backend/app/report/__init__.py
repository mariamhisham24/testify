"""Phase 6: PDF report + developer exports.

- ``data``     — normalize ScanOutcome / persisted Scan+Bug+trace
- ``annotate`` — Pillow red-box (or honest banner) screenshots
- ``pdf``      — ReportLab customer report
- ``exports``  — Playwright scripts, GitHub issues, JSON
- ``router``   — tenant-scoped download endpoints
"""

from app.report.data import report_from_outcome, report_from_scan
from app.report.pdf import generate_report_pdf

__all__ = ["generate_report_pdf", "report_from_outcome", "report_from_scan"]
