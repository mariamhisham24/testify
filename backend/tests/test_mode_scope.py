import asyncio

import pytest

from app.engine.scope import mode_checks, scope_rows


def scope(actions=(), **overrides):
    opts = dict(safe=False, blocked=False, capped=False, limited=False,
                authenticated=None, unavailable=False, load_status="off")
    opts.update(overrides)
    return mode_checks(set(actions), {"INPUT_FUZZER", "DOUBLE_CLICKER"}, **opts)


def test_safe_records_inputs_without_claiming_submission():
    codes = scope(["input"], safe=True, load_status="safe")
    assert codes["input"] == "ran"
    assert {codes[k] for k in ("submit", "checkout", "double", "load")} == {"safe"}
    assert codes["nav"] == "disabled"


def test_full_permission_is_not_execution():
    codes = scope(["checked_double", "input_failed"], authenticated=False)
    assert codes["double"] == "missing"
    assert codes["checkout"] == "unknown"
    assert codes["input"] == "failed"
    assert codes["login"] == "login_failed"
    assert codes["load"] == "off"
    assert scope(blocked=True)["input"] == "blocked"
    assert scope(capped=True)["double"] == "gate"
    assert scope(limited=True)["submit"] == "limit"


def test_scope_is_bilingual_and_legacy_safe():
    assert scope_rows({}) == scope_rows(None) == []
    rows = scope_rows({"mode_checks": {"extra": "ran", "login": [], "load": "stopped"}})
    assert len(rows) == 1 and rows[0]["status"] == "stopped"
    assert rows[0]["reason"]["ar"] and rows[0]["reason"]["en"]


def test_verified_safe_rejects_load_before_browser():
    from app.engine.orchestrator import run_scan, PolicyViolation, LoadProfile, ScanConfig
    with pytest.raises(PolicyViolation, match="Full Chaos"):
        asyncio.run(run_scan(
            ScanConfig(target_url="https://example.com/"), domain_verified=True,
            load_profile=LoadProfile(steps=(5,), step_duration_s=0.5),
            resolver=lambda host, port: ["93.184.216.34"],
        ))


@pytest.mark.parametrize("lang", ["ar", "en"])
def test_scope_reaches_json_and_pdf(lang):
    from test_engine_orchestrator import run_fake_scan
    from app.report.data import report_from_outcome
    from app.report.pdf import generate_report_pdf_bytes
    outcome, _ = run_fake_scan()
    report = report_from_outcome(outcome)
    report["lang"] = lang
    checks = {row["key"]: row["status"] for row in report["mode_checks"]}
    assert checks["ux"] == "ran" and checks["load"] == "off"
    combined = report_from_outcome(outcome, load_section={"total_requests": 12, "aborted": True})
    assert next(row for row in combined["mode_checks"] if row["key"] == "load")["status"] == "stopped"
    assert outcome.coverage["mode_checks"]["load"] == "off"
    pdf, _ = generate_report_pdf_bytes(report)
    assert pdf.startswith(b"%PDF")


def test_internal_exception_and_arabic_labels():
    from test_engine_orchestrator import run_fake_scan
    from app.report.data import report_from_outcome
    from app.report.i18n import translate_finding_title
    outcome, _ = run_fake_scan()
    assert report_from_outcome(outcome)["internal_test"] is True
    outcome.is_local_demo = False
    assert report_from_outcome(outcome)["internal_test"] is False
    for title in (
        "Layout breaks at 360px device width: page scrolls sideways by 20px",
        "Text cut off at 200% text size on 1 element(s) (font scaling)",
    ):
        assert "ب" in translate_finding_title(title) or "النص" in translate_finding_title(title)
