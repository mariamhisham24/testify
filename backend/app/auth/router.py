"""Account auth: register -> email confirmation -> sign in, plus
password reset.

Privacy rules that shape every response here:
- Register, resend-confirmation and forgot-password answer with the
  exact same generic message whether or not the email has an
  account, so these endpoints cannot be used to probe who signed up.
- Confirmation/reset links expire, work once, and invalid vs expired
  vs already-used are indistinguishable in the response.
- Login reveals "confirm your email" only after the correct
  password, never to someone guessing.
"""

import sys
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app.auth.emailer import (
    build_confirmation_email,
    build_confirmation_email_html,
    build_reset_email,
    build_reset_email_html,
    send_email,
)
from app.auth.security import create_access_token, get_current_user, hash_password, verify_password
from app.auth.tokens import PURPOSE_CONFIRM, PURPOSE_RESET, consume_token, issue_token
from app.config import settings
from app.db.database import get_db
from app.db.models import User

router = APIRouter(prefix="/api/auth", tags=["auth"])

GENERIC_LINK_MESSAGE = "If an account exists for this email, we sent a link. Check your inbox."
GENERIC_REGISTER_MESSAGE = (
    "Check your email for a confirmation link to activate your account."
)
INVALID_LINK_MESSAGE = "This link is invalid or has expired. Request a new one."

# (purpose, email) -> monotonic time of last send. Suppresses repeat
# mail inside the cooldown; the HTTP response never changes.
_last_sent: dict[tuple[str, str], float] = {}


class RegisterRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=120)
    # bcrypt only uses the first 72 bytes; cap there so two different
    # passwords can never silently hash as the same one.
    password: str = Field(min_length=10, max_length=72)
    # Consent must be explicit, never defaulted to True.
    accepted_terms: bool = False


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class EmailOnlyRequest(BaseModel):
    email: EmailStr


class ConfirmEmailRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=10, max_length=72)


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: dict


class MessageResponse(BaseModel):
    message: str


def _user_dict(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "plan": user.plan,
        "credits_remaining": user.credits_remaining,
        "email_verified": user.email_verified_at is not None,
    }


def _send_account_email(db: Session, user: User, purpose: str) -> None:
    """Issue a token and email the link, honoring the cooldown.

    Failures are swallowed (logged without the link) so callers can
    keep answering generically; the user can always request a resend.
    """
    key = (purpose, user.email)
    now = time.monotonic()
    cooldown = settings.AUTH_EMAIL_COOLDOWN_SECONDS
    if cooldown and now - _last_sent.get(key, 0.0) < cooldown:
        return
    raw = issue_token(db, user, purpose)
    db.commit()
    if purpose == PURPOSE_CONFIRM:
        subject, body = build_confirmation_email(raw)
        html_body = build_confirmation_email_html(raw)
    else:
        subject, body = build_reset_email(raw)
        html_body = build_reset_email_html(raw)
    try:
        send_email(user.email, subject, body, html_body=html_body)
        _last_sent[key] = now
    except Exception as exc:  # sender down must not leak account state
        print(f"[auth-email] send failed purpose={purpose}: {type(exc).__name__}",
              file=sys.stderr)


@router.post("/register", response_model=MessageResponse,
             status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    if not payload.accepted_terms:
        raise HTTPException(status_code=400, detail="Terms of Service and Privacy Policy must be accepted")
    email = payload.email.lower()
    existing = db.query(User).filter(User.email == email).first()
    if existing is None:
        user = User(
            email=email,
            full_name=payload.full_name.strip(),
            password_hash=hash_password(payload.password),
            plan="free",
            credits_remaining=4,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        _send_account_email(db, user, PURPOSE_CONFIRM)
    elif existing.email_verified_at is None:
        # Same address, still unconfirmed: resend the link instead of
        # revealing that the account already exists.
        _send_account_email(db, existing, PURPOSE_CONFIRM)
    # Verified existing account: no mail, same generic answer.
    return MessageResponse(message=GENERIC_REGISTER_MESSAGE)


@router.post("/confirm-email", response_model=MessageResponse)
def confirm_email(payload: ConfirmEmailRequest, db: Session = Depends(get_db)):
    user = consume_token(db, payload.token, PURPOSE_CONFIRM)
    if user is None:
        db.rollback()
        raise HTTPException(status_code=400, detail=INVALID_LINK_MESSAGE)
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(timezone.utc)
    db.commit()
    return MessageResponse(message="Email confirmed. You can sign in now.")


@router.post("/resend-confirmation", response_model=MessageResponse)
def resend_confirmation(payload: EmailOnlyRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email.lower()).first()
    if user is not None and user.email_verified_at is None:
        _send_account_email(db, user, PURPOSE_CONFIRM)
    return MessageResponse(message=GENERIC_LINK_MESSAGE)


@router.post("/forgot-password", response_model=MessageResponse)
def forgot_password(payload: EmailOnlyRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email.lower()).first()
    if user is not None:
        _send_account_email(db, user, PURPOSE_RESET)
    return MessageResponse(message=GENERIC_LINK_MESSAGE)


@router.post("/reset-password", response_model=MessageResponse)
def reset_password(payload: ResetPasswordRequest, db: Session = Depends(get_db)):
    user = consume_token(db, payload.token, PURPOSE_RESET)
    if user is None:
        db.rollback()
        raise HTTPException(status_code=400, detail=INVALID_LINK_MESSAGE)
    user.password_hash = hash_password(payload.new_password)
    # Following the emailed link proves inbox ownership, so an
    # unconfirmed account becomes confirmed at the same time.
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(timezone.utc)
    db.commit()
    return MessageResponse(message="Password updated. Sign in with your new password.")


@router.post("/login", response_model=AuthResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email.lower()).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if user.email_verified_at is None:
        raise HTTPException(
            status_code=403,
            detail="Please confirm your email first, then sign in.",
        )

    token = create_access_token(user.id, user.email)
    return AuthResponse(access_token=token, user=_user_dict(user))


@router.get("/me")
def me(current_user: User = Depends(get_current_user)) -> dict:
    return {**_user_dict(current_user), "github_handle": current_user.github_handle}
