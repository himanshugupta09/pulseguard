from datetime import UTC, datetime

from fastapi import HTTPException, Request
from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    SmallInteger,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    and_,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncEngine

metadata = MetaData()
_timestamp = DateTime(timezone=True)
_document = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")

users = Table(
    "users",
    metadata,
    Column("id", Uuid(), primary_key=True),
    Column("email", Text, nullable=False),
    Column("password_hash", Text, nullable=False),
    Column("public_slug", String(128)),
    Column("is_status_public", Boolean, server_default=text("false"), nullable=False),
    Column(
        "created_at",
        _timestamp,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    ),
    UniqueConstraint("email", name="uq_users_email"),
)
Index("uq_users_public_slug", users.c.public_slug, unique=True)

endpoints = Table(
    "monitored_endpoints",
    metadata,
    Column("id", Uuid(), primary_key=True),
    Column(
        "user_id", Uuid(), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    ),
    Column("name", Text, nullable=False),
    Column("url", Text, nullable=False),
    Column("expected_status", SmallInteger, nullable=False),
    Column("body_contract", _document),
    Column("strict_mode", Boolean, server_default=text("false"), nullable=False),
    Column("interval_seconds", Integer, server_default=text("300"), nullable=False),
    Column("enabled", Boolean, server_default=text("true"), nullable=False),
    Column("next_due_at", _timestamp),
    Column("lease_token", Uuid()),
    Column("lease_expires_at", _timestamp),
    Column("archived_at", _timestamp),
    Column(
        "created_at",
        _timestamp,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    ),
    Column(
        "updated_at",
        _timestamp,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    ),
    CheckConstraint("length(trim(name)) > 0", name="ck_endpoints_name"),
    CheckConstraint("expected_status BETWEEN 200 AND 599", name="ck_endpoints_status"),
    CheckConstraint(
        "interval_seconds BETWEEN 60 AND 86400", name="ck_endpoints_interval"
    ),
    CheckConstraint(
        "(lease_token IS NULL) = (lease_expires_at IS NULL)", name="ck_endpoints_lease"
    ),
    CheckConstraint(
        "(enabled AND next_due_at IS NOT NULL AND archived_at IS NULL) "
        "OR (NOT enabled AND next_due_at IS NULL)",
        name="ck_endpoints_schedule",
    ),
    CheckConstraint(
        "expected_status NOT IN (204, 205, 304) OR body_contract IS NULL",
        name="ck_endpoints_body_contract",
    ),
)
Index(
    "ix_endpoints_owner_history",
    endpoints.c.user_id,
    endpoints.c.created_at.desc(),
    endpoints.c.id.desc(),
)
_active = and_(endpoints.c.enabled, endpoints.c.archived_at.is_(None))
Index(
    "ix_endpoints_due",
    endpoints.c.next_due_at,
    endpoints.c.id,
    postgresql_where=_active,
    sqlite_where=_active,
)

check_runs = Table(
    "check_runs",
    metadata,
    Column("id", Uuid(), primary_key=True),
    Column(
        "endpoint_id",
        Uuid(),
        ForeignKey("monitored_endpoints.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("trigger", Text, nullable=False),
    Column("started_at", _timestamp, nullable=False),
    Column("finished_at", _timestamp, nullable=False),
    Column("duration_ms", Integer, nullable=False),
    Column("expected_status", SmallInteger, nullable=False),
    Column("observed_status", SmallInteger),
    Column("outcome", Text, nullable=False),
    Column("differences", _document, nullable=False, server_default=text("'[]'")),
    Column("diff_truncated", Boolean, nullable=False, server_default=text("false")),
    Column("error_code", Text),
    UniqueConstraint("endpoint_id", "id", name="uq_check_runs_endpoint_id"),
    CheckConstraint(
        "\"trigger\" IN ('manual', 'scheduled')", name="ck_check_runs_trigger"
    ),
    CheckConstraint(
        "finished_at >= started_at AND duration_ms >= 0", name="ck_check_runs_timing"
    ),
    CheckConstraint(
        "expected_status BETWEEN 200 AND 599", name="ck_check_runs_expected_status"
    ),
    CheckConstraint(
        "observed_status BETWEEN 200 AND 599", name="ck_check_runs_observed_status"
    ),
    CheckConstraint(
        "outcome IN ('passed', 'contract_failed', 'probe_error')",
        name="ck_check_runs_outcome",
    ),
    CheckConstraint(
        "(outcome = 'probe_error') = (error_code IS NOT NULL)",
        name="ck_check_runs_error",
    ),
)
Index(
    "ix_check_runs_history",
    check_runs.c.endpoint_id,
    check_runs.c.finished_at.desc(),
    check_runs.c.id.desc(),
)

incidents = Table(
    "incidents",
    metadata,
    Column("id", Uuid(), primary_key=True),
    Column(
        "endpoint_id",
        Uuid(),
        ForeignKey("monitored_endpoints.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("opened_by_check_run_id", Uuid(), nullable=False),
    Column("last_failed_check_run_id", Uuid(), nullable=False),
    Column("resolved_by_check_run_id", Uuid()),
    Column("opened_at", _timestamp, nullable=False),
    Column("resolved_at", _timestamp),
    Column("resolution_reason", Text),
    Column("severity", Text),
    Column("ai_summary", Text),
    Column("client_impact", Text),
    Column("repro_curl", Text),
    Column("repro_pytest", Text),
    Column("codex_repair_prompt", Text),
    Column("triage_provider", Text),
    CheckConstraint("severity IN ('P1', 'P2', 'P3')", name="ck_incidents_severity"),
    CheckConstraint(
        "triage_provider IN ('gemini', 'groq', 'deterministic')",
        name="ck_incidents_triage_provider",
    ),
    *(
        ForeignKeyConstraint(
            ["endpoint_id", f"{role}_check_run_id"],
            ["check_runs.endpoint_id", "check_runs.id"],
            name=f"fk_incidents_{role}_run",
            ondelete="RESTRICT",
        )
        for role in ("opened_by", "last_failed", "resolved_by")
    ),
    CheckConstraint(
        "(resolved_at IS NULL) = (resolution_reason IS NULL)",
        name="ck_incidents_resolution",
    ),
    CheckConstraint(
        "resolution_reason IN ('recovered', 'endpoint_archived', 'manual')",
        name="ck_incidents_resolution_reason",
    ),
    CheckConstraint(
        "(COALESCE(resolution_reason, '') = 'recovered') = (resolved_by_check_run_id IS NOT NULL)",
        name="ck_incidents_resolving_run",
    ),
    CheckConstraint("resolved_at >= opened_at", name="ck_incidents_timing"),
)
_open = incidents.c.resolved_at.is_(None)
Index(
    "uq_incidents_open_endpoint",
    incidents.c.endpoint_id,
    unique=True,
    postgresql_where=_open,
    sqlite_where=_open,
)
Index(
    "ix_incidents_history",
    incidents.c.endpoint_id,
    incidents.c.opened_at.desc(),
    incidents.c.id.desc(),
)


alert_channels = Table(
    "alert_channels",
    metadata,
    Column("id", Uuid(), primary_key=True),
    Column(
        "user_id", Uuid(), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    ),
    Column("channel_type", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("target_url_or_token", Text, nullable=False),
    Column("telegram_chat_id", Text),
    Column("is_active", Boolean, server_default=text("true"), nullable=False),
    Column(
        "created_at",
        _timestamp,
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    ),
    CheckConstraint(
        "channel_type IN ('discord', 'slack', 'telegram', 'expo_push', 'webhook')",
        name="ck_alert_channels_type",
    ),
    CheckConstraint(
        "(channel_type = 'telegram') = (telegram_chat_id IS NOT NULL)",
        name="ck_alert_channels_telegram_chat",
    ),
)
Index("ix_alert_channels_owner", alert_channels.c.user_id, alert_channels.c.is_active)

alert_deliveries = Table(
    "alert_deliveries",
    metadata,
    Column("id", Uuid(), primary_key=True),
    Column("incident_id", Uuid(), ForeignKey("incidents.id", ondelete="RESTRICT")),
    Column(
        "channel_id",
        Uuid(),
        ForeignKey("alert_channels.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("event_type", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("http_status", SmallInteger),
    Column("latency_ms", Integer, nullable=False),
    Column("error_message", Text),
    Column(
        "created_at",
        _timestamp,
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    ),
    CheckConstraint(
        "event_type IN ('incident_opened', 'incident_resolved', 'test')",
        name="ck_alert_deliveries_event",
    ),
    CheckConstraint(
        "(event_type = 'test') = (incident_id IS NULL)",
        name="ck_alert_deliveries_incident",
    ),
    CheckConstraint("status IN ('sent', 'failed')", name="ck_alert_deliveries_status"),
    CheckConstraint(
        "http_status BETWEEN 200 AND 599", name="ck_alert_deliveries_http_status"
    ),
    CheckConstraint("latency_ms >= 0", name="ck_alert_deliveries_latency"),
)
Index(
    "ix_alert_deliveries_history",
    alert_deliveries.c.incident_id,
    alert_deliveries.c.created_at.desc(),
    alert_deliveries.c.id.desc(),
)


def async_database_url(value: str) -> URL:
    url = make_url(value)
    if url.drivername in {"postgres", "postgresql"}:
        return url.set(drivername="postgresql+asyncpg")
    return url


def utc_timestamp(value: datetime) -> datetime:
    # The in-memory SQLite test database returns timestamps without a timezone.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


async def get_database(request: Request) -> AsyncEngine:
    if request.app.state.database is None:
        raise HTTPException(503, "Database is unavailable")
    return request.app.state.database
