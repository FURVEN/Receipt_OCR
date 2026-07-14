"""add source object key to analysis jobs"""

from alembic import op
import sqlalchemy as sa


revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("analysisjob", sa.Column("source_object_key", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("analysisjob", "source_object_key")
