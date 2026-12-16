from collections import defaultdict

from fastapi import APIRouter, HTTPException
from sqlalchemy import func, select

from ..core.database import check_runs, endpoints, users
from ..core.security import Database
from ..schemas import (
    PublicEndpointStatus,
    PublicHealth,
    PublicLatencyBar,
    PublicStatusResponse,
)

router = APIRouter(prefix="/public/status", tags=["public status"])
_WINDOW = 24


def _uptime(bars: list[PublicLatencyBar]) -> float | None:
    return round(100 * sum(bar.passed for bar in bars) / len(bars), 2) if bars else None


@router.get("/{slug}", response_model=PublicStatusResponse)
async def public_status(slug: str, database: Database) -> PublicStatusResponse:
    owner = (
        select(users.c.id)
        .where(users.c.public_slug == slug, users.c.is_status_public)
        .cte()
    )
    active = (
        select(endpoints.c.id, endpoints.c.name, endpoints.c.user_id)
        .join(owner, owner.c.id == endpoints.c.user_id)
        .where(endpoints.c.enabled, endpoints.c.archived_at.is_(None))
        .cte()
    )
    recent = (
        select(
            check_runs.c.endpoint_id,
            check_runs.c.finished_at,
            check_runs.c.id,
            check_runs.c.duration_ms,
            check_runs.c.outcome,
            func.row_number()
            .over(
                partition_by=check_runs.c.endpoint_id,
                order_by=(check_runs.c.finished_at.desc(), check_runs.c.id.desc()),
            )
            .label("rank"),
        )
        .join(active, active.c.id == check_runs.c.endpoint_id)
        .subquery()
    )
    query = (
        select(
            active.c.id.label("endpoint_id"),
            active.c.name,
            recent.c.id,
            recent.c.finished_at,
            recent.c.duration_ms,
            recent.c.outcome,
            recent.c.rank,
        )
        .select_from(owner)
        .outerjoin(active, active.c.user_id == owner.c.id)
        .outerjoin(
            recent, (recent.c.endpoint_id == active.c.id) & (recent.c.rank <= _WINDOW)
        )
        .order_by(active.c.name, active.c.id, recent.c.rank)
    )
    async with database.connect() as connection:
        rows = (await connection.execute(query)).mappings().all()
    if not rows:
        raise HTTPException(404, "Status page not found")

    names = {}
    by_endpoint = defaultdict(list)
    all_bars = []
    for row in rows:
        endpoint_id = row.endpoint_id
        if endpoint_id is None:
            continue
        names[endpoint_id] = row.name
        if row.rank is not None:
            bar = PublicLatencyBar(
                checked_at=row.finished_at,
                latency_ms=row.duration_ms,
                passed=row.outcome == "passed",
            )
            by_endpoint[endpoint_id].append(bar)
            all_bars.append((bar.checked_at, row.id, bar))

    summary = []
    for endpoint_id, name in names.items():
        bars = by_endpoint[endpoint_id]
        status: PublicHealth = "unknown"
        if bars:
            status = "operational" if bars[0].passed else "degraded"
        summary.append(
            PublicEndpointStatus(
                name=name,
                status=status,
                uptime_percentage=_uptime(bars),
                latency_bars=list(reversed(bars)),
            )
        )

    overall: PublicHealth = "unknown"
    if any(endpoint.status == "degraded" for endpoint in summary):
        overall = "degraded"
    elif any(endpoint.status == "operational" for endpoint in summary):
        overall = "operational"
    latest = [bar for _, _, bar in sorted(all_bars, reverse=True)[:_WINDOW]]
    return PublicStatusResponse(
        slug=slug,
        overall_status=overall,
        uptime_percentage=_uptime(latest),
        endpoints=summary,
    )
