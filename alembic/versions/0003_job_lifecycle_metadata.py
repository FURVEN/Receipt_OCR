"""add reliable job lifecycle and provider metadata"""

from alembic import op
import sqlalchemy as sa


revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("analysisjob", sa.Column("error_code", sa.String(), nullable=True))
    op.add_column(
        "analysisjob",
        sa.Column("ocr_provider", sa.String(), nullable=False, server_default="mock"),
    )
    op.add_column(
        "analysisjob",
        sa.Column("llm_provider", sa.String(), nullable=False, server_default="mock"),
    )
    op.add_column(
        "analysisjob",
        sa.Column("fallback_used", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("analysisjob", sa.Column("processing_ms", sa.Integer(), nullable=True))
    op.add_column("analysisjob", sa.Column("processing_started_at", sa.DateTime(), nullable=True))
    op.add_column("analysisjob", sa.Column("completed_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("analysisjob", "completed_at")
    op.drop_column("analysisjob", "processing_started_at")
    op.drop_column("analysisjob", "processing_ms")
    op.drop_column("analysisjob", "fallback_used")
    op.drop_column("analysisjob", "llm_provider")
    op.drop_column("analysisjob", "ocr_provider")
    op.drop_column("analysisjob", "error_code")
