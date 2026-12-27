"""Authenticated scans: saved test account per verified domain.

Proves: Fernet roundtrip + tamper refusal, API save only on a
verified domain and never echoes credentials, tenant isolation,
real Chromium login against a local fixture site reaching the
authenticated page with the session reused in a fresh context,
wrong password = login_rejected + limited coverage (scan would
continue unauthenticated), and unverified targets never receive
credentials at the orchestrator gate.
"""

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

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
from app.db.models import Domain, User  # noqa: E402
from app.domains import service as domains_service  # noqa: E402
from app.domains.router import router as domains_router  # noqa: E402
from app.engine.coverage import PageCoverageFacts, compute_coverage  # noqa: E402
from app.engine.guardrails import (  # noqa: E402
    GuardrailConfig,
    PolicyViolation,
    policy_for_mode,
    validate_target_url,
)
from app.engine.login import TestAccountCredentials, perform_login  # noqa: E402
from app.engine.orchestrator import run_scan  # noqa: E402
from app.engine.runner import BrowserRunner, PlaywrightNotInstalledError  # noqa: E402
from app.engine.schemas import DESKTOP, ScanConfig, ScanMode  # noqa: E402
from app.security.credentials import (  # noqa: E402
    CredentialDecryptError,
    CredentialKeyMissing,
    decrypt_credentials,
    encrypt_credentials,
    generate_key,
)

TEST_PASSWORD = "fixture-pass-123"


# ------------------------------------------------------------------ crypto

def test_encryption_roundtrip_and_tamper_refusal():
    key = generate_key()
    token = encrypt_credentials(key, "tester@example.com", TEST_PASSWORD)
    assert TEST_PASSWORD not in token
    assert "tester@example.com" not in token
    assert decrypt_credentials(key, token) == (
        "tester@example.com", TEST_PASSWORD)
    with pytest.raises(CredentialDecryptError):
        decrypt_credentials(generate_key(), token)
    with pytest.raises(CredentialDecryptError):
        decrypt_credentials(key, token[:-4] + "AAAA")
    with pytest.raises(CredentialKeyMissing):
        encrypt_credentials("", "u", "p")


def test_credentials_repr_never_carries_secret():
    creds = TestAccountCredentials(
        username="tester@example.com", password=TEST_PASSWORD)
    assert TEST_PASSWORD not in repr(creds)
    assert "tester@example.com" not in repr(creds)


# --------------------------------------------------------------------- API

@pytest.fixture()
def env(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine, tables=[User.__table__, Domain.__table__])
    Session = sessionmaker(bind=engine, autoflush=False)
    db = Session()
    alice = User(email="alice@example.com", full_name="Alice",
                 password_hash="x", plan="free", credits_remaining=4)
    bob = User(email="bob@example.com", full_name="Bob",
               password_hash="x", plan="free", credits_remaining=4)
    db.add_all([alice, bob])
    db.commit()
    verified = Domain(user_id=alice.id, hostname="shop.example.com",
                      verification_token="tok", is_verified=True)
    pending = Domain(user_id=alice.id, hostname="pending.example.com",
                     verification_token="tok", is_verified=False)
    db.add_all([verified, pending])
    db.commit()
    ids = {"alice": alice.id, "bob": bob.id,
           "verified": verified.id, "pending": pending.id}
    db.close()

    settings = Settings(
        _env_file=None, ENVIRONMENT="test",
        CREDENTIALS_ENCRYPTION_KEY=generate_key(),
    )
    monkeypatch.setattr(
        domains_service, "save_test_account",
        domains_service.save_test_account)
    # Service reads default settings; point them at the test key.
    import app.config as config_module
    monkeypatch.setattr(config_module, "settings", settings)

    app = FastAPI()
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
            user = session.query(User).filter(
                User.id == ids[x_test_user]).first()
            if user is None:
                raise HTTPException(status_code=401, detail="unknown")
            session.expunge(user)
            return user
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    return {"client": TestClient(app), "Session": Session, "ids": ids,
            "settings": settings}


def test_save_test_account_verified_only_and_never_echoed(env):
    client, ids = env["client"], env["ids"]
    body = {"username": "tester@example.com", "password": TEST_PASSWORD,
            "login_url": "/login"}
    # Unverified domain: refused.
    refused = client.put(
        f"/api/domains/{ids['pending']}/test-account", json=body)
    assert refused.status_code == 403
    # Another tenant's domain: 404, no existence leak.
    other = client.put(
        f"/api/domains/{ids['verified']}/test-account", json=body,
        headers={"X-Test-User": "bob"})
    assert other.status_code == 404
    # Verified: saved, state only in the response.
    saved = client.put(
        f"/api/domains/{ids['verified']}/test-account", json=body)
    assert saved.status_code == 200, saved.text
    assert TEST_PASSWORD not in saved.text
    assert "tester@example.com" not in saved.text
    data = saved.json()
    assert data["has_test_account"] is True
    assert data["test_account_login_url"] == (
        "https://shop.example.com/login")
    # List never echoes either.
    listing = client.get("/api/domains")
    assert TEST_PASSWORD not in listing.text
    assert "tester@example.com" not in listing.text
    # Stored blob is ciphertext, decryptable only with the server key.
    db = env["Session"]()
    try:
        row = db.query(Domain).filter(
            Domain.id == ids["verified"]).first()
        assert row.test_account_ciphertext
        assert TEST_PASSWORD not in row.test_account_ciphertext
        creds = domains_service.get_test_account_credentials(
            db, ids["alice"], "shop.example.com",
            settings=env["settings"])
        assert creds == ("tester@example.com", TEST_PASSWORD,
                         "https://shop.example.com/login")
        # Unverified hostname never yields credentials.
        assert domains_service.get_test_account_credentials(
            db, ids["alice"], "pending.example.com",
            settings=env["settings"]) is None
    finally:
        db.close()
    # Login URL on another host refused.
    bad = client.put(
        f"/api/domains/{ids['verified']}/test-account",
        json={"username": "t", "password": "p",
              "login_url": "https://evil.example.net/login"})
    assert bad.status_code == 422
    # Remove clears it.
    removed = client.delete(
        f"/api/domains/{ids['verified']}/test-account")
    assert removed.status_code == 200
    assert removed.json()["has_test_account"] is False


# ---------------------------------------------------------------- coverage

def test_login_failure_is_limited_coverage_not_full():
    pages = [PageCoverageFacts(url="https://shop.example.com/",
                               audited=True, elements_seen=40)]
    failed = compute_coverage(
        pages, authenticated=False, login_failed=True)
    assert failed["level"] == "limited"
    assert failed["blocked_reason"] == "login_failed"
    assert failed["authenticated"] is False
    ok = compute_coverage(pages, authenticated=True)
    assert ok["level"] == "full"
    assert ok["authenticated"] is True


def test_orchestrator_refuses_credentials_for_unverified():
    config = ScanConfig(target_url="https://example.com/",
                        mode=ScanMode.SAFE_LIVE)
    creds = TestAccountCredentials(username="t", password="p")
    with pytest.raises(PolicyViolation):
        asyncio.run(run_scan(
            config, domain_verified=False, login_credentials=creds,
            resolver=lambda host, port: ["93.184.216.34"],
        ))


# ------------------------------------------------------- login fixture site

_LOGIN_PAGE = """<!DOCTYPE html><html><head><title>Sign in</title></head>
<body><h1>Sign in</h1>
<form method="post" action="/login">
<label>Email <input type="email" name="email"></label>
<label>Password <input type="password" name="password"></label>
<button type="submit">Log in</button>
</form>{error}</body></html>"""

_HOME = """<!DOCTYPE html><html><head><title>Shop</title></head>
<body><h1>Shop home</h1><a href="/login">Log in</a>
<a href="/dashboard">Dashboard</a></body></html>"""

# Logout hides inside a closed menu; only an account icon shows.
# Login proof must still succeed (multi-signal), not demand a
# visible "Log out".
_DASHBOARD = """<!DOCTYPE html><html><head><title>Dashboard</title></head>
<body><h1>Welcome back, tester</h1><p>Your orders and invoices</p>
<a href="/account" aria-label="Account">&#128100;</a>
<div style="display:none"><a href="/logout">Log out</a></div>
</body></html>"""


class _Handler(BaseHTTPRequestHandler):
    def _send(self, body, status=200, headers=None):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        authed = "session=fixture-session" in (
            self.headers.get("Cookie") or "")
        if self.path == "/":
            self._send(_HOME)
        elif self.path == "/login":
            self._send(_LOGIN_PAGE.format(error=""))
        elif self.path == "/dashboard":
            if authed:
                self._send(_DASHBOARD)
            else:
                self._send("", status=302, headers={"Location": "/login"})
        else:
            self._send("not found", status=404)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        form = parse_qs(self.rfile.read(length).decode("utf-8"))
        if self.path == "/login" and form.get("password") == [TEST_PASSWORD]:
            self._send("", status=302, headers={
                "Location": "/dashboard",
                "Set-Cookie": "session=fixture-session; Path=/",
            })
        else:
            self._send(_LOGIN_PAGE.format(
                error="<p>Invalid email or password</p>"))

    def log_message(self, *_args):
        pass


@pytest.fixture(scope="module")
def fixture_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


def _runner(url, storage_state=None):
    guardrails = GuardrailConfig(allow_local_targets=True)
    target = validate_target_url(url, config=guardrails)
    config = ScanConfig(target_url=url, mode=ScanMode.SAFE_LIVE,
                        viewports=[DESKTOP])
    policy = policy_for_mode(ScanMode.SAFE_LIVE, is_local_demo=True)
    return BrowserRunner(
        config, policy, target, guardrail_config=guardrails,
        storage_state=storage_state)


def test_login_fixture_reaches_authenticated_page(fixture_url):
    async def run():
        runner = _runner(fixture_url)
        try:
            result = await perform_login(
                runner, fixture_url,
                TestAccountCredentials(
                    username="tester@example.com",
                    password=TEST_PASSWORD))
            assert result.ok, result.reason
            assert result.storage_state
            assert TEST_PASSWORD not in str(result.storage_state)
            # Session reused in a fresh context: dashboard opens
            # without bouncing to /login.
            authed = _runner(fixture_url,
                             storage_state=result.storage_state)
            try:
                handle = await authed.new_page(DESKTOP)
                try:
                    await handle.goto(fixture_url + "dashboard")
                    await handle.page.wait_for_timeout(400)
                    body = await handle.page.inner_text("body")
                    assert "Welcome back" in body
                    assert "/login" not in handle.page.url
                finally:
                    await handle.close()
            finally:
                await authed.close()
        finally:
            await runner.close()

    try:
        asyncio.run(run())
    except PlaywrightNotInstalledError:
        pytest.skip("Playwright/Chromium not installed")


def test_login_fixture_wrong_password_rejected(fixture_url):
    async def run():
        runner = _runner(fixture_url)
        try:
            result = await perform_login(
                runner, fixture_url,
                TestAccountCredentials(
                    username="tester@example.com",
                    password="wrong-password"))
            assert not result.ok
            assert result.reason == "login_rejected"
            assert result.storage_state is None
        finally:
            await runner.close()

    try:
        asyncio.run(run())
    except PlaywrightNotInstalledError:
        pytest.skip("Playwright/Chromium not installed")

def test_unreadable_saved_account_is_distinct_from_missing(env):
    ids = env["ids"]
    with env["Session"]() as db:
        domain = db.get(Domain, ids["verified"])
        lookup = domains_service.get_test_account_credentials
        args = (db, ids["alice"], domain.hostname)
        assert lookup(*args, settings=env["settings"]) is None
        domain.test_account_ciphertext = encrypt_credentials(
            generate_key(), "tester@example.com", TEST_PASSWORD)
        db.commit()
        with pytest.raises(CredentialDecryptError) as caught:
            lookup(*args, settings=env["settings"])
        assert TEST_PASSWORD not in str(caught.value)
        assert lookup(db, ids["bob"], domain.hostname, settings=env["settings"]) is None


@pytest.mark.parametrize("mode,limit", [(ScanMode.SAFE_LIVE, 20000), (ScanMode.FULL_CHAOS, 40000)])
def test_scan_budget_shared_across_replays(mode, limit):
    from app.engine.runner import RequestBudget
    runs = [_runner("http://localhost:3001/") for _ in range(3)]
    budget = RequestBudget(policy_for_mode(mode, domain_verified=True).max_requests_per_scan)
    for r in runs:
        r.budget = budget
    for i in range(limit):
        assert runs[i % 3]._spend_request_budget()
    assert not any(r._spend_request_budget() for r in runs)
    assert all(r.budget_exceeded for r in runs)
    assert sum(r.request_count for r in runs) == budget.used == limit
    assert _runner("http://localhost:3001/")._spend_request_budget()


def test_private_pages_never_enter_capture_pool(tmp_path):
    from unittest.mock import AsyncMock, Mock
    async def exercise():
        runner = _runner("http://localhost:3001/")
        runner.storage_dir = tmp_path
        runner.start = AsyncMock()
        runner._browser = Mock()
        context = Mock()
        context.new_page = AsyncMock()
        context.close = AsyncMock()
        context.route = AsyncMock()
        runner._browser.new_context = AsyncMock(return_value=context)
        runner._wire_websockets = AsyncMock()
        runner._wire_capture = Mock()
        h = await runner.new_page(DESKTOP, private=True)
        assert not runner.active_handles
        assert await h.screenshot("login") is None
        h.page.screenshot.assert_not_called()
        runner._wire_capture.assert_not_called()
        context.route.assert_awaited_once()
        runner._wire_websockets.assert_awaited_once()
        await h.close()
        public = await runner.new_page(DESKTOP)
        assert runner.active_handles == [public]
        runner._wire_capture.assert_called_once_with(public)
        await public.close()
    asyncio.run(exercise())


@pytest.mark.parametrize("path,body,controls,expected", [
    ("/otp", "Enter a code",
     [{"text": "Log out", "aria": "", "title": "", "href": "/logout"}],
     False),
    ("/dashboard", "Verification code",
     [{"text": "Log out", "aria": "", "title": "", "href": "/logout"}],
     False),
    ("/challenge", "رمز التحقق",
     [{"text": "Log out", "aria": "", "title": "", "href": "/logout"}],
     False),
    ("/dashboard", "Welcome", [], False),
    ("/dashboard", "Welcome",
     [{"text": "Log out", "aria": "", "title": "", "href": "/logout"}],
     True),
    # Hidden logout menu: only an account icon is visible.
    ("/dashboard", "Welcome back",
     [{"text": "", "aria": "Account", "title": "", "href": "/account"}],
     True),
])
def test_auth_requires_positive_control_without_challenge(
        path, body, controls, expected):
    from unittest.mock import AsyncMock, Mock
    from app.engine.login import _signed_in_view
    page = Mock(url="https://shop.example.com" + path)
    page.inner_text = AsyncMock(return_value=body)
    page.evaluate = AsyncMock(return_value=controls)
    locator = page.locator.return_value
    locator.count = AsyncMock(return_value=0)
    # _visible_password_field walks password inputs: none visible.
    assert asyncio.run(_signed_in_view(
        page, "https://shop.example.com")) is expected


def _signals(**overrides):
    base = {
        "same_origin": True, "path": "/dashboard",
        "password_form": False, "challenge": False,
        "login_error": False, "logout_control": False,
        "account_control": False, "login_link": False,
        "words": frozenset({"welcome", "orders", "account"}),
    }
    base.update(overrides)
    return base


@pytest.mark.parametrize("authed,anon,changed,expected", [
    # Visible logout, anonymous gated by login form.
    (_signals(logout_control=True),
     _signals(path="/login", password_form=True, login_link=True,
              words=frozenset({"sign", "email", "password"})),
     True, True),
    # Hidden logout menu: account icon only, anonymous gated.
    (_signals(account_control=True),
     _signals(path="/login", password_form=True, login_link=True,
              words=frozenset({"sign", "email", "password"})),
     True, True),
    # Icon with no label at all: authenticated-only content vs a
    # login-gated anonymous view.
    (_signals(words=frozenset(
        {"welcome", "orders", "invoices", "settings", "profile"})),
     _signals(path="/login", password_form=True, login_link=True,
              words=frozenset({"sign", "email", "password"})),
     True, True),
    # Wrong password: form + error still shown.
    (_signals(path="/login", password_form=True, login_error=True),
     _signals(path="/login", password_form=True, login_link=True),
     True, False),
    # Public page identical with/without session: no proof, even
    # though a cookie changed.
    (_signals(path="/", words=frozenset({"shop", "home", "sale"})),
     _signals(path="/", words=frozenset({"shop", "home", "sale"})),
     True, False),
    # No session change: never proof.
    (_signals(logout_control=True),
     _signals(path="/login", password_form=True, login_link=True),
     False, False),
    # Challenge/OTP after submit: not signed in.
    (_signals(challenge=True, account_control=True),
     _signals(path="/login", password_form=True, login_link=True),
     True, False),
])
def test_login_proof_is_multi_signal_and_honest(
        authed, anon, changed, expected):
    from app.engine.login import _proof_verdict
    assert _proof_verdict(
        authed, anon, session_changed=changed) is expected


def test_login_proof_anon_forbidden_counts():
    from app.engine.login import _proof_verdict
    assert _proof_verdict(
        _signals(), _signals(path="/dashboard"),
        session_changed=True, anon_status=403) is True
    assert _proof_verdict(
        _signals(password_form=True), _signals(),
        session_changed=True, anon_status=403) is False


def test_session_changed_detects_cookie_and_storage():
    from app.engine.login import _session_changed
    before = {"cookies": [{"name": "a", "domain": "x", "path": "/",
                            "value": "1"}], "origins": []}
    after = {"cookies": [{"name": "a", "domain": "x", "path": "/",
                           "value": "2"}], "origins": []}
    assert _session_changed(before, after) is True
    assert _session_changed(before, before) is False
    token = {"cookies": [], "origins": [{
        "origin": "https://x", "localStorage": [
            {"name": "token", "value": "t"}]}]}
    assert _session_changed({"cookies": [], "origins": []},
                            token) is True


def test_reused_session_must_distinguish_private_view(monkeypatch):
    from unittest.mock import AsyncMock, Mock
    from app.engine import login
    root = "https://shop.example.com/"
    runner = Mock(storage_state=None)
    h = Mock()
    h.goto = AsyncMock(return_value=Mock(status=200))
    h.close = AsyncMock()
    h.page.url = root + "dashboard"
    h.page.wait_for_timeout = AsyncMock()
    runner.new_page = AsyncMock(return_value=h)
    authed = _signals(account_control=True)
    anon = _signals(path="/login", password_form=True,
                    login_link=True,
                    words=frozenset({"sign", "email"}))
    monkeypatch.setattr(
        login, "_page_signals",
        AsyncMock(side_effect=[authed, anon]))
    assert asyncio.run(login._confirm_session(
        runner, DESKTOP, root, h.page.url, {"cookies": []},
        session_changed=True)) is True
    assert runner.storage_state is None
    assert all(c.kwargs["private"]
               for c in runner.new_page.await_args_list)
    assert h.close.await_count == runner.new_page.await_count


def test_request_budget_exhaustion_discloses_limited_coverage():
    page = PageCoverageFacts(url="https://shop.example.com/", audited=True, elements_seen=40)
    coverage = compute_coverage([page], budget_exceeded=True)
    assert coverage["level"] == "limited"
    assert coverage["blocked_reason"] == "request_budget"
    assert compute_coverage([], budget_exceeded=True)["level"] == "blocked"


def test_saved_login_stays_on_verified_origin():
    from app.engine.login import _same_origin
    root = "https://shop.example.com"
    assert _same_origin(root + "/login", root)
    assert not _same_origin("https://other.example.com/login", root)
    assert not _same_origin("http://shop.example.com/login", root)
    assert not _same_origin("https://shop.example.com:8443/login", root)
