"""Vision + RAG wiring tests: scan-flow vision audit (max 2 images,
unverified, failure-isolated), citation_source labelling
(standard / your_doc / template), and idempotent knowledge seeding.

No network, no real Groq, no embedding model: analyzers, RAG search
callables, embedders, and the seed DB session are all fakes.
"""

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@compiles(JSONB, "sqlite")
def _jsonb_as_json(_type, _compiler, **_kw):
    return "JSON"


from app.config import Settings  # noqa: E402
from app.db.database import Base  # noqa: E402
from app.db.models import Bug, RagDocument, Scan, User  # noqa: E402
from app.engine.enrich import (  # noqa: E402
    USER_DOC_MARGIN,
    choose_rag_hit,
    enrich_finding,
)
from app.engine.orchestrator import ScanOutcome  # noqa: E402
from app.engine.schemas import (  # noqa: E402
    Finding,
    FindingCategory,
    PersonaName,
    Severity,
)
from app.engine.vision import VisionResult, VisionSuggestion, analyze_screenshot  # noqa: E402
from app.rag.knowledge_seed import KNOWLEDGE_SEED, seed_standards_if_empty  # noqa: E402
from app.report.data import report_from_scan  # noqa: E402
from app.scans import service as scans_service  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
ENABLED = {
    "VISION_ENABLED": True,
    "GROQ_API_KEY": "test-key-not-real",
    "VISION_MODEL": "fake-vision-model",
}


def run(coro):
    return asyncio.run(coro)


def finding(**overrides) -> Finding:
    base = {
        "persona": PersonaName.DOUBLE_CLICKER,
        "title": "Double-click on 'Place Order' created duplicate submissions",
        "severity": Severity.CRITICAL,
        "category": FindingCategory.FUNCTIONAL,
        "repro_steps": ["Open checkout", "Double-click Place Order"],
        "verified_2_of_2": True,
    }
    base.update(overrides)
    return Finding(**base)


def outcome_with_shots(tmp_path: Path, n: int = 3) -> ScanOutcome:
    findings = []
    for i in range(n):
        shot = tmp_path / f"audit-desktop-{i}.png"
        shot.write_bytes(PNG)
        findings.append(finding(
            title=f"Verified bug {i}",
            screenshot_path=str(shot),
            page_url=f"https://example.com/p{i}",
        ))
    return ScanOutcome(
        status="completed", target_url="https://example.com/",
        mode="safe_live", is_local_demo=False,
        verified_findings=findings, pages_visited=["https://example.com/"],
        health_score=80, clarity_score=90,
        coverage={"level": "full", "pages_audited": 1},
    )


def ok_analyzer(calls, title="Crowded hero"):
    async def analyze(image_bytes, *, settings):
        calls.append(len(image_bytes))
        return VisionResult(status="ok", suggestions=[
            VisionSuggestion(title=title, detail="Three CTAs compete.",
                             severity_hint="high"),
        ])
    return analyze


# ---------------------------------------------------------------------------
# Vision collector: cap, shape, separation
# ---------------------------------------------------------------------------

def test_vision_max_two_images_and_suggestion_shape(tmp_path):
    outcome = outcome_with_shots(tmp_path, n=4)
    # Extra frames in storage must not raise the provider-call cap.
    (tmp_path / "extra.png").write_bytes(PNG)
    calls = []
    entry = run(scans_service.collect_vision_suggestions(
        outcome, storage_dir=tmp_path, settings=ENABLED,
        analyzer=ok_analyzer(calls)))
    assert len(calls) == 2 == scans_service.MAX_VISION_IMAGES
    assert entry["type"] == "vision"
    assert entry["status"] == "ok"
    assert entry["images_attempted"] == 2
    assert entry["images_analyzed"] == 2
    # Same title from both images dedupes to one suggestion.
    assert len(entry["unverified_suggestions"]) == 1
    suggestion = entry["unverified_suggestions"][0]
    assert suggestion["title"] == "Crowded hero"
    assert suggestion["verified"] is False
    assert suggestion["source"] == "vision_llm_unverified"
    assert suggestion["severity"] == suggestion["severity_hint"] == "high"
    # Separation: findings and scores are untouched by vision.
    assert len(outcome.verified_findings) == 4
    assert (outcome.health_score, outcome.clarity_score) == (80, 90)


def test_vision_clean_scan_uses_storage_frames(tmp_path):
    (tmp_path / "audit-desktop-1.png").write_bytes(PNG)
    outcome = ScanOutcome(
        status="completed", target_url="https://example.com/",
        mode="safe_live", is_local_demo=False, verified_findings=[],
        coverage={"level": "full", "pages_audited": 1})
    calls = []
    entry = run(scans_service.collect_vision_suggestions(
        outcome, storage_dir=tmp_path, settings=ENABLED,
        analyzer=ok_analyzer(calls)))
    assert len(calls) == 1
    assert entry["status"] == "ok"
    assert len(entry["unverified_suggestions"]) == 1


def test_vision_no_screenshots_skips_with_reason(tmp_path):
    outcome = outcome_with_shots(tmp_path, n=0)
    calls = []
    entry = run(scans_service.collect_vision_suggestions(
        outcome, storage_dir=tmp_path, settings=ENABLED,
        analyzer=ok_analyzer(calls)))
    assert calls == []
    assert entry["status"] == "skipped"
    assert "no usable page screenshots" in entry["reason"]
    assert entry["unverified_suggestions"] == []


def test_vision_blocked_coverage_never_calls_provider(tmp_path):
    outcome = outcome_with_shots(tmp_path, n=2)
    outcome.coverage = {"level": "blocked", "pages_audited": 0}
    calls = []
    entry = run(scans_service.collect_vision_suggestions(
        outcome, storage_dir=tmp_path, settings=ENABLED,
        analyzer=ok_analyzer(calls)))
    assert calls == []
    assert entry["status"] == "skipped"
    assert "blocked" in entry["reason"]


def test_vision_failures_record_reason_never_raise(tmp_path):
    outcome = outcome_with_shots(tmp_path, n=2)

    async def quota(image_bytes, *, settings):
        return VisionResult(
            status="error",
            reason="vision provider quota/rate limit reached (HTTP 429)")

    entry = run(scans_service.collect_vision_suggestions(
        outcome, storage_dir=tmp_path, settings=ENABLED, analyzer=quota))
    assert entry["status"] == "error"
    assert "429" in entry["reason"]
    assert entry["unverified_suggestions"] == []

    async def exploding(image_bytes, *, settings):
        raise RuntimeError("boom with secret material")

    entry = run(scans_service.collect_vision_suggestions(
        outcome, storage_dir=tmp_path, settings=ENABLED,
        analyzer=exploding))
    assert entry["status"] == "error"
    assert "secret" not in entry["reason"]

    async def slow(image_bytes, *, settings):
        await asyncio.sleep(5)
        return VisionResult(status="ok")

    entry = run(scans_service.collect_vision_suggestions(
        outcome, storage_dir=tmp_path, settings=ENABLED,
        analyzer=slow, timeout_s=0.01))
    assert entry["status"] == "error"
    assert "timed out" in entry["reason"]


def test_vision_disabled_short_circuits_after_one_call(tmp_path):
    outcome = outcome_with_shots(tmp_path, n=3)
    calls = []

    async def disabled(image_bytes, *, settings):
        calls.append(1)
        return VisionResult(
            status="disabled",
            reason="no GROQ_API_KEY in server environment")

    entry = run(scans_service.collect_vision_suggestions(
        outcome, storage_dir=tmp_path, settings={}, analyzer=disabled))
    assert len(calls) == 1
    assert entry["status"] == "disabled"
    assert "GROQ_API_KEY" in entry["reason"]


def test_vision_partial_success_keeps_suggestions(tmp_path):
    outcome = outcome_with_shots(tmp_path, n=2)
    state = {"n": 0}

    async def flaky(image_bytes, *, settings):
        state["n"] += 1
        if state["n"] == 1:
            return VisionResult(status="error", reason="provider down")
        return VisionResult(status="ok", suggestions=[
            VisionSuggestion(title="Weak hierarchy", detail="H1 blends in.")])

    entry = run(scans_service.collect_vision_suggestions(
        outcome, storage_dir=tmp_path, settings=ENABLED, analyzer=flaky))
    assert entry["status"] == "partial"
    assert [s["title"] for s in entry["unverified_suggestions"]] == [
        "Weak hierarchy"]


# ---------------------------------------------------------------------------
# analyze_screenshot: parse failure and HTTP status reasons
# ---------------------------------------------------------------------------

def test_vision_unparseable_reply_is_error_not_clean():
    def client(payload):
        return {"choices": [{"message": {"content": "looks fine to me!"}}]}

    result = run(analyze_screenshot(PNG, settings=ENABLED, client=client))
    assert result.status == "error"
    assert "unparseable" in result.reason

    def clean(payload):
        return {"choices": [{"message": {"content": "[]"}}]}

    result = run(analyze_screenshot(PNG, settings=ENABLED, client=clean))
    assert result.status == "ok"
    assert result.suggestions == []


def test_vision_http_status_reasons_are_plain_and_secret_free():
    class FakeResponse:
        status_code = 429

    class FakeHTTPError(Exception):
        response = FakeResponse()

    def client(payload):
        raise FakeHTTPError("quota for key test-key-not-real")

    result = run(analyze_screenshot(PNG, settings=ENABLED, client=client))
    assert result.status == "error"
    assert "429" in result.reason
    assert "test-key-not-real" not in result.reason


# ---------------------------------------------------------------------------
# Citation source labelling
# ---------------------------------------------------------------------------

def hit(label, score, **kw):
    base = {"title": f"{label} doc", "source": f"{label} source",
            "content": "guidance text", "score": score,
            "citation_source": label}
    base.update(kw)
    return base


def test_citation_standard_wins_near_tie_your_doc_wins_clearly():
    def near_tie(query):
        return [hit("your_doc", 0.80), hit("standard", 0.78)]

    enriched = run(enrich_finding(finding(), rag_search=near_tie))
    assert enriched.evidence["citation_source"] == "standard"
    assert "knowledge base" in enriched.rag_citation

    def clear_win(query):
        return [hit("standard", 0.70),
                hit("your_doc", 0.70 + USER_DOC_MARGIN + 0.01)]

    enriched = run(enrich_finding(finding(), rag_search=clear_win))
    assert enriched.evidence["citation_source"] == "your_doc"
    assert enriched.rag_citation.startswith("Your document")
    # Retrieval scores are internal metadata: never stored.
    assert "citation_score" not in enriched.evidence
    # Template fix code is still preferred over retrieved prose.
    assert "Idempotency-Key" in enriched.fix_snippet


def test_citation_your_doc_only_and_template_fallback():
    enriched = run(enrich_finding(
        finding(), rag_search=lambda q: [hit("your_doc", 0.9)]))
    assert enriched.evidence["citation_source"] == "your_doc"

    # Both below the confidence floor -> deterministic template.
    enriched = run(enrich_finding(
        finding(),
        rag_search=lambda q: [hit("your_doc", 0.2), hit("standard", 0.44)]))
    assert enriched.evidence["citation_source"] == "template"
    assert "Fix Pattern #1" in enriched.rag_citation

    # No RAG at all -> template, labelled.
    enriched = run(enrich_finding(finding()))
    assert enriched.evidence["citation_source"] == "template"


def test_citation_label_inferred_from_namespace():
    # Hits without explicit annotation (older callables): prd means
    # the user's document, standards/fixes mean platform.
    prd = {"namespace": "prd", "title": "Checkout PRD", "source": "prd",
           "content": "guest checkout required", "score": 0.9}
    chosen = choose_rag_hit([prd])
    assert chosen is prd
    enriched = run(enrich_finding(finding(), rag_search=lambda q: [prd]))
    assert enriched.evidence["citation_source"] == "your_doc"

    legacy = {"title": "Old platform hit", "source": "WCAG",
              "content": "x", "score": 0.9}
    enriched = run(enrich_finding(finding(), rag_search=lambda q: [legacy]))
    assert enriched.evidence["citation_source"] == "standard"


def test_citation_unknown_finding_uses_your_doc_content_as_fix():
    unknown = finding(title="Guest checkout is missing entirely",
                      category=FindingCategory.FUNCTIONAL)
    doc = hit("your_doc", 0.92, title="Checkout PRD",
              content="Checkout must allow guest orders without signup.")
    enriched = run(enrich_finding(unknown, rag_search=lambda q: [doc]))
    assert enriched.evidence["citation_source"] == "your_doc"
    assert "guest orders" in enriched.fix_snippet


# ---------------------------------------------------------------------------
# Knowledge seed: content integrity + idempotent upsert
# ---------------------------------------------------------------------------

def test_seed_content_integrity():
    assert 40 <= len(KNOWLEDGE_SEED) <= 60
    keys = [(i["namespace"], i["title"], i["source"]) for i in KNOWLEDGE_SEED]
    assert len(set(keys)) == len(keys)
    assert {i["namespace"] for i in KNOWLEDGE_SEED} <= {"standards", "fixes"}
    for item in KNOWLEDGE_SEED:
        assert item["title"] and item["source"]
        assert len(item["content"]) >= 200, item["title"]
    titles = {i["title"] for i in KNOWLEDGE_SEED}
    # The original six survive verbatim as upsert keys, so an
    # existing database updates them instead of duplicating.
    assert {
        "WCAG 2.2 Contrast Minimum (1.4.3)",
        "Nielsen Heuristic #4: Consistency and Standards / Clear CTAs",
        "Arabic RTL UX & Mobile Overflow Prevention",
        "Preventing Double-Submit Race Conditions in React/Next.js",
        "Validating Positive Cart Quantities on Client & Server",
        "Handling Slow Network & Timeouts Gracefully",
    } <= titles
    blob = " ".join(i["title"] + i["content"] for i in KNOWLEDGE_SEED)
    for needle in ("1.4.3", "1.4.10", "1.4.11", "2.1.1", "2.4.4", "2.4.6",
                   "2.4.7", "3.3.1", "3.3.2", "4.1.2", "1.1.1", "1.3.1",
                   "dir=", "bidi", "idempotency", "NaN", "44px",
                   "viewport", "console"):
        assert needle in blob, needle
    for n in range(1, 11):
        assert f"Nielsen Heuristic #{n}:" in blob


class FakeSeedSession:
    """Minimal session double: query().filter().all() over an
    in-memory row list (the real filter is user_id IS NULL; the
    user-doc row in the test proves non-seed rows are left alone)."""

    def __init__(self):
        self.rows = []
        self.commits = 0

    def query(self, _model):
        rows = self.rows

        class _Query:
            def filter(self, *_a):
                return self

            def all(self):
                return list(rows)

        return _Query()

    def add(self, row):
        self.rows.append(row)

    def delete(self, row):
        self.rows.remove(row)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass


def fake_embedder(texts):
    return [[0.1] * 384 for _ in texts]


def test_seed_upsert_is_idempotent_and_updates_changed():
    db = FakeSeedSession()
    user_doc = RagDocument(user_id="user-1", namespace="prd",
                           title="My PRD", source="upload",
                           content="mine", embedding=[0.0] * 384)
    db.rows.append(user_doc)

    inserted = seed_standards_if_empty(db, embedder=fake_embedder)
    assert inserted == len(KNOWLEDGE_SEED)
    platform = [r for r in db.rows if r.user_id is None]
    assert len(platform) == len(KNOWLEDGE_SEED)
    assert user_doc in db.rows

    # Second run: nothing to do, no duplicates.
    assert seed_standards_if_empty(db, embedder=fake_embedder) == 0
    assert len([r for r in db.rows if r.user_id is None]) == len(KNOWLEDGE_SEED)

    # Content drift on one chunk: exactly that row updates.
    platform[0].content = "stale old text"
    assert seed_standards_if_empty(db, embedder=fake_embedder) == 1
    assert platform[0].content != "stale old text"

    # A pre-existing duplicate platform row for a seed key is removed.
    dupe = RagDocument(user_id=None, namespace=platform[1].namespace,
                       title=platform[1].title, source=platform[1].source,
                       content=platform[1].content, embedding=[0.0] * 384)
    db.rows.append(dupe)
    seed_standards_if_empty(db, embedder=fake_embedder)
    assert dupe not in db.rows
    assert len([r for r in db.rows if r.user_id is None]) == len(KNOWLEDGE_SEED)
    assert user_doc in db.rows


# ---------------------------------------------------------------------------
# execute_scan integration: vision + citation label reach the API/report
# ---------------------------------------------------------------------------

@pytest.fixture()
def scan_env(tmp_path):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(
        engine, tables=[User.__table__, Scan.__table__, Bug.__table__])
    Session = sessionmaker(bind=engine, autoflush=False)
    db = Session()
    user = User(email="a@example.com", full_name="A", password_hash="x",
                credits_remaining=4)
    scan = Scan(user_id=user.id, target_url="https://example.com/",
                mode="safe_live", status="queued",
                checks_config={"credit_charged": True}, trace_logs=[])
    db.add_all([user, scan])
    db.commit()
    ids = (user.id, scan.id)
    db.close()
    settings = Settings(
        _env_file=None, ENVIRONMENT="test",
        SCAN_STORAGE_DIR=str(tmp_path / "scans"),
        VISION_ENABLED=True, VISION_MODEL="fake-vision-model")
    return Session, ids, settings, tmp_path


def _run_scan(scan_env, analyzer):
    Session, (user_id, scan_id), settings, tmp_path = scan_env
    storage = Path(settings.SCAN_STORAGE_DIR) / scan_id
    storage.mkdir(parents=True, exist_ok=True)
    shot = storage / "audit-desktop-1.png"
    shot.write_bytes(PNG)
    verified = finding(
        screenshot_path=str(shot), page_url="https://example.com/checkout",
        rag_citation="Your document — Checkout PRD (retrieved from your "
                     "uploaded documents)",
        fix_snippet="guard + idempotency key",
        evidence={"citation_source": "your_doc", "citation_score": 0.91})

    async def fake_orchestrator(config, **kwargs):
        assert callable(kwargs["rag_search"])  # tenant-scoped search wired
        return ScanOutcome(
            status="completed", target_url=config.target_url,
            mode=config.mode.value, is_local_demo=False,
            verified_findings=[verified],
            pages_visited=["https://example.com/"],
            health_score=70, clarity_score=80,
            coverage={"level": "full", "pages_audited": 1})

    run(scans_service.execute_scan(
        scan_id, session_factory=Session, orchestrator=fake_orchestrator,
        settings=settings, vision_analyzer=analyzer))
    db = Session()
    scan = db.query(Scan).filter(Scan.id == scan_id).first()
    detail = scans_service.serialize_scan(scan, include_bugs=True)
    report = report_from_scan(scan)
    db.close()
    return detail, report


def test_execute_scan_vision_and_citation_label_end_to_end(scan_env):
    calls = []
    detail, report = _run_scan(scan_env, ok_analyzer(calls))
    assert len(calls) == 1
    assert detail["status"] == "completed"
    assert detail["health_score"] == 70  # vision never moves scores
    assert len(detail["bugs"]) == 1  # suggestions are not Bug rows
    assert detail["bugs"][0]["citation_source"] == "your_doc"
    assert detail["vision"]["status"] == "ok"
    assert [s["title"] for s in detail["unverified_suggestions"]] == [
        "Crowded hero"]
    # Report/export shape the frontend + PDF already render.
    assert report["counts"]["total"] == 1
    assert report["findings"][0]["citation_source"] == "your_doc"
    assert len(report["unverified_suggestions"]) == 1
    suggestion = report["unverified_suggestions"][0]
    assert suggestion["verified"] is False
    assert suggestion["severity_hint"] == "high"
    assert suggestion["screenshot"] == "audit-desktop-1.png"


def test_execute_scan_vision_failure_still_completes(scan_env):
    async def exploding(image_bytes, *, settings):
        raise RuntimeError("provider exploded")

    detail, report = _run_scan(scan_env, exploding)
    assert detail["status"] == "completed"
    assert len(detail["bugs"]) == 1
    assert detail["vision"]["status"] == "error"
    assert "exploded" not in detail["vision"]["reason"]
    assert detail["unverified_suggestions"] == []
    assert report["unverified_suggestions"] == []
