"""Add alert channels, delivery history, and public status settings."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("public_slug", sa.String(128)))
    op.add_column(
        "users",
        sa.Column(
            "is_status_public",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.create_index("uq_users_public_slug", "users", ["public_slug"], unique=True)

    op.create_table(
        "alert_channels",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("channel_type", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("target_url_or_token", sa.Text(), nullable=False),
        sa.Column("telegram_chat_id", sa.Text()),
        sa.Column(
            "is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "channel_type IN ('discord', 'slack', 'telegram', 'expo_push', 'webhook')",
            name="ck_alert_channels_type",
        ),
        sa.CheckConstraint(
            "(channel_type = 'telegram') = (telegram_chat_id IS NOT NULL)",
            name="ck_alert_channels_telegram_chat",
        ),
    )
    op.create_index(
        "ix_alert_channels_owner", "alert_channels", ["user_id", "is_active"]
    )
    op.create_table(
        "alert_deliveries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "incident_id", sa.Uuid(), sa.ForeignKey("incidents.id", ondelete="RESTRICT")
        ),
        sa.Column(
            "channel_id",
            sa.Uuid(),
            sa.ForeignKey("alert_channels.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("http_status", sa.SmallInteger()),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "event_type IN ('incident_opened', 'incident_resolved', 'test')",
            name="ck_alert_deliveries_event",
        ),
        sa.CheckConstraint(
            "(event_type = 'test') = (incident_id IS NULL)",
            name="ck_alert_deliveries_incident",
        ),
        sa.CheckConstraint(
            "status IN ('sent', 'failed')", name="ck_alert_deliveries_status"
        ),
        sa.CheckConstraint(
            "http_status BETWEEN 200 AND 599", name="ck_alert_deliveries_http_status"
        ),
        sa.CheckConstraint("latency_ms >= 0", name="ck_alert_deliveries_latency"),
    )
    op.create_index(
        "ix_alert_deliveries_history",
        "alert_deliveries",
        ["incident_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )


def downgrade() -> None:
    op.drop_table("alert_deliveries")
    op.drop_table("alert_channels")
    op.drop_index("uq_users_public_slug", table_name="users")
    op.drop_column("users", "is_status_public")
    op.drop_column("users", "public_slug")
