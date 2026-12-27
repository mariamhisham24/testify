"""Email confirmation + password reset.

Additive and reversible:
- users.email_verified_at (nullable). Existing accounts are
  backfilled as verified at their created_at, so nobody who signed
  up before confirmation existed gets locked out.
- auth_tokens: hashed, expiring, single-use link tokens.

Revision ID: 0002_email_confirmation_reset
Revises: 0001_baseline
Create Date: 2026-12-25
"""

from alembic import op
import sqlalchemy as sa

revision = "0002_email_confirmation_reset"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Grandfather existing accounts: they registered before email
    # confirmation existed and must keep signing in.
    op.execute(
        "UPDATE users SET email_verified_at = created_at "
        "WHERE email_verified_at IS NULL"
    )
    op.create_table(
        "auth_tokens",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("purpose", sa.String(32), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_auth_tokens_user_id", "auth_tokens", ["user_id"])
    op.create_index("ix_auth_tokens_purpose", "auth_tokens", ["purpose"])
    op.create_index("ix_auth_tokens_token_hash", "auth_tokens",
                    ["token_hash"], unique=True)


def downgrade() -> None:
    op.drop_table("auth_tokens")
    with op.batch_alter_table("users") as batch:
        batch.drop_column("email_verified_at")
