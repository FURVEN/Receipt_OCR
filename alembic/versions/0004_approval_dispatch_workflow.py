"""add approval, audit, and dry-run dispatch workflow"""

from alembic import op
import sqlalchemy as sa


revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user",
        sa.Column("is_approver", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "analysisjob",
        sa.Column("source_digest", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "analysisjob",
        sa.Column("deletion_started_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "voucherrevision",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"]),
        sa.ForeignKeyConstraint(["job_id"], ["analysisjob.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "content_hash"),
        sa.UniqueConstraint("job_id", "revision_number"),
    )
    op.create_index("ix_voucherrevision_content_hash", "voucherrevision", ["content_hash"])
    op.create_index("ix_voucherrevision_job_id", "voucherrevision", ["job_id"])
    op.create_table(
        "approvalrequest",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("revision_id", sa.Integer(), nullable=False),
        sa.Column("requested_by_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("reviewed_by_id", sa.Integer(), nullable=True),
        sa.Column("review_comment", sa.String(), nullable=True),
        sa.Column("requested_at", sa.DateTime(), nullable=False),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["requested_by_id"], ["user.id"]),
        sa.ForeignKeyConstraint(["reviewed_by_id"], ["user.id"]),
        sa.ForeignKeyConstraint(["revision_id"], ["voucherrevision.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_approvalrequest_requested_by_id", "approvalrequest", ["requested_by_id"])
    op.create_index("ix_approvalrequest_revision_id", "approvalrequest", ["revision_id"], unique=True)
    op.create_index("ix_approvalrequest_status", "approvalrequest", ["status"])
    op.create_table(
        "dispatchattempt",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("revision_id", sa.Integer(), nullable=False),
        sa.Column("approval_request_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("external_reference", sa.String(), nullable=True),
        sa.Column("error_code", sa.String(), nullable=True),
        sa.Column("requested_by_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["approval_request_id"], ["approvalrequest.id"]),
        sa.ForeignKeyConstraint(["requested_by_id"], ["user.id"]),
        sa.ForeignKeyConstraint(["revision_id"], ["voucherrevision.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_dispatchattempt_idempotency_key", "dispatchattempt", ["idempotency_key"], unique=True)
    op.create_index("ix_dispatchattempt_revision_id", "dispatchattempt", ["revision_id"])
    op.create_index("ix_dispatchattempt_status", "dispatchattempt", ["status"])
    op.create_table(
        "auditevent",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("subject_type", sa.String(), nullable=False),
        sa.Column("subject_id", sa.Integer(), nullable=False),
        sa.Column("revision_hash", sa.String(length=64), nullable=True),
        sa.Column("before_state", sa.String(), nullable=True),
        sa.Column("after_state", sa.String(), nullable=True),
        sa.Column("metadata_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["user.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_auditevent_action", "auditevent", ["action"])
    op.create_index("ix_auditevent_actor_user_id", "auditevent", ["actor_user_id"])
    op.create_index("ix_auditevent_created_at", "auditevent", ["created_at"])
    _create_immutability_triggers()


def _create_immutability_triggers() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "sqlite":
        for table in ("voucherrevision", "auditevent"):
            op.execute(
                f"""CREATE TRIGGER prevent_{table}_update
                BEFORE UPDATE ON {table}
                BEGIN
                    SELECT RAISE(ABORT, '{table} is append-only');
                END"""
            )
            op.execute(
                f"""CREATE TRIGGER prevent_{table}_delete
                BEFORE DELETE ON {table}
                BEGIN
                    SELECT RAISE(ABORT, '{table} is append-only');
                END"""
            )
    elif dialect == "postgresql":
        op.execute(
            """CREATE OR REPLACE FUNCTION prevent_append_only_mutation()
            RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
            END;
            $$ LANGUAGE plpgsql"""
        )
        for table in ("voucherrevision", "auditevent"):
            op.execute(
                f"""CREATE TRIGGER prevent_{table}_update
                BEFORE UPDATE ON {table}
                FOR EACH ROW EXECUTE FUNCTION prevent_append_only_mutation()"""
            )
            op.execute(
                f"""CREATE TRIGGER prevent_{table}_delete
                BEFORE DELETE ON {table}
                FOR EACH ROW EXECUTE FUNCTION prevent_append_only_mutation()"""
            )


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    for table in ("voucherrevision", "auditevent"):
        if dialect == "postgresql":
            op.execute(f"DROP TRIGGER IF EXISTS prevent_{table}_update ON {table}")
            op.execute(f"DROP TRIGGER IF EXISTS prevent_{table}_delete ON {table}")
        else:
            op.execute(f"DROP TRIGGER IF EXISTS prevent_{table}_update")
            op.execute(f"DROP TRIGGER IF EXISTS prevent_{table}_delete")
    if dialect == "postgresql":
        op.execute("DROP FUNCTION IF EXISTS prevent_append_only_mutation()")
    op.drop_index("ix_auditevent_created_at", table_name="auditevent")
    op.drop_index("ix_auditevent_actor_user_id", table_name="auditevent")
    op.drop_index("ix_auditevent_action", table_name="auditevent")
    op.drop_table("auditevent")
    op.drop_index("ix_dispatchattempt_status", table_name="dispatchattempt")
    op.drop_index("ix_dispatchattempt_revision_id", table_name="dispatchattempt")
    op.drop_index("ix_dispatchattempt_idempotency_key", table_name="dispatchattempt")
    op.drop_table("dispatchattempt")
    op.drop_index("ix_approvalrequest_status", table_name="approvalrequest")
    op.drop_index("ix_approvalrequest_revision_id", table_name="approvalrequest")
    op.drop_index("ix_approvalrequest_requested_by_id", table_name="approvalrequest")
    op.drop_table("approvalrequest")
    op.drop_index("ix_voucherrevision_job_id", table_name="voucherrevision")
    op.drop_index("ix_voucherrevision_content_hash", table_name="voucherrevision")
    op.drop_table("voucherrevision")
    op.drop_column("analysisjob", "deletion_started_at")
    op.drop_column("analysisjob", "source_digest")
    op.drop_column("user", "is_approver")
