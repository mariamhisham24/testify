"""Baseline: the six tables that already exist in production (Neon),
created originally by SQLAlchemy create_all before Alembic existed.

On the real database this revision is STAMPED, never run: the tables
are already there with data. On a fresh database it creates them so
`alembic upgrade head` reproduces the full schema from nothing.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-25
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def _json():
    # JSONB on Postgres (the real schema), plain JSON elsewhere so a
    # fresh SQLite test database can apply the same migration.
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _embedding():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        from pgvector.sqlalchemy import Vector

        return Vector(384)
    return sa.Text()


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "users",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("full_name", sa.String(255), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("plan", sa.String(50), nullable=False),
        sa.Column("credits_remaining", sa.Integer(), nullable=False),
        sa.Column("github_handle", sa.String(120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "domains",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("hostname", sa.String(255), nullable=False),
        sa.Column("verification_token", sa.String(128), nullable=False),
        sa.Column("verification_method", sa.String(32), nullable=False),
        sa.Column("is_verified", sa.Boolean(), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_domains_user_id", "domains", ["user_id"])
    op.create_index("ix_domains_hostname", "domains", ["hostname"])

    op.create_table(
        "scans",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("target_url", sa.Text(), nullable=False),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("checks_config", _json(), nullable=False),
        sa.Column("health_score", sa.Integer(), nullable=True),
        sa.Column("clarity_score", sa.Integer(), nullable=True),
        sa.Column("breaking_point_vus", sa.Integer(), nullable=True),
        sa.Column("p95_latency_ms", sa.Float(), nullable=True),
        sa.Column("error_rate", sa.Float(), nullable=True),
        sa.Column("summary_verdict", sa.Text(), nullable=True),
        sa.Column("credit_refunded", sa.Boolean(), nullable=False,
                  server_default="false"),
        sa.Column("trace_logs", _json(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_scans_user_id", "scans", ["user_id"])

    op.create_table(
        "bugs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("scan_id", sa.String(36),
                  sa.ForeignKey("scans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("persona", sa.String(64), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("severity", sa.String(32), nullable=False),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("verified_2_of_2", sa.Boolean(), nullable=False),
        sa.Column("viewport", sa.String(32), nullable=False),
        sa.Column("repro_steps", _json(), nullable=False),
        sa.Column("screenshot_path", sa.Text(), nullable=True),
        sa.Column("annotated_screenshot_path", sa.Text(), nullable=True),
        sa.Column("rag_citation", sa.Text(), nullable=True),
        sa.Column("fix_snippet", sa.Text(), nullable=True),
        sa.Column("playwright_script", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_bugs_scan_id", "bugs", ["scan_id"])

    op.create_table(
        "rag_documents",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("namespace", sa.String(32), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("source", sa.String(255), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", _embedding(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_rag_documents_user_id", "rag_documents", ["user_id"])
    op.create_index("ix_rag_documents_namespace", "rag_documents", ["namespace"])

    op.create_table(
        "payment_orders",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("plan_name", sa.String(64), nullable=False),
        sa.Column("amount_egp", sa.Integer(), nullable=False),
        sa.Column("method", sa.String(32), nullable=False),
        sa.Column("reference_number", sa.String(128), nullable=False),
        sa.Column("sender_handle", sa.String(128), nullable=False),
        sa.Column("receipt_path", sa.Text(), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_payment_orders_user_id", "payment_orders", ["user_id"])


def downgrade() -> None:
    # Only ever run against a throwaway database: this drops the
    # baseline tables and everything in them.
    op.drop_table("payment_orders")
    op.drop_table("rag_documents")
    op.drop_table("bugs")
    op.drop_table("scans")
    op.drop_table("domains")
    op.drop_table("users")
