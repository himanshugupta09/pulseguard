import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import select

from ..core.database import alert_channels
from ..core.pagination import PageCursor, PageLimit, load_page
from ..core.security import CurrentUser, Database
from ..schemas import (
    AlertChannelCreate,
    AlertChannelResponse,
    AlertDeliveryResponse,
    Page,
)
from ..services.alert_dispatcher import Alert, channel_url
from ..services.url_guard import ProbeTargetError, validate_probe_url

router = APIRouter(prefix="/alerts/channels", tags=["alerts"])


@router.get("", response_model=Page[AlertChannelResponse])
async def list_channels(
    user: CurrentUser,
    database: Database,
    limit: PageLimit = 25,
    cursor: PageCursor = None,
):
    query = select(
        alert_channels.c.id,
        alert_channels.c.channel_type,
        alert_channels.c.name,
        alert_channels.c.is_active,
        alert_channels.c.created_at,
    ).where(alert_channels.c.user_id == user.id)
    return await load_page(
        database, query, alert_channels.c.created_at, alert_channels.c.id, limit, cursor
    )


@router.post("", status_code=201, response_model=AlertChannelResponse)
async def create_channel(
    payload: AlertChannelCreate, user: CurrentUser, database: Database
):
    try:
        url = channel_url(payload.channel_type, payload.target_url_or_token)
        async with asyncio.timeout(3):
            await validate_probe_url(url, https_only=True)
    except (ProbeTargetError, TimeoutError) as exc:
        raise HTTPException(422, "Invalid channel target or destination") from exc

    async with database.begin() as connection:
        result = await connection.execute(
            alert_channels.insert()
            .values(
                **payload.model_dump(),
                id=uuid4(),
                user_id=user.id,
                created_at=datetime.now(UTC),
            )
            .returning(alert_channels)
        )
        return result.mappings().one()


@router.delete("/{channel_id}", status_code=204)
@router.delete("", status_code=204)
async def delete_channel(channel_id: UUID, user: CurrentUser, database: Database):
    async with database.begin() as connection:
        result = await connection.execute(
            alert_channels.update()
            .where(
                alert_channels.c.id == channel_id, alert_channels.c.user_id == user.id
            )
            .values(is_active=False)
            .returning(alert_channels.c.id)
        )
        if result.scalar_one_or_none() is None:
            raise HTTPException(404, "Alert channel not found")
    return Response(status_code=204)


@router.post("/{channel_id}/test", response_model=AlertDeliveryResponse)
async def test_channel(
    channel_id: UUID, user: CurrentUser, database: Database, request: Request
):
    async with database.connect() as connection:
        result = await connection.execute(
            select(alert_channels).where(
                alert_channels.c.id == channel_id,
                alert_channels.c.user_id == user.id,
                alert_channels.c.is_active,
            )
        )
        channel = result.mappings().one_or_none()
    if channel is None:
        raise HTTPException(404, "Alert channel not found")
    return await request.app.state.alert_dispatcher.deliver(
        channel, Alert("test", channel.name, datetime.now(UTC))
    )
