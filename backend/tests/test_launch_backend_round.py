"""Launch round (2026-12-27): per-scan PRD, JSON export hygiene,
compact PDF scope table.

PRD rules under test: text supplied at scan creation is tied to
that target hostname and judged only for that scan; a saved PRD
applies only to its own hostname; legacy global uploads (no
hostname) and other tenants' documents are never reused; the PRD
text itself is never echoed, while per-criterion
pass/fail/not_tested + source quotes reach scan results and
report data.
"""

import asyncio
import json

import pytest
from fastapi import HTTPException
from pgvector.sqlalchemy import Vector
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@compiles(JSONB, "sqlite")
def _jsonb_as_json(_type, _compiler, **_kw):
    return "JSON"


@compiles(Vector, "sqlite")
def _vector_as_text(_type, _compiler, **_kw):
    return "TEXT"


from app.config import Settings  # noqa: E402
from app.db.database import Base  # noqa: E402
from app.db.models import Bug, Domain, RagDocument, Scan, User  # noqa: E402
from app.engine.guardrails import ValidatedTarget  # noqa: E402
from app.engine.orchestrator import ScanOutcome  # noqa: E402
from app.engine.schemas import (  # noqa: E402
    Finding, FindingCategory, PersonaName, Severity)
from app.rag.router import RagUploadRequest, normalize_prd_hostname  # noqa: E402
from app.report.data import report_from_scan  # noqa: E402
from app.report.exports import json_export, strip_internal_retrieval  # noqa: E402
from app.report.pdf import _scope_groups  # noqa: E402
from app.scans import service as scans_service  # noqa: E402
from app.scans.service import (  # noqa: E402
    MAX_PRD_CHARS, ScanCreateRequest, create_scan, get_own_scan,
    prd_for_scan, prd_metadata, serialize_scan)

PRD = (
    "- Every product image must have alt text.\n"
    "- The checkout total must show before payment.\n"
    "- Users must receive a loyalty badge after ten orders.\n"
)


@pytest.fixture()
def env(monkeypatch, tmp_path):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[
        User.__table__, Domain.__table__, Scan.__table__,
        Bug.__table__, RagDocument.__table__])
    Session = sessionmaker(bind=engine, autoflush=False)
    db = Session()
    alice = User(email="alice@example.com", full_name="Alice",
                 password_hash="x", credits_remaining=10)
    bob = User(email="bob@example.com", full_name="Bob",
               password_hash="x", credits_remaining=10)
    db.add_all([alice, bob])
    db.commit()
    ids = {"alice": alice.id, "bob": bob.id}
    db.close()

    settings = Settings(
        _env_file=None, ENVIRONMENT="test",
        SCAN_STORAGE_DIR=str(tmp_path / "scans"),
        MAX_CONCURRENT_SCANS_PER_USER=10,
        MAX_CONCURRENT_SCANS_GLOBAL=10,
        SCAN_RATE_LIMIT_FREE_PER_HOUR=50)

    def fake_validate(url, *, config=None, resolver=None):
        host = url.split("/")[2] if "://" in url else "example.com"
        return ValidatedTarget(
            url=url, scheme="https", hostname=host, port=443,
            resolved_ips=("93.184.216.34",), is_local_demo=False)

    monkeypatch.setattr(scans_service, "validate_target_url",
                        fake_validate)
    return {"Session": Session, "ids": ids, "settings": settings,
            "tmp_path": tmp_path}


def _user(env, name="alice"):
    db = env["Session"]()
    user = db.query(User).filter(User.id == env["ids"][name]).first()
    db.expunge(user)
    db.close()
    return user


# ------------------------------------------------------------------- PRD in

def test_prd_text_validation_limits():
    ok = ScanCreateRequest(
        target_url="https://shop.example.com/", prd_text=PRD,
        prd_title="Shop PRD")
    assert ok.prd_text.strip().startswith("- Every")
    # Empty / whitespace means "no PRD", not an error.
    assert ScanCreateRequest(
        target_url="https://x.example.com/", prd_text="   "
    ).prd_text is None
    with pytest.raises(ValidationError):
        ScanCreateRequest(target_url="https://x.example.com/",
                          prd_text="short")
    with pytest.raises(ValidationError):
        ScanCreateRequest(target_url="https://x.example.com/",
                          prd_text="x" * (MAX_PRD_CHARS + 1))


def test_create_scan_ties_prd_to_target_and_never_echoes(env):
    db = env["Session"]()
    scan = create_scan(
        db, _user(env),
        ScanCreateRequest(
            target_url="https://shop.example.com/",
            prd_text=PRD, prd_title="Shop PRD"),
        settings=env["settings"])
    assert scan.prd_hostname == "shop.example.com"
    assert scan.prd_title == "Shop PRD"
    assert scan.prd_text.strip() == PRD.strip()
    # checks_config carries metadata only, never the document.
    assert PRD.strip() not in json.dumps(scan.checks_config)
    assert scan.checks_config["prd"]["source"] == "per_scan"
    detail = serialize_scan(scan, include_bugs=True)
    assert detail["prd"] == {
        "provided": True, "title": "Shop PRD",
        "hostname": "shop.example.com", "chars": len(PRD.strip()),
        "source": "per_scan"}
    assert PRD.strip() not in json.dumps(detail)
    # Tenant isolation: Bob cannot read Alice's scan (404).
    with pytest.raises(HTTPException) as caught:
        get_own_scan(db, env["ids"]["bob"], scan.id)
    assert caught.value.status_code == 404
    db.close()


def test_prd_for_scan_never_reuses_other_site_or_legacy(env):
    db = env["Session"]()
    alice, bob = env["ids"]["alice"], env["ids"]["bob"]

    def doc(user_id, hostname, content, title="Doc"):
        db.add(RagDocument(
            user_id=user_id, namespace="prd", hostname=hostname,
            title=title, source="upload", content=content,
            embedding=[0.0] * 384))

    doc(alice, "other.example.com", "- Other site must do X thing.")
    doc(alice, None, "- Legacy global must do Y thing.")
    doc(bob, "shop.example.com", "- Bob doc must do Z thing.")
    db.commit()

    scan = Scan(user_id=alice, target_url="https://shop.example.com/",
                mode="safe_live", status="queued", checks_config={},
                trace_logs=[])
    db.add(scan)
    db.commit()
    # Other site / legacy global / other tenant: none apply.
    assert prd_for_scan(db, scan, "shop.example.com") is None

    doc(alice, "shop.example.com", PRD, title="Shop PRD")
    db.commit()
    text, title, source = prd_for_scan(db, scan, "shop.example.com")
    assert text.strip() == PRD.strip()
    assert (title, source) == ("Shop PRD", "saved_for_domain")

    # Per-scan text wins over the saved document.
    scan.prd_text = "- Per scan must have alt text everywhere."
    scan.prd_title = "This scan"
    scan.prd_hostname = "shop.example.com"
    db.commit()
    text, title, source = prd_for_scan(db, scan, "shop.example.com")
    assert "Per scan" in text
    assert (title, source) == ("This scan", "per_scan")
    assert prd_metadata(scan)["hostname"] == "shop.example.com"
    db.close()


def test_saved_prd_upload_hostname_normalization():
    assert normalize_prd_hostname("https://Shop.Example.com/prd") == \
        "shop.example.com"
    assert normalize_prd_hostname("example.com.") == "example.com"
    assert normalize_prd_hostname(None) is None
    assert normalize_prd_hostname("  ") is None
    with pytest.raises(ValueError):
        normalize_prd_hostname("not a host!")
    req = RagUploadRequest(
        title="Shop PRD", content=PRD, hostname="shop.example.com")
    assert req.hostname == "shop.example.com"


def test_execute_scan_requirement_coverage_with_quotes(env):
    db = env["Session"]()
    scan = create_scan(
        db, _user(env),
        ScanCreateRequest(
            target_url="https://shop.example.com/",
            prd_text=PRD, prd_title="Shop PRD"),
        settings=env["settings"])
    scan_id = scan.id
    db.close()

    async def fake_orchestrator(config, **kwargs):
        return ScanOutcome(
            status="completed", target_url=config.target_url,
            mode=config.mode.value, is_local_demo=False,
            verified_findings=[Finding(
                persona=PersonaName.UX_AUDITOR,
                title="Image missing alt attribute",
                severity=Severity.MEDIUM,
                category=FindingCategory.UX,
                repro_steps=["open"], verified_2_of_2=True,
                evidence={"kind": "missing_alt"})],
            pages_visited=["https://shop.example.com/"],
            persona_outcomes=[{"persona": "ux_auditor", "ran": True}],
            health_score=70, clarity_score=80,
            coverage={"level": "full", "pages_audited": 1})

    asyncio.run(scans_service.execute_scan(
        scan_id, session_factory=env["Session"],
        orchestrator=fake_orchestrator, settings=env["settings"]))

    db = env["Session"]()
    scan = db.query(Scan).filter(Scan.id == scan_id).first()
    detail = serialize_scan(scan, include_bugs=True)
    report = report_from_scan(scan)
    db.close()

    for coverage in (detail["requirement_coverage"],
                     report["requirement_coverage"]):
        assert coverage is not None
        # alt-text fails (verified finding), checkout-total passes
        # (its mapped audit ran, no matching finding), loyalty
        # badge maps to no executed check -> not_tested.
        assert coverage["counts"] == {
            "pass": 1, "fail": 1, "not_tested": 1}
        assert coverage["prd"]["hostname"] == "shop.example.com"
        assert coverage["prd"]["source"] == "per_scan"
        failed = [c for c in coverage["criteria"]
                  if c["status"] == "fail"]
        assert len(failed) == 1
        assert "alt text" in failed[0]["source_quote"]
    assert report["prd"]["title"] == "Shop PRD"
    assert PRD.strip() not in json.dumps(report)


# ------------------------------------------------------------- JSON export

DIRTY_REPORT = {
    "target_url": "https://shop.example.com/",
    "findings": [{
        "title": "Missing security headers",
        "screenshot_path": "/srv/storage/scan-1/evidence-1.jpg",
        "evidence": {
            "kind": "missing_security_headers",
            "missing_headers": ["Content-Security-Policy"],
            "knowledge_pack": "security-headers-cookies",
            "citation_source": "standard",
            "citation_score": 0.7436,
            "citation_chunk": {
                "title": "Security headers", "source": "OWASP",
                "namespace": "standards", "user_id": "user-1",
                "vector_score": 0.57, "keyword_score": 1.0,
                "matched_terms": ["missing"],
                "retrieval": {"method": "hybrid_vector_bm25_rerank",
                              "query_rewritten": True},
            },
            "instances": [{"page_url": "https://shop.example.com/",
                           "citation_score": 0.5,
                           "matched_terms": ["x"]}],
        },
    }],
}


def test_json_export_strips_internal_retrieval_for_old_scans():
    exported = json_export(json.loads(json.dumps(DIRTY_REPORT)))
    blob = json.dumps(exported)
    for banned in ("citation_score", "vector_score", "keyword_score",
                   "matched_terms", "retrieval",
                   "hybrid_vector_bm25_rerank", "knowledge_pack",
                   "query_rewritten", "namespace", "user-1",
                   "0.7436"):
        assert banned not in blob, banned
    finding = exported["findings"][0]
    # Human citation identity and real evidence survive.
    assert finding["evidence"]["citation_chunk"] == {
        "title": "Security headers", "source": "OWASP"}
    assert finding["evidence"]["missing_headers"] == [
        "Content-Security-Policy"]
    assert finding["evidence"]["citation_source"] == "standard"
    assert finding["screenshot_path"] == "evidence-1.jpg"
    assert exported["export_format"] == "testify-scan-json-v1"


def test_strip_internal_retrieval_is_recursive_and_pure():
    dirty = {"a": [{"retrieval": {"method": "x"}, "keep": 1}]}
    assert strip_internal_retrieval(dirty) == {"a": [{"keep": 1}]}


# ------------------------------------------------------------ PDF scope

def test_scope_table_groups_twelve_checks_into_few_rows():
    from app.engine.scope import scope_rows
    coverage = {"mode_checks": {
        "ux": "ran", "security": "ran", "rtl": "ran", "nav": "ran",
        "offline": "ran", "click": "ran", "input": "ran",
        "submit": "safe", "double": "safe", "checkout": "safe",
        "login": "guest", "load": "off",
    }}
    rows = scope_rows(coverage)
    assert len(rows) == 12
    for lang in ("en", "ar"):
        groups = _scope_groups(rows, lang)
        # 12 checks, 4 outcome reasons -> 4 compact rows.
        assert len(groups) == 4
        assert sum(len(labels) for _reason, labels in groups) == 12
        assert all(labels for _reason, labels in groups)
