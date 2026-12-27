"""Scan/domain API tests: auth, tenant isolation, credits, gating.

SQLite + TestClient with dependency overrides. NOTE: models use
Postgres JSONB (compiled to JSON here) and pgvector (RagDocument,
not created); atomic credit UPDATE semantics are the same SQL shape
on Postgres, but Neon/Postgres integration itself is NOT proven by
these tests — that happens against a real database.
"""

import asyncio

import httpx
import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@compiles(JSONB, "sqlite")
def _jsonb_as_json(_type, _compiler, **_kw):
    return "JSON"


from app.auth.security import get_current_user  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db.database import Base, get_db  # noqa: E402
from app.db.models import Bug, Domain, Scan, User  # noqa: E402
from app.domains import service as domains_service  # noqa: E402
from app.domains.router import router as domains_router  # noqa: E402
from app.engine.guardrails import ValidatedTarget  # noqa: E402
from app.engine.orchestrator import ScanExecutionError, ScanOutcome  # noqa: E402
from app.engine.schemas import Finding, PersonaName, Severity  # noqa: E402
from app.engine.verifier import VerificationOutcome  # noqa: E402
from app.scans import service as scans_service  # noqa: E402
from app.scans.router import router as scans_router  # noqa: E402


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine, tables=[User.__table__, Domain.__table__, Scan.__table__, Bug.__table__]
    )
    Session = sessionmaker(bind=engine, autoflush=False)
    db = Session()
    alice = User(email="alice@example.com", full_name="Alice",
                 password_hash="x", plan="free", credits_remaining=2)
    bob = User(email="bob@example.com", full_name="Bob",
               password_hash="x", plan="free", credits_remaining=2)
    db.add_all([alice, bob])
    db.commit()
    ids = {"alice": alice.id, "bob": bob.id}
    db.close()

    settings = Settings(
        _env_file=None,
        ENVIRONMENT="test",
        ALLOW_LOCAL_TARGETS=True,
        MAX_CONCURRENT_SCANS_PER_USER=10,
        MAX_CONCURRENT_SCANS_GLOBAL=10,
        SCAN_RATE_LIMIT_FREE_PER_HOUR=3,
    )
    monkeypatch.setattr(scans_service, "default_settings", settings)

    enqueued = []

    class FakeQueue:
        def enqueue(self, background_tasks, scan_id):
            enqueued.append(scan_id)

    monkeypatch.setattr(scans_service, "scan_queue", FakeQueue())

    def fake_validate(url, *, config=None, resolver=None):
        if "localhost" in url:
            return ValidatedTarget(
                url="http://localhost:3001/", scheme="http",
                hostname="localhost", port=3001,
                resolved_ips=("127.0.0.1",), is_local_demo=True)
        return ValidatedTarget(
            url=url, scheme="https", hostname="example.com", port=443,
            resolved_ips=("93.184.216.34",), is_local_demo=False)

    monkeypatch.setattr(scans_service, "validate_target_url", fake_validate)

    app = FastAPI()
    app.include_router(scans_router)
    app.include_router(domains_router)

    def override_db():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    def override_user(x_test_user: str = Header(default="alice")):
        session = Session()
        try:
            user = session.query(User).filter(User.id == ids[x_test_user]).first()
            if user is None:
                raise HTTPException(status_code=401, detail="unknown test user")
            session.expunge(user)
            return user
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    client = TestClient(app)
    return {"client": client, "Session": Session, "ids": ids,
            "enqueued": enqueued, "settings": settings, "app": app,
            "override_db": override_db}


def as_user(env, name):
    return {"X-Test-User": name}


def credits(env, name):
    db = env["Session"]()
    try:
        return db.query(User).filter(User.id == env["ids"][name]).first().credits_remaining
    finally:
        db.close()


# ---------------------------------------------------------------- scans

def test_create_local_demo_scan_is_free_and_enqueued(env):
    response = env["client"].post(
        "/api/scans",
        json={"target_url": "http://localhost:3001/", "mode": "full_chaos"},
        headers=as_user(env, "alice"),
    )
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "queued"
    assert env["enqueued"] == [response.json()["id"]]
    assert credits(env, "alice") == 2  # local demo does not consume credit


def test_public_scan_charges_credit_atomically_until_empty(env):
    for expected_status in (202, 202, 402):
        response = env["client"].post(
            "/api/scans",
            json={"target_url": "https://example.com/", "mode": "safe_live"},
            headers=as_user(env, "alice"),
        )
        assert response.status_code == expected_status, response.text
    assert credits(env, "alice") == 0


def test_try_decrement_credit_is_atomic_guard(env):
    db = env["Session"]()
    try:
        user = db.query(User).filter(User.id == env["ids"]["alice"]).first()
        user.credits_remaining = 1
        db.commit()
        assert scans_service.try_decrement_credit(db, user.id) is True
        db.commit()
        assert scans_service.try_decrement_credit(db, user.id) is False
        db.rollback()
    finally:
        db.close()


def test_full_chaos_requires_verified_domain(env):
    response = env["client"].post(
        "/api/scans",
        json={"target_url": "https://example.com/", "mode": "full_chaos"},
        headers=as_user(env, "alice"),
    )
    assert response.status_code == 403
    assert "verified" in response.json()["detail"].lower()
    assert credits(env, "alice") == 2  # gated before charging

    db = env["Session"]()
    db.add(Domain(user_id=env["ids"]["alice"], hostname="example.com",
                  verification_token="testify-verify=x", is_verified=True))
    db.commit()
    db.close()
    response = env["client"].post(
        "/api/scans",
        json={"target_url": "https://example.com/", "mode": "full_chaos"},
        headers=as_user(env, "alice"),
    )
    assert response.status_code == 202, response.text
    # Bob has no verified domain for example.com: Alice's does not help him.
    response = env["client"].post(
        "/api/scans",
        json={"target_url": "https://example.com/", "mode": "full_chaos"},
        headers=as_user(env, "bob"),
    )
    assert response.status_code == 403


def test_scan_tenant_isolation_404_and_list(env):
    created = env["client"].post(
        "/api/scans",
        json={"target_url": "http://localhost:3001/"},
        headers=as_user(env, "alice"),
    ).json()
    bob_get = env["client"].get(f"/api/scans/{created['id']}", headers=as_user(env, "bob"))
    assert bob_get.status_code == 404
    bob_list = env["client"].get("/api/scans", headers=as_user(env, "bob")).json()
    assert bob_list["total"] == 0
    alice_list = env["client"].get("/api/scans", headers=as_user(env, "alice")).json()
    assert alice_list["total"] == 1


def test_scan_rate_limit_per_plan(env, monkeypatch):
    monkeypatch.setattr(
        scans_service, "default_settings",
        Settings(_env_file=None, ENVIRONMENT="test", ALLOW_LOCAL_TARGETS=True,
                 MAX_CONCURRENT_SCANS_PER_USER=10, MAX_CONCURRENT_SCANS_GLOBAL=10,
                 SCAN_RATE_LIMIT_FREE_PER_HOUR=1),
    )
    first = env["client"].post(
        "/api/scans", json={"target_url": "http://localhost:3001/"},
        headers=as_user(env, "alice"))
    second = env["client"].post(
        "/api/scans", json={"target_url": "http://localhost:3001/"},
        headers=as_user(env, "alice"))
    assert first.status_code == 202
    assert second.status_code == 429


def test_scan_concurrency_cap(env, monkeypatch):
    monkeypatch.setattr(
        scans_service, "default_settings",
        Settings(_env_file=None, ENVIRONMENT="test", ALLOW_LOCAL_TARGETS=True,
                 MAX_CONCURRENT_SCANS_PER_USER=1, MAX_CONCURRENT_SCANS_GLOBAL=10),
    )
    first = env["client"].post(
        "/api/scans", json={"target_url": "http://localhost:3001/"},
        headers=as_user(env, "alice"))
    second = env["client"].post(
        "/api/scans", json={"target_url": "http://localhost:3001/"},
        headers=as_user(env, "alice"))
    assert first.status_code == 202
    assert second.status_code == 409


def test_scan_endpoints_require_auth(env):
    app = FastAPI()
    app.include_router(scans_router)
    app.include_router(domains_router)
    app.dependency_overrides[get_db] = env["override_db"]
    client = TestClient(app, raise_server_exceptions=False)
    assert client.get("/api/scans").status_code == 401
    assert client.post("/api/scans", json={"target_url": "https://example.com/"}).status_code == 401
    assert client.get("/api/domains").status_code == 401


def _queued_scan(env, *, credit_charged=True):
    db = env["Session"]()
    scan = Scan(
        user_id=env["ids"]["alice"], target_url="https://example.com/",
        mode="safe_live", status="queued",
        checks_config={"max_pages": 3, "personas": ["double_clicker"],
                       "viewports": ["desktop"], "credit_charged": credit_charged,
                       "hostname": "example.com"},
        trace_logs=[],
    )
    db.add(scan)
    db.commit()
    scan_id = scan.id
    db.close()
    return scan_id


def test_execute_scan_persists_only_verified_and_discarded_trace(env):
    scan_id = _queued_scan(env)
    verified = Finding(
        persona=PersonaName.DOUBLE_CLICKER,
        title="Double-click created duplicate submissions",
        severity=Severity.CRITICAL, page_url="https://example.com/checkout",
        selector="#place-order-btn", repro_steps=["Open", "Double-click"],
        evidence={"duplicate_post_count": 2}, verified_2_of_2=True)
    candidate = Finding(
        persona=PersonaName.UX_AUDITOR, title="Vague control label: 'Click Here'",
        page_url="https://example.com/", selector="#vague",
        repro_steps=["Open", "Observe"])

    async def fake_orchestrator(config, **kwargs):
        kwargs["progress"]({"stage": "personas", "message": "x", "percent": 45})
        return ScanOutcome(
            status="completed", target_url=config.target_url,
            mode=config.mode.value, is_local_demo=False,
            verified_findings=[verified],
            discarded=[VerificationOutcome(
                finding=candidate, verified=False, reproductions=1,
                discarded_reason="reproduced 1/2 in fresh-context replay")],
            pages_visited=["https://example.com/"], candidates_found=2)

    asyncio.run(scans_service.execute_scan(
        scan_id, session_factory=env["Session"],
        orchestrator=fake_orchestrator, settings=env["settings"]))

    detail = env["client"].get(
        f"/api/scans/{scan_id}", headers=as_user(env, "alice")).json()
    assert detail["status"] == "completed"
    assert len(detail["bugs"]) == 1
    assert detail["bugs"][0]["verified_2_of_2"] is True
    assert detail["bugs"][0]["persona"] == "double_clicker"
    assert len(detail["discarded"]) == 1
    assert "1/2" in detail["discarded"][0]["reason"]
    assert detail["health_score"] is None  # Phase 5, not invented


def test_execute_scan_failure_before_start_refunds_credit(env):
    db = env["Session"]()
    user = db.query(User).filter(User.id == env["ids"]["alice"]).first()
    user.credits_remaining = 1  # as if one credit was charged
    db.commit()
    db.close()
    scan_id = _queued_scan(env, credit_charged=True)

    async def failing_orchestrator(config, **kwargs):
        raise ScanExecutionError("root page could not be loaded: timeout")

    asyncio.run(scans_service.execute_scan(
        scan_id, session_factory=env["Session"],
        orchestrator=failing_orchestrator, settings=env["settings"]))
    assert credits(env, "alice") == 2
    detail = env["client"].get(
        f"/api/scans/{scan_id}", headers=as_user(env, "alice")).json()
    assert detail["status"] == "failed"


# ---------------------------------------------------------------- domains

@pytest.mark.parametrize("hostname", [
    "localhost", "127.0.0.1", "10.0.0.5", "example", "exa mple.com",
    "https://example.com/some/path", "example.com:8080", "foo.local",
    "https://user:pass@example.com",
])
def test_domain_hostname_validation_rejects_unsafe(env, hostname):
    response = env["client"].post(
        "/api/domains", json={"hostname": hostname}, headers=as_user(env, "alice"))
    assert response.status_code == 422, (hostname, response.text)


def test_domain_create_list_verify_and_isolation(env, monkeypatch):
    created = env["client"].post(
        "/api/domains", json={"hostname": "https://Example.COM"},
        headers=as_user(env, "alice"))
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["hostname"] == "example.com"
    assert body["is_verified"] is False
    token = body["verification"]["file_content"]
    assert body["verification"]["well_known_url"] == \
        "https://example.com/.well-known/testify-verify.txt"
    assert "not checked yet" in body["verification"]["dns_txt"]["note"]

    again = env["client"].post(
        "/api/domains", json={"hostname": "example.com"},
        headers=as_user(env, "alice"))
    assert again.json()["id"] == body["id"]  # idempotent per user+host

    bob_list = env["client"].get("/api/domains", headers=as_user(env, "bob")).json()
    assert bob_list["domains"] == []
    bob_verify = env["client"].post(
        f"/api/domains/{body['id']}/verify", headers=as_user(env, "bob"))
    assert bob_verify.status_code == 404

    async def wrong_fetch(hostname):
        return "someone elses token"

    monkeypatch.setattr(domains_service, "fetch_well_known", wrong_fetch)
    failed = env["client"].post(
        f"/api/domains/{body['id']}/verify", headers=as_user(env, "alice"))
    assert failed.status_code == 400

    async def right_fetch(hostname):
        assert hostname == "example.com"
        return token + "\n"

    monkeypatch.setattr(domains_service, "fetch_well_known", right_fetch)
    verified = env["client"].post(
        f"/api/domains/{body['id']}/verify", headers=as_user(env, "alice"))
    assert verified.status_code == 200, verified.text
    assert verified.json()["is_verified"] is True
    assert verified.json()["method"] == "well_known"


def test_fetch_well_known_guarded_redirect_and_size_cap():
    def public_resolver(hostname, port):
        return ["93.184.216.34"]

    def ok_handler(request):
        return httpx.Response(200, text="testify-verify=abc\n")

    body = asyncio.run(domains_service.fetch_well_known(
        "example.com", transport=httpx.MockTransport(ok_handler),
        resolver=public_resolver))
    assert body == "testify-verify=abc\n"

    def evil_redirect(request):
        return httpx.Response(
            302, headers={"Location": "https://169.254.169.254/latest/meta-data/"})

    body = asyncio.run(domains_service.fetch_well_known(
        "example.com", transport=httpx.MockTransport(evil_redirect),
        resolver=public_resolver))
    assert body is None

    def huge(request):
        return httpx.Response(200, text="x" * (domains_service.VERIFY_MAX_BYTES + 1))

    body = asyncio.run(domains_service.fetch_well_known(
        "example.com", transport=httpx.MockTransport(huge),
        resolver=public_resolver))
    assert body is None

    def private_resolver(hostname, port):
        return ["10.0.0.5"]

    body = asyncio.run(domains_service.fetch_well_known(
        "example.com", transport=httpx.MockTransport(ok_handler),
        resolver=private_resolver))
    assert body is None


# ---------------------------------------------------------------- refunds

def _outcome_with_coverage(level, pages_audited):
    return ScanOutcome(
        status="completed", target_url="https://example.com/",
        mode="safe_live", is_local_demo=False,
        verified_findings=[], discarded=[], pages_visited=[],
        coverage={"level": level, "pages_audited": pages_audited,
                  "pages_attempted": 1, "elements_seen": 0,
                  "blocked_reason": "near_empty_page" if level == "blocked" else None,
                  "blocked_pages": [], "final_url": "https://example.com/"},
        health_score=None if level == "blocked" else 90,
        clarity_score=None if level == "blocked" else 90,
        summary_verdict="coverage test")


def _run_outcome(env, scan_id, level, pages_audited):
    async def fake_orchestrator(config, **kwargs):
        return _outcome_with_coverage(level, pages_audited)
    asyncio.run(scans_service.execute_scan(
        scan_id, session_factory=env["Session"],
        orchestrator=fake_orchestrator, settings=env["settings"]))


def _set_credits(env, n):
    db = env["Session"]()
    user = db.query(User).filter(User.id == env["ids"]["alice"]).first()
    user.credits_remaining = n
    db.commit()
    db.close()


def test_blocked_coverage_refunds_credit_once(env):
    _set_credits(env, 3)  # 4 granted, 1 charged for this scan
    scan_id = _queued_scan(env, credit_charged=True)
    _run_outcome(env, scan_id, "blocked", 0)
    assert credits(env, "alice") == 4
    detail = env["client"].get(
        f"/api/scans/{scan_id}", headers=as_user(env, "alice")).json()
    assert detail["credit_refunded"] is True
    assert detail["coverage"]["level"] == "blocked"
    assert detail["health_score"] is None
    # Reprocessing the same scan must never refund twice: execute
    # refuses non-active scans, and the claim flag is already set.
    _run_outcome(env, scan_id, "blocked", 0)
    db = env["Session"]()
    scan = db.query(Scan).filter(Scan.id == scan_id).first()
    assert scans_service.refund_credit_once(db, scan) is False
    db.commit()
    db.close()
    assert credits(env, "alice") == 4


def test_limited_coverage_does_not_refund(env):
    _set_credits(env, 3)
    scan_id = _queued_scan(env, credit_charged=True)
    _run_outcome(env, scan_id, "limited", 1)
    assert credits(env, "alice") == 3
    detail = env["client"].get(
        f"/api/scans/{scan_id}", headers=as_user(env, "alice")).json()
    assert detail["credit_refunded"] is False


def test_blocked_demo_scan_gains_no_credit(env):
    _set_credits(env, 4)  # demo scans are free, nothing charged
    scan_id = _queued_scan(env, credit_charged=False)
    _run_outcome(env, scan_id, "blocked", 0)
    assert credits(env, "alice") == 4
    detail = env["client"].get(
        f"/api/scans/{scan_id}", headers=as_user(env, "alice")).json()
    assert detail["credit_refunded"] is False


# ---------------------------------------------------------------- live view

def test_live_sink_capture_throttle_and_cleanup(tmp_path):
    from app.engine.live import LiveFrameSink

    class FakePage:
        url = "https://example.com/checkout?token=secret"
        calls = 0

        async def screenshot(self, **kwargs):
            self.calls += 1
            assert kwargs.get("type") == "jpeg"
            # 1x1 white JPEG
            import base64
            return base64.b64decode(
                "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////"
                "////////////////////////////////////////////////2wBDAf////"
                "////////////////////////////////////////////////////////"
                "////////wAARCAABAAEDASIAAhEBAxEB/8QAFAABAAAAAAAAAAAAAAAA"
                "AAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/xAAUAQEAAAAAAAAAAAAA"
                "AAAAAAAA/8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAwDAQACEQMRAD8A"
                "fwH/2Q==")

    sink = LiveFrameSink(tmp_path / "live", min_interval_s=60)
    page = FakePage()
    ok = asyncio.run(sink.capture(
        page, stage="personas", persona="double_clicker",
        page_url="https://example.com/checkout"))
    assert ok is True and page.calls == 1
    assert (tmp_path / "live" / "latest.jpg").is_file()
    import json as _json
    meta = _json.loads((tmp_path / "live" / "meta.json").read_text())
    assert meta["frame"] == 1 and meta["persona"] == "double_clicker"
    # Throttled: immediate second capture is a no-op.
    ok2 = asyncio.run(sink.capture(
        page, stage="personas", persona="double_clicker",
        page_url="https://example.com/checkout"))
    assert ok2 is False and page.calls == 1
    sink.cleanup()
    assert not (tmp_path / "live").exists()


def test_live_frame_endpoint_tenant_isolation(env, tmp_path):
    env["settings"].SCAN_STORAGE_DIR = str(tmp_path)
    scan_id = _queued_scan(env, credit_charged=True)
    # No frame yet -> 404 for owner too.
    r = env["client"].get(f"/api/scans/{scan_id}/live-frame",
                          headers=as_user(env, "alice"))
    assert r.status_code == 404
    live_dir = tmp_path / "live" / scan_id
    live_dir.mkdir(parents=True)
    (live_dir / "latest.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    (live_dir / "meta.json").write_text(
        '{"stage": "personas", "persona": "double_clicker", '
        '"page": "https://example.com/", "frame": 3, '
        '"updated_at": "2026-12-24T20:00:00+00:00"}')
    r = env["client"].get(f"/api/scans/{scan_id}/live-frame",
                          headers=as_user(env, "alice"))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("image/jpeg")
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-live-frame"] == "3"
    # Another tenant: 404, no existence leak.
    r = env["client"].get(f"/api/scans/{scan_id}/live-frame",
                          headers=as_user(env, "bob"))
    assert r.status_code == 404
    # Detail carries live metadata while running/queued.
    detail = env["client"].get(
        f"/api/scans/{scan_id}", headers=as_user(env, "alice")).json()
    assert detail["live"]["frame"] == 3
    assert detail["live"]["persona"] == "double_clicker"


def test_execute_scan_deletes_live_frames_on_completion(env, tmp_path):
    env["settings"].SCAN_STORAGE_DIR = str(tmp_path)
    scan_id = _queued_scan(env, credit_charged=True)
    live_dir = tmp_path / "live" / scan_id
    live_dir.mkdir(parents=True)
    (live_dir / "latest.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    _run_outcome(env, scan_id, "limited", 1)
    assert not live_dir.exists()
