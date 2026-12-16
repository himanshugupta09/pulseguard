from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from sqlalchemy import and_, or_, select

from ..core.database import endpoints, users, utc_timestamp
from ..core.security import DEMO_EMAIL_SUFFIX, Database, verify_cron_secret
from ..schemas import CronRunSummary
from ..services.probe_runner import ProbeUnavailable

router = APIRouter(
    prefix="/cron", tags=["cron"], dependencies=[Depends(verify_cron_secret)]
)
_PAGE_SIZE = 32
_MAX_PER_INVOCATION = 10


@router.post("/run-due")
async def run_due(
    database: Database, request: Request, background_tasks: BackgroundTasks
) -> CronRunSummary:
    cutoff = datetime.now(UTC)
    due_at = endpoints.c.next_due_at
    key = endpoints.c.id
    query = (
        select(key, due_at)
        .join(users, endpoints.c.user_id == users.c.id)
        .where(
            endpoints.c.enabled,
            endpoints.c.archived_at.is_(None),
            due_at <= cutoff,
            or_(
                endpoints.c.lease_expires_at.is_(None),
                endpoints.c.lease_expires_at <= cutoff,
            ),
            ~users.c.email.endswith(DEMO_EMAIL_SUFFIX),
        )
        .order_by(due_at, key)
    )

    checked = passed = opened = resolved = 0
    page_query = query
    remaining = _MAX_PER_INVOCATION
    while remaining:
        async with database.connect() as connection:
            candidates = (
                await connection.execute(page_query.limit(min(remaining, _PAGE_SIZE)))
            ).all()
        if not candidates:
            break
        remaining -= len(candidates)
        for endpoint_id, _ in candidates:
            try:
                run = await request.app.state.probe_runner.run(
                    endpoint_id, trigger="scheduled", background_tasks=background_tasks
                )
            except ProbeUnavailable:
                continue
            checked += 1
            passed += run.outcome == "passed"
            opened += run.incident_transition == "opened"
            resolved += run.incident_transition == "resolved"

        last_id, last_due = candidates[-1]
        anchor = utc_timestamp(last_due)
        page_query = query.where(
            or_(due_at > anchor, and_(due_at == anchor, key > last_id))
        )

    return CronRunSummary(
        checked=checked,
        passed=passed,
        failed=checked - passed,
        incidents_opened=opened,
        incidents_resolved=resolved,
    )
