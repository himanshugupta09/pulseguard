from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select

from ..core.database import alert_deliveries, endpoints, incidents, utc_timestamp
from ..core.pagination import PageCursor, PageLimit, load_page
from ..core.security import CurrentUser, Database
from ..schemas import AlertDeliveryResponse, IncidentResponse, IncidentStatus, Page
from .endpoints import _owned_endpoint

router = APIRouter(prefix="/incidents", tags=["incidents"])


def _owned_incidents(user_id: UUID):
    return (
        select(incidents)
        .join(endpoints, endpoints.c.id == incidents.c.endpoint_id)
        .where(endpoints.c.user_id == user_id)
    )


@router.get("", response_model=Page[IncidentResponse])
async def list_incidents(
    user: CurrentUser,
    database: Database,
    status: Annotated[IncidentStatus | None, Query()] = None,
    endpoint_id: UUID | None = None,
    limit: PageLimit = 25,
    cursor: PageCursor = None,
):
    query = _owned_incidents(user.id)
    if endpoint_id is not None:
        async with database.connect() as connection:
            await _owned_endpoint(connection, endpoint_id, user.id, archived=True)
        query = query.where(incidents.c.endpoint_id == endpoint_id)
    if status is not None:
        query = query.where(
            incidents.c.resolved_at.is_(None)
            if status == "open"
            else incidents.c.resolved_at.is_not(None)
        )
    return await load_page(
        database, query, incidents.c.opened_at, incidents.c.id, limit, cursor
    )


@router.get("/{incident_id}", response_model=IncidentResponse)
async def get_incident(incident_id: UUID, user: CurrentUser, database: Database):
    async with database.connect() as connection:
        row = (
            (
                await connection.execute(
                    _owned_incidents(user.id).where(incidents.c.id == incident_id)
                )
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        raise HTTPException(404, "Incident not found")
    return row


@router.get("/{incident_id}/deliveries", response_model=Page[AlertDeliveryResponse])
async def list_deliveries(
    incident_id: UUID,
    user: CurrentUser,
    database: Database,
    limit: PageLimit = 25,
    cursor: PageCursor = None,
):
    await get_incident(incident_id, user, database)
    query = select(alert_deliveries).where(
        alert_deliveries.c.incident_id == incident_id
    )
    return await load_page(
        database,
        query,
        alert_deliveries.c.created_at,
        alert_deliveries.c.id,
        limit,
        cursor,
    )


@router.post("/{incident_id}/resolve", response_model=IncidentResponse)
async def resolve_incident(incident_id: UUID, user: CurrentUser, database: Database):
    query = _owned_incidents(user.id).where(incidents.c.id == incident_id)
    async with database.begin() as connection:
        target = (await connection.execute(query)).mappings().one_or_none()
        if target is None:
            raise HTTPException(404, "Incident not found")
        # Match the probe runner's lock order before reading incident state again.
        await _owned_endpoint(
            connection, target.endpoint_id, user.id, archived=True, lock=True
        )
        incident = (await connection.execute(query)).mappings().one()
        if incident.resolved_at is not None:
            return incident
        result = await connection.execute(
            incidents.update()
            .where(incidents.c.id == incident_id)
            .values(
                resolved_at=max(datetime.now(UTC), utc_timestamp(incident.opened_at)),
                resolution_reason="manual",
            )
            .returning(incidents)
        )
        return result.mappings().one()
