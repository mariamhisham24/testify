"""Single-use expiring tokens for email confirmation / password reset.

The raw token exists only in the emailed link. The database stores
its SHA-256 hash, so reading the table never yields a working link.
Issuing a new token invalidates earlier unused ones for the same
purpose, and consuming stamps used_at through a conditional UPDATE
so the same link cannot be replayed, even concurrently.
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import AuthToken, User

PURPOSE_CONFIRM = "confirm"
PURPOSE_RESET = "reset"


def _hash(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _as_utc(value: datetime) -> datetime:
    # SQLite returns naive datetimes; everything we store is UTC.
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def issue_token(db: Session, user: User, purpose: str) -> str:
    """Create a fresh token, invalidating prior unused ones. Caller commits."""
    now = datetime.now(timezone.utc)
    db.execute(
        update(AuthToken)
        .where(
            AuthToken.user_id == user.id,
            AuthToken.purpose == purpose,
            AuthToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    if purpose == PURPOSE_CONFIRM:
        ttl = timedelta(hours=settings.CONFIRM_TOKEN_TTL_HOURS)
    else:
        ttl = timedelta(minutes=settings.RESET_TOKEN_TTL_MINUTES)
    raw = secrets.token_urlsafe(32)
    db.add(
        AuthToken(
            user_id=user.id,
            purpose=purpose,
            token_hash=_hash(raw),
            expires_at=now + ttl,
        )
    )
    db.flush()
    return raw


def consume_token(db: Session, raw_token: str, purpose: str) -> User | None:
    """Validate and burn a token. Returns the user, or None for any
    invalid / expired / already-used link (callers answer generically,
    so the three cases stay indistinguishable). Caller commits."""
    if not raw_token or len(raw_token) > 256:
        return None
    row = (
        db.query(AuthToken)
        .filter(AuthToken.token_hash == _hash(raw_token), AuthToken.purpose == purpose)
        .first()
    )
    if row is None or row.used_at is not None:
        return None
    now = datetime.now(timezone.utc)
    if _as_utc(row.expires_at) <= now:
        return None
    claimed = db.execute(
        update(AuthToken)
        .where(AuthToken.id == row.id, AuthToken.used_at.is_(None))
        .values(used_at=now)
    )
    if claimed.rowcount != 1:
        return None
    db.flush()
    return db.query(User).filter(User.id == row.user_id).first()
