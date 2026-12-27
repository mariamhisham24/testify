"""Saved test account per verified domain (authenticated scans).

Additive and reversible: three nullable columns on domains. The
credentials themselves live only in test_account_ciphertext, a
Fernet-encrypted blob under the server key; no plaintext username
or password column exists.

Revision ID: 0003_domain_test_account
Revises: 0002_email_confirmation_reset
Create Date: 2026-12-27
"""

from alembic import op
import sqlalchemy as sa

revision = "0003_domain_test_account"
down_revision = "0002_email_confirmation_reset"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "domains",
        sa.Column("test_account_ciphertext", sa.Text(), nullable=True),
    )
    op.add_column(
        "domains",
        sa.Column("test_account_login_url", sa.String(2048), nullable=True),
    )
    op.add_column(
        "domains",
        sa.Column("test_account_saved_at",
                  sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    with op.batch_alter_table("domains") as batch:
        batch.drop_column("test_account_saved_at")
        batch.drop_column("test_account_login_url")
        batch.drop_column("test_account_ciphertext")
