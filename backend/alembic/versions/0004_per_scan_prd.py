"""Per-scan PRD + hostname-scoped PRD documents.

Additive and reversible: nullable columns only, no data rewrite.
``scans.prd_*`` holds the PRD text supplied at scan creation, tied
to that scan's target hostname. ``rag_documents.hostname`` ties a
saved PRD to one site; legacy rows keep NULL and are never reused
for a scan (a global document must not leak across websites).

Revision ID: 0004_per_scan_prd
Revises: 0003_domain_test_account
Create Date: 2026-12-27
"""

from alembic import op
import sqlalchemy as sa

revision = "0004_per_scan_prd"
down_revision = "0003_domain_test_account"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scans", sa.Column("prd_text", sa.Text(), nullable=True))
    op.add_column(
        "scans", sa.Column("prd_title", sa.String(255), nullable=True))
    op.add_column(
        "scans", sa.Column("prd_hostname", sa.String(255), nullable=True))
    op.create_index(
        "ix_scans_prd_hostname", "scans", ["prd_hostname"])
    op.add_column(
        "rag_documents",
        sa.Column("hostname", sa.String(255), nullable=True))
    op.create_index(
        "ix_rag_documents_hostname", "rag_documents", ["hostname"])


def downgrade() -> None:
    op.drop_index("ix_rag_documents_hostname", table_name="rag_documents")
    op.drop_index("ix_scans_prd_hostname", table_name="scans")
    with op.batch_alter_table("rag_documents") as batch:
        batch.drop_column("hostname")
    with op.batch_alter_table("scans") as batch:
        batch.drop_column("prd_hostname")
        batch.drop_column("prd_title")
        batch.drop_column("prd_text")
