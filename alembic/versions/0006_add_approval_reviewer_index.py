"""add approval reviewer lookup index

Revision ID: 0006
Revises: 0005
Create Date: 2026-07-15
"""

from alembic import op


revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_approvalrequest_reviewed_by_id",
        "approvalrequest",
        ["reviewed_by_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_approvalrequest_reviewed_by_id",
        table_name="approvalrequest",
    )
