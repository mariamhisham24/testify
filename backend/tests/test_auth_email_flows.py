"""Email confirmation + password reset flows, end to end through the
API with the captured-outbox sender (nothing is really delivered).

Proves: register sends a confirmation link and does not sign you in;
login is blocked until confirmed; the link works once; password
reset works once and the old password dies; expired/invalid/reused
links are rejected identically; unknown-email requests answer
exactly like known ones and send nothing; raw tokens never touch
the database.
"""

import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@compiles(JSONB, "sqlite")
def _jsonb_as_json(_type, _compiler, **_kw):
    return "JSON"


from pydantic import ValidationError  # noqa: E402

from app.auth import emailer  # noqa: E402
from app.auth import router as auth_router  # noqa: E402
from app.config import Settings, settings  # noqa: E402
from app.db.database import Base, get_db  # noqa: E402
from app.db.models import AuthToken, User  # noqa: E402

PASSWORD = "correct-horse-10"
NEW_PASSWORD = "brand-new-pass-10"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine, tables=[User.__table__, AuthToken.__table__])
    Session = sessionmaker(bind=engine, autoflush=False)

    outbox = tmp_path / "outbox"
    monkeypatch.setattr(settings, "EMAIL_BACKEND", "outbox")
    monkeypatch.setattr(settings, "EMAIL_OUTBOX_DIR", str(outbox))
    monkeypatch.setattr(settings, "FRONTEND_URL", "http://localhost:3000")
    monkeypatch.setattr(settings, "AUTH_EMAIL_COOLDOWN_SECONDS", 0)
    auth_router._last_sent.clear()

    app = FastAPI()
    app.include_router(auth_router.router)

    def override_db():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db
    return {"client": TestClient(app), "Session": Session, "outbox": outbox}


def sent_emails(env):
    if not env["outbox"].exists():
        return []
    emails = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in env["outbox"].glob("*.json")
    ]
    return sorted(emails, key=lambda e: e["captured_at"])


def token_from(email):
    match = re.search(r"token=([A-Za-z0-9_\-]+)", email["body"])
    assert match, email["body"]
    return match.group(1)


def register(env, email="new@example.com", password=PASSWORD):
    return env["client"].post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "New User",
            "password": password,
            "accepted_terms": True,
        },
    )


def login(env, email="new@example.com", password=PASSWORD):
    return env["client"].post(
        "/api/auth/login", json={"email": email, "password": password}
    )


def register_and_confirm(env, email="new@example.com"):
    assert register(env, email).status_code == 201
    token = token_from(sent_emails(env)[-1])
    res = env["client"].post("/api/auth/confirm-email", json={"token": token})
    assert res.status_code == 200, res.text
    return token


def test_register_confirm_then_sign_in(env):
    res = register(env)
    assert res.status_code == 201
    assert "access_token" not in res.json()  # not signed in yet

    emails = sent_emails(env)
    assert len(emails) == 1
    assert emails[0]["to"] == "new@example.com"
    assert emails[0]["delivered"] is False  # captured outbox, honestly
    assert "/confirm-email?token=" in emails[0]["body"]

    # Correct password but unconfirmed: blocked with guidance.
    blocked = login(env)
    assert blocked.status_code == 403
    assert "confirm your email" in blocked.json()["detail"].lower()
    # Wrong password reveals nothing about confirmation state.
    assert login(env, password="wrong-password").status_code == 401

    token = token_from(emails[0])
    confirmed = env["client"].post("/api/auth/confirm-email", json={"token": token})
    assert confirmed.status_code == 200

    ok = login(env)
    assert ok.status_code == 200
    assert ok.json()["user"]["email_verified"] is True
    assert ok.json()["user"]["credits_remaining"] == 4

    # The same link cannot be replayed.
    replay = env["client"].post("/api/auth/confirm-email", json={"token": token})
    assert replay.status_code == 400


def test_register_existing_email_is_indistinguishable(env):
    first = register(env)
    register_and_confirm_token = token_from(sent_emails(env)[-1])
    env["client"].post(
        "/api/auth/confirm-email", json={"token": register_and_confirm_token}
    )
    before = len(sent_emails(env))
    again = register(env)  # same verified address
    assert again.status_code == first.status_code == 201
    assert again.json() == first.json()
    assert len(sent_emails(env)) == before  # no mail, no leak


def test_password_reset_flow_and_old_password_dies(env):
    register_and_confirm(env)
    assert login(env).status_code == 200

    res = env["client"].post(
        "/api/auth/forgot-password", json={"email": "new@example.com"}
    )
    assert res.status_code == 200
    reset_email = sent_emails(env)[-1]
    assert "/reset-password?token=" in reset_email["body"]
    token = token_from(reset_email)

    reset = env["client"].post(
        "/api/auth/reset-password",
        json={"token": token, "new_password": NEW_PASSWORD},
    )
    assert reset.status_code == 200
    assert login(env, password=PASSWORD).status_code == 401
    assert login(env, password=NEW_PASSWORD).status_code == 200

    # Single use: replaying the reset link fails generically.
    replay = env["client"].post(
        "/api/auth/reset-password",
        json={"token": token, "new_password": "another-pass-10"},
    )
    assert replay.status_code == 400
    assert login(env, password=NEW_PASSWORD).status_code == 200


def test_unknown_email_answers_identically_and_sends_nothing(env):
    register_and_confirm(env)
    before = len(sent_emails(env))

    known = env["client"].post(
        "/api/auth/forgot-password", json={"email": "new@example.com"}
    )
    unknown = env["client"].post(
        "/api/auth/forgot-password", json={"email": "ghost@example.com"}
    )
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()
    # Exactly one new email: the known account's. Nothing to the ghost.
    new_emails = sent_emails(env)[before:]
    assert [e["to"] for e in new_emails] == ["new@example.com"]

    known_resend = env["client"].post(
        "/api/auth/resend-confirmation", json={"email": "new@example.com"}
    )
    unknown_resend = env["client"].post(
        "/api/auth/resend-confirmation", json={"email": "ghost@example.com"}
    )
    assert known_resend.json() == unknown_resend.json() == known.json()


def test_expired_and_invalid_links_rejected_identically(env):
    register(env)
    token = token_from(sent_emails(env)[-1])

    # Backdate the stored token past its expiry.
    db = env["Session"]()
    row = db.query(AuthToken).first()
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    db.close()

    expired = env["client"].post("/api/auth/confirm-email", json={"token": token})
    invalid = env["client"].post(
        "/api/auth/confirm-email", json={"token": "not-a-real-token"}
    )
    assert expired.status_code == invalid.status_code == 400
    assert expired.json() == invalid.json()
    # Still unconfirmed afterwards.
    assert login(env).status_code == 403


def test_new_link_invalidates_the_previous_one(env):
    register(env)
    first_token = token_from(sent_emails(env)[-1])
    env["client"].post(
        "/api/auth/resend-confirmation", json={"email": "new@example.com"}
    )
    second_token = token_from(sent_emails(env)[-1])
    assert first_token != second_token

    stale = env["client"].post(
        "/api/auth/confirm-email", json={"token": first_token}
    )
    assert stale.status_code == 400
    fresh = env["client"].post(
        "/api/auth/confirm-email", json={"token": second_token}
    )
    assert fresh.status_code == 200
    assert login(env).status_code == 200


def test_raw_token_is_never_stored(env):
    register(env)
    raw = token_from(sent_emails(env)[-1])
    db = env["Session"]()
    rows = db.query(AuthToken).all()
    assert len(rows) == 1
    assert rows[0].token_hash != raw
    assert raw not in rows[0].token_hash
    assert len(rows[0].token_hash) == 64  # sha256 hex
    db.close()


def test_reset_also_confirms_unconfirmed_account(env):
    register(env)  # unconfirmed
    env["client"].post(
        "/api/auth/forgot-password", json={"email": "new@example.com"}
    )
    token = token_from(sent_emails(env)[-1])
    res = env["client"].post(
        "/api/auth/reset-password",
        json={"token": token, "new_password": NEW_PASSWORD},
    )
    assert res.status_code == 200
    # Inbox ownership proven by the link: sign-in works now.
    assert login(env, password=NEW_PASSWORD).status_code == 200


def test_brevo_is_primary_when_configured(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_BACKEND", "auto")
    monkeypatch.setattr(settings, "BREVO_API_KEY", "test-key-not-real")
    monkeypatch.setattr(settings, "EMAIL_FROM", "sender@example.com")
    monkeypatch.setattr(settings, "EMAIL_FROM_NAME", "Testify")
    captured = {}

    class FakeResponse:
        status_code = 201

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.update(url=url, headers=headers, json=json, timeout=timeout)
        return FakeResponse()

    monkeypatch.setattr(emailer.httpx, "post", fake_post)
    assert emailer.active_email_backend() == "brevo"
    assert emailer.send_email("user@example.com", "Subject", "Body") == "brevo"
    assert captured["url"] == "https://api.brevo.com/v3/smtp/email"
    assert captured["headers"]["api-key"] == "test-key-not-real"
    assert captured["json"] == {
        "sender": {"email": "sender@example.com", "name": "Testify"},
        "to": [{"email": "user@example.com"}],
        "subject": "Subject",
        "textContent": "Body",
    }
    assert "test-key-not-real" not in json.dumps(captured["json"])


def test_auto_falls_back_to_captured_outbox_without_brevo_key(env, monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_BACKEND", "auto")
    monkeypatch.setattr(settings, "BREVO_API_KEY", "")
    monkeypatch.setattr(settings, "EMAIL_FROM", "")
    assert emailer.active_email_backend() == "outbox"
    assert emailer.send_email("user@example.com", "Subject", "Body") == "outbox"
    emails = sent_emails(env)
    assert len(emails) == 1
    assert emails[0]["backend"] == "outbox"
    assert emails[0]["delivered"] is False


def test_brevo_failure_reports_status_without_secret_or_link(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_BACKEND", "brevo")
    monkeypatch.setattr(settings, "BREVO_API_KEY", "test-key-not-real")
    monkeypatch.setattr(settings, "EMAIL_FROM", "sender@example.com")

    class FakeResponse:
        status_code = 401

    monkeypatch.setattr(
        emailer.httpx, "post", lambda *args, **kwargs: FakeResponse())
    with pytest.raises(RuntimeError) as excinfo:
        emailer.send_email(
            "user@example.com", "Subject",
            "https://example.com/confirm-email?token=secret-token")
    message = str(excinfo.value)
    assert "HTTP 401" in message
    assert "test-key-not-real" not in message
    assert "secret-token" not in message


def test_production_requires_brevo_or_smtp_sender():
    from app.security.credentials import generate_key

    # Isolate the email validation from the independent production key check.
    base = dict(
        CREDENTIALS_ENCRYPTION_KEY=generate_key(),
        _env_file=None,
        ENVIRONMENT="production",
        JWT_SECRET="x" * 40,
        DATABASE_URL="postgresql://user:pass@host/db",
        CORS_ORIGINS="https://testify.example.com",
        FRONTEND_URL="https://testify.example.com",
    )
    with pytest.raises(ValidationError):
        Settings(**base)  # auto with no Brevo key: would swallow mail
    configured = Settings(
        **base,
        BREVO_API_KEY="test-key-not-real",
        EMAIL_FROM="sender@example.com",
        EMAIL_FROM_NAME="Testify",
    )
    assert configured.EMAIL_BACKEND == "auto"


def test_confirmation_link_roundtrips_special_characters(monkeypatch):
    # Whatever charset a token uses, the emailed link must parse back
    # to the exact raw token the backend hashed.
    from urllib.parse import parse_qs, urlparse

    monkeypatch.setattr(settings, "FRONTEND_URL", "http://localhost:3000")
    raw = "a+b/c=d&e f-_g~h"
    link = emailer.confirmation_link(raw)
    assert parse_qs(urlparse(link).query)["token"] == [raw]
    assert "token=a+b" not in link  # '+' would decode as a space


def test_brevo_payload_carries_html_anchor_with_full_link(monkeypatch):
    # Regression (2026-12-25): plain-text-only mail was linkified by
    # the receiving client and the confirm link arrived truncated at
    # '?' with an empty query, so the token never reached the API.
    # The Brevo payload must carry an HTML part whose href is the
    # complete link, alongside the plain-text part.
    monkeypatch.setattr(settings, "EMAIL_BACKEND", "auto")
    monkeypatch.setattr(settings, "BREVO_API_KEY", "test-key-not-real")
    monkeypatch.setattr(settings, "EMAIL_FROM", "sender@example.com")
    monkeypatch.setattr(settings, "EMAIL_FROM_NAME", "Testify")
    monkeypatch.setattr(settings, "FRONTEND_URL", "http://localhost:3000")
    captured = {}

    class FakeResponse:
        status_code = 201

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.update(json=json)
        return FakeResponse()

    monkeypatch.setattr(emailer.httpx, "post", fake_post)
    raw = "AbC-_xYz09-_qWeRtY1234567890abcdEFGH-_ij"
    subject, body = emailer.build_confirmation_email(raw)
    html_body = emailer.build_confirmation_email_html(raw)
    assert emailer.send_email(
        "user@example.com", subject, body, html_body=html_body) == "brevo"
    link = emailer.confirmation_link(raw)
    assert link in captured["json"]["textContent"]
    assert f'href="{link}"' in captured["json"]["htmlContent"]


def test_register_email_includes_html_part_with_same_token(env):
    assert register(env).status_code == 201
    email = sent_emails(env)[-1]
    token = token_from(email)
    assert email["html_body"]
    assert f'href="http://localhost:3000/confirm-email?token={token}"' \
        in email["html_body"]
