from datetime import datetime, timezone
from uuid import uuid4
from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid4())


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    plan: Mapped[str] = mapped_column(String(50), default="free", nullable=False)
    credits_remaining: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    github_handle: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Null until the confirmation link is used. Accounts that existed
    # before email confirmation shipped were backfilled as verified
    # by migration 0002, so nobody already inside gets locked out.
    email_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    domains: Mapped[list["Domain"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    scans: Mapped[list["Scan"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    payment_orders: Mapped[list["PaymentOrder"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    auth_tokens: Mapped[list["AuthToken"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class Domain(Base):
    __tablename__ = "domains"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    hostname: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    verification_token: Mapped[str] = mapped_column(String(128), nullable=False)
    verification_method: Mapped[str] = mapped_column(String(32), default="well_known")
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Optional throwaway test account for authenticated scans of
    # this verified domain. Stored ONLY as a Fernet-encrypted blob
    # (app.security.credentials); username/password are never kept
    # in plaintext columns and never returned by the API.
    test_account_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    test_account_login_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    test_account_saved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    user: Mapped["User"] = relationship(back_populates="domains")


class Scan(Base):
    __tablename__ = "scans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    target_url: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(String(32), default="safe_live", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    checks_config: Mapped[dict] = mapped_column(JSONB, default=dict)
    health_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    clarity_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    breaking_point_vus: Mapped[int | None] = mapped_column(Integer, nullable=True)
    p95_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    summary_verdict: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Set exactly once when a charged credit is refunded (blocked
    # coverage / failure before start / enqueue failure). The
    # conditional UPDATE on this flag is the idempotency claim.
    credit_refunded: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False)
    # Per-scan PRD (paste/upload text supplied at scan creation),
    # tied to this scan's target hostname. Requirement coverage
    # reads ONLY this text (or a saved PRD for the same hostname);
    # a document uploaded for another site is never reused here.
    # The text itself is never echoed by the API/report — only
    # title/hostname/size metadata and extracted criteria quotes.
    prd_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    prd_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    prd_hostname: Mapped[str | None] = mapped_column(
        String(255), index=True, nullable=True)
    trace_logs: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User | None"] = relationship(back_populates="scans")
    bugs: Mapped[list["Bug"]] = relationship(back_populates="scan", cascade="all, delete-orphan")


class Bug(Base):
    __tablename__ = "bugs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    scan_id: Mapped[str] = mapped_column(ForeignKey("scans.id", ondelete="CASCADE"), index=True)
    persona: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    severity: Mapped[str] = mapped_column(String(32), default="medium", nullable=False)
    category: Mapped[str] = mapped_column(String(64), default="functional", nullable=False)
    verified_2_of_2: Mapped[bool] = mapped_column(Boolean, default=False)
    viewport: Mapped[str] = mapped_column(String(32), default="1440px")
    repro_steps: Mapped[list] = mapped_column(JSONB, default=list)
    screenshot_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    annotated_screenshot_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    rag_citation: Mapped[str | None] = mapped_column(Text, nullable=True)
    fix_snippet: Mapped[str | None] = mapped_column(Text, nullable=True)
    playwright_script: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    scan: Mapped["Scan"] = relationship(back_populates="bugs")


class RagDocument(Base):
    __tablename__ = "rag_documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    namespace: Mapped[str] = mapped_column(String(32), index=True, nullable=False)  # standards | fixes | prd
    # For user PRD chunks: the one hostname this document belongs
    # to. NULL (legacy uploads, platform knowledge) means "not
    # tied to a site" and such PRD chunks are never used for a
    # scan — one global document must not leak across websites.
    hostname: Mapped[str | None] = mapped_column(
        String(255), index=True, nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    source: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(384), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class PaymentOrder(Base):
    __tablename__ = "payment_orders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    plan_name: Mapped[str] = mapped_column(String(64), nullable=False)
    amount_egp: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(String(32), nullable=False)  # instapay | vodafone_cash
    reference_number: Mapped[str] = mapped_column(String(128), nullable=False)
    sender_handle: Mapped[str] = mapped_column(String(128), nullable=False)
    receipt_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending_verification", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    user: Mapped["User"] = relationship(back_populates="payment_orders")


class AuthToken(Base):
    """Single-use, expiring link token for email confirmation and
    password reset. Only the SHA-256 hash is stored: a database leak
    must not hand out working account links. A token is consumed by
    stamping used_at exactly once (conditional UPDATE claim)."""

    __tablename__ = "auth_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), index=True, nullable=False)  # confirm | reset
    token_hash: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    user: Mapped["User"] = relationship(back_populates="auth_tokens")
