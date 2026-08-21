"""add append-only usage event ledger"""

from alembic import op
import sqlalchemy as sa


revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "sqlite":
        # UsageEvent keeps deleted Job ids forever. AUTOINCREMENT prevents SQLite
        # from reusing a deleted AnalysisJob id and violating the ledger's unique key.
        with op.batch_alter_table(
            "analysisjob",
            recreate="always",
            table_kwargs={"sqlite_autoincrement": True},
        ):
            pass

    op.create_table(
        "usageevent",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("source_type", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id"),
    )
    op.create_index("ix_usageevent_user_id", "usageevent", ["user_id"])
    op.create_index("ix_usageevent_created_at", "usageevent", ["created_at"])
    op.execute(
        """INSERT INTO usageevent (user_id, job_id, source_type, created_at)
        SELECT user_id, id, source_type, created_at
        FROM analysisjob"""
    )
    _create_immutability_triggers(dialect)


def _create_immutability_triggers(dialect: str) -> None:
    if dialect == "sqlite":
        op.execute(
            """CREATE TRIGGER prevent_usageevent_update
            BEFORE UPDATE ON usageevent
            BEGIN
                SELECT RAISE(ABORT, 'usageevent is append-only');
            END"""
        )
        op.execute(
            """CREATE TRIGGER prevent_usageevent_delete
            BEFORE DELETE ON usageevent
            BEGIN
                SELECT RAISE(ABORT, 'usageevent is append-only');
            END"""
        )
    elif dialect == "postgresql":
        for operation in ("update", "delete"):
            op.execute(
                f"""CREATE TRIGGER prevent_usageevent_{operation}
                BEFORE {operation.upper()} ON usageevent
                FOR EACH ROW EXECUTE FUNCTION prevent_append_only_mutation()"""
            )


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS prevent_usageevent_update ON usageevent")
        op.execute("DROP TRIGGER IF EXISTS prevent_usageevent_delete ON usageevent")
    else:
        op.execute("DROP TRIGGER IF EXISTS prevent_usageevent_update")
        op.execute("DROP TRIGGER IF EXISTS prevent_usageevent_delete")
    op.drop_index("ix_usageevent_created_at", table_name="usageevent")
    op.drop_index("ix_usageevent_user_id", table_name="usageevent")
    op.drop_table("usageevent")

    if dialect == "sqlite":
        with op.batch_alter_table(
            "analysisjob",
            recreate="always",
            table_kwargs={"sqlite_autoincrement": False},
        ):
            pass
