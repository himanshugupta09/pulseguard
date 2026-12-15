"""initial PulseGuard schema

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )
    op.create_table(
        "monitored_endpoints",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("expected_status", sa.SmallInteger(), nullable=False),
        sa.Column(
            "body_contract",
            sa.JSON(none_as_null=True).with_variant(
                postgresql.JSONB(none_as_null=True), "postgresql"
            ),
            nullable=True,
        ),
        sa.Column(
            "strict_mode",
            sa.Boolean(),
            server_default=sa.text("(false)"),
            nullable=False,
        ),
        sa.Column(
            "interval_seconds",
            sa.Integer(),
            server_default=sa.text("(300)"),
            nullable=False,
        ),
        sa.Column(
            "enabled", sa.Boolean(), server_default=sa.text("(true)"), nullable=False
        ),
        sa.Column("next_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_token", sa.Uuid(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(enabled AND next_due_at IS NOT NULL AND archived_at IS NULL) OR (NOT enabled AND next_due_at IS NULL)",
            name="ck_endpoints_schedule",
        ),
        sa.CheckConstraint(
            "(lease_token IS NULL) = (lease_expires_at IS NULL)",
            name="ck_endpoints_lease",
        ),
        sa.CheckConstraint(
            "expected_status BETWEEN 200 AND 599", name="ck_endpoints_status"
        ),
        sa.CheckConstraint(
            "expected_status NOT IN (204, 205, 304) OR body_contract IS NULL",
            name="ck_endpoints_body_contract",
        ),
        sa.CheckConstraint(
            "interval_seconds BETWEEN 60 AND 86400", name="ck_endpoints_interval"
        ),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_endpoints_name"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_endpoints_due",
        "monitored_endpoints",
        ["next_due_at", "id"],
        unique=False,
        postgresql_where=sa.text("enabled AND archived_at IS NULL"),
        sqlite_where=sa.text("enabled = 1 AND archived_at IS NULL"),
    )
    op.create_index(
        "ix_endpoints_owner_history",
        "monitored_endpoints",
        ["user_id", sa.literal_column("created_at DESC"), sa.literal_column("id DESC")],
        unique=False,
    )
    op.create_table(
        "check_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("endpoint_id", sa.Uuid(), nullable=False),
        sa.Column("trigger", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("expected_status", sa.SmallInteger(), nullable=False),
        sa.Column("observed_status", sa.SmallInteger(), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column(
            "differences",
            sa.JSON(none_as_null=True).with_variant(
                postgresql.JSONB(none_as_null=True), "postgresql"
            ),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "diff_truncated",
            sa.Boolean(),
            server_default=sa.text("(false)"),
            nullable=False,
        ),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "(outcome = 'probe_error') = (error_code IS NOT NULL)",
            name="ck_check_runs_error",
        ),
        sa.CheckConstraint(
            "outcome IN ('passed', 'contract_failed', 'probe_error')",
            name="ck_check_runs_outcome",
        ),
        sa.CheckConstraint(
            "\"trigger\" IN ('manual', 'scheduled')", name="ck_check_runs_trigger"
        ),
        sa.CheckConstraint(
            "expected_status BETWEEN 200 AND 599", name="ck_check_runs_expected_status"
        ),
        sa.CheckConstraint(
            "finished_at >= started_at AND duration_ms >= 0",
            name="ck_check_runs_timing",
        ),
        sa.CheckConstraint(
            "observed_status BETWEEN 200 AND 599", name="ck_check_runs_observed_status"
        ),
        sa.ForeignKeyConstraint(
            ["endpoint_id"], ["monitored_endpoints.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("endpoint_id", "id", name="uq_check_runs_endpoint_id"),
    )
    op.create_index(
        "ix_check_runs_history",
        "check_runs",
        [
            "endpoint_id",
            sa.literal_column("finished_at DESC"),
            sa.literal_column("id DESC"),
        ],
        unique=False,
    )
    op.create_table(
        "incidents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("endpoint_id", sa.Uuid(), nullable=False),
        sa.Column("opened_by_check_run_id", sa.Uuid(), nullable=False),
        sa.Column("last_failed_check_run_id", sa.Uuid(), nullable=False),
        sa.Column("resolved_by_check_run_id", sa.Uuid(), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "(COALESCE(resolution_reason, '') = 'recovered') = (resolved_by_check_run_id IS NOT NULL)",
            name="ck_incidents_resolving_run",
        ),
        sa.CheckConstraint(
            "resolution_reason IN ('recovered', 'endpoint_archived', 'manual')",
            name="ck_incidents_resolution_reason",
        ),
        sa.CheckConstraint(
            "(resolved_at IS NULL) = (resolution_reason IS NULL)",
            name="ck_incidents_resolution",
        ),
        sa.CheckConstraint("resolved_at >= opened_at", name="ck_incidents_timing"),
        sa.ForeignKeyConstraint(
            ["endpoint_id", "last_failed_check_run_id"],
            ["check_runs.endpoint_id", "check_runs.id"],
            name="fk_incidents_last_failed_run",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["endpoint_id", "opened_by_check_run_id"],
            ["check_runs.endpoint_id", "check_runs.id"],
            name="fk_incidents_opened_by_run",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["endpoint_id", "resolved_by_check_run_id"],
            ["check_runs.endpoint_id", "check_runs.id"],
            name="fk_incidents_resolved_by_run",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["endpoint_id"], ["monitored_endpoints.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_incidents_history",
        "incidents",
        [
            "endpoint_id",
            sa.literal_column("opened_at DESC"),
            sa.literal_column("id DESC"),
        ],
        unique=False,
    )
    op.create_index(
        "uq_incidents_open_endpoint",
        "incidents",
        ["endpoint_id"],
        unique=True,
        postgresql_where=sa.text("resolved_at IS NULL"),
        sqlite_where=sa.text("resolved_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_incidents_open_endpoint",
        table_name="incidents",
        postgresql_where=sa.text("resolved_at IS NULL"),
        sqlite_where=sa.text("resolved_at IS NULL"),
    )
    op.drop_index("ix_incidents_history", table_name="incidents")
    op.drop_table("incidents")
    op.drop_index("ix_check_runs_history", table_name="check_runs")
    op.drop_table("check_runs")
    op.drop_index("ix_endpoints_owner_history", table_name="monitored_endpoints")
    op.drop_index(
        "ix_endpoints_due",
        table_name="monitored_endpoints",
        postgresql_where=sa.text("enabled AND archived_at IS NULL"),
        sqlite_where=sa.text("enabled = 1 AND archived_at IS NULL"),
    )
    op.drop_table("monitored_endpoints")
    op.drop_table("users")
