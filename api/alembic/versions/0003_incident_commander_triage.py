"""Store Incident Commander diagnoses and reproduction instructions."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

_columns = (
    "severity",
    "ai_summary",
    "client_impact",
    "repro_curl",
    "repro_pytest",
    "codex_repair_prompt",
    "triage_provider",
)


def upgrade() -> None:
    with op.batch_alter_table("incidents") as batch:
        for name in _columns:
            batch.add_column(sa.Column(name, sa.Text(), nullable=True))
        batch.create_check_constraint(
            "ck_incidents_severity", "severity IN ('P1', 'P2', 'P3')"
        )
        batch.create_check_constraint(
            "ck_incidents_triage_provider",
            "triage_provider IN ('gemini', 'groq', 'deterministic')",
        )


def downgrade() -> None:
    with op.batch_alter_table("incidents") as batch:
        batch.drop_constraint("ck_incidents_triage_provider", type_="check")
        batch.drop_constraint("ck_incidents_severity", type_="check")
        for name in reversed(_columns):
            batch.drop_column(name)
