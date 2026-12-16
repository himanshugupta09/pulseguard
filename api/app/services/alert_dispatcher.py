import asyncio
import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from time import perf_counter_ns
from typing import Literal
from uuid import UUID, uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncEngine

from ..core.database import alert_channels, alert_deliveries
from .url_guard import (
    ProbeTargetError,
    open_guarded_response,
    read_bounded_body,
)

type ChannelType = Literal["discord", "slack", "telegram", "expo_push", "webhook"]
type AlertEvent = Literal["incident_opened", "incident_resolved", "test"]
DeliveryErrorCode = Literal[
    "blocked_destination",
    "dns_failed",
    "invalid_expo_token",
    "invalid_telegram_token",
    "http_error",
    "provider_rejected",
    "timeout",
    "network_error",
    "invalid_provider_response",
    "delivery_error",
]

_TITLES = {
    "incident_opened": "PulseGuard incident opened",
    "incident_resolved": "PulseGuard incident resolved",
    "test": "PulseGuard test alert",
}
_COLORS = {"incident_opened": 0xD93848, "incident_resolved": 0x228864, "test": 0x4768D0}
_LOG = logging.getLogger(__name__)


def channel_url(channel_type: ChannelType, target: str) -> str:
    if channel_type == "expo_push":
        if not re.fullmatch(r"(?:Expo|Exponent)PushToken\[[A-Za-z0-9_-]+\]", target):
            raise ProbeTargetError("invalid_expo_token")
        return "https://exp.host/--/api/v2/push/send"
    if channel_type == "telegram":
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", target):
            raise ProbeTargetError("invalid_telegram_token")
        return f"https://api.telegram.org/bot{target}/sendMessage"

    if channel_type in {"discord", "slack"}:
        try:
            url = httpx.URL(target)
        except httpx.InvalidURL as exc:
            raise ProbeTargetError("blocked_destination") from exc
        host, path = (
            ("discord.com", r"/api/(?:v\d+/)?webhooks/[^/]+/[^/]+")
            if channel_type == "discord"
            else ("hooks.slack.com", r"/services/[^/]+/[^/]+/[^/]+")
        )
        if (
            url.host != host
            or url.port not in {None, 443}
            or not re.fullmatch(path, url.path)
        ):
            raise ProbeTargetError("blocked_destination")
    return target


@dataclass(frozen=True)
class Alert:
    event_type: AlertEvent
    name: str
    timestamp: datetime
    incident_id: UUID | None = None
    endpoint_id: UUID | None = None
    observed_status: int | None = None

    def payload(self, channel: RowMapping) -> dict:
        title = _TITLES[self.event_type]
        timestamp = self.timestamp.isoformat()
        data = {
            "event_type": self.event_type,
            "incident_id": str(self.incident_id) if self.incident_id else None,
            "endpoint_id": str(self.endpoint_id) if self.endpoint_id else None,
            "observed_status": self.observed_status,
            "timestamp": timestamp,
        }
        description = self.name
        if self.observed_status is not None:
            description += f" · HTTP {self.observed_status}"
        match channel.channel_type:
            case "discord":
                return {
                    "embeds": [
                        {
                            "title": title,
                            "description": description,
                            "color": _COLORS[self.event_type],
                            "timestamp": timestamp,
                        }
                    ],
                    "allowed_mentions": {"parse": []},
                }
            case "slack":
                return {
                    "text": title,
                    "blocks": [
                        {
                            "type": "header",
                            "text": {"type": "plain_text", "text": title},
                        },
                        {
                            "type": "section",
                            "text": {"type": "plain_text", "text": description},
                        },
                    ],
                }
            case "telegram":
                return {
                    "chat_id": channel.telegram_chat_id,
                    "text": f"{title}\n{description}",
                }
            case "expo_push":
                return {
                    "to": channel.target_url_or_token,
                    "title": title,
                    "body": description,
                    "sound": "default",
                    "data": data,
                }
            case _:
                return {**data, "name": self.name}


def _provider_accepted(channel_type: ChannelType, body: bytearray) -> bool:
    document = json.loads(body)
    if not isinstance(document, dict):
        return False
    if channel_type == "telegram":
        return document.get("ok") is True
    ticket = document.get("data")
    if isinstance(ticket, list):
        ticket = ticket[0] if len(ticket) == 1 else None
    return (
        not document.get("errors")
        and isinstance(ticket, dict)
        and ticket.get("status") == "ok"
    )


class AlertDispatcher:
    def __init__(
        self,
        database: AsyncEngine,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 3.0,
    ):
        self._database = database
        self._transport = transport
        self._timeout = timeout

    async def dispatch(self, user_id: UUID, alert: Alert) -> None:
        try:
            async with self._database.connect() as connection:
                channels = (
                    (
                        await connection.execute(
                            select(alert_channels).where(
                                alert_channels.c.user_id == user_id,
                                alert_channels.c.is_active,
                            )
                        )
                    )
                    .mappings()
                    .all()
                )
            for offset in range(0, len(channels), 5):
                batch = channels[offset : offset + 5]
                attempts = await asyncio.gather(
                    *(self._attempt(channel, alert) for channel in batch)
                )
                for attempt in attempts:
                    try:
                        await self._record(attempt)
                    except Exception:  # noqa: BLE001 - Continue recording the rest of the batch.
                        _LOG.error(
                            "Unable to record delivery for channel %s",
                            attempt["channel_id"],
                        )
        except Exception:  # noqa: BLE001 - Keep later cron background jobs running.
            _LOG.error("Unable to dispatch alerts for incident %s", alert.incident_id)

    async def deliver(self, channel: RowMapping, alert: Alert) -> RowMapping:
        return await self._record(await self._attempt(channel, alert))

    async def _attempt(self, channel: RowMapping, alert: Alert) -> dict:
        started = perf_counter_ns()
        http_status = error = None
        try:
            async with asyncio.timeout(self._timeout):
                kind = channel.channel_type
                url = channel_url(kind, channel.target_url_or_token)
                async with open_guarded_response(
                    "POST",
                    url,
                    timeout=self._timeout,
                    transport=self._transport,
                    json=alert.payload(channel),
                    https_only=True,
                ) as response:
                    http_status = response.status_code
                    if not response.is_success:
                        error = "http_error"
                    elif kind in {"expo_push", "telegram"}:
                        body = await read_bounded_body(response, 64 * 1024)
                        if not _provider_accepted(kind, body):
                            error = "provider_rejected"
        except ProbeTargetError as exc:
            error = exc.code
        except (TimeoutError, httpx.TimeoutException):
            error = "timeout"
        except httpx.RequestError:
            error = "network_error"
        except (ValueError, RecursionError):
            error = "invalid_provider_response"
        except Exception:  # noqa: BLE001 - Unexpected provider failures must be recorded too.
            # Exception strings can contain the destination, including credentials.
            error = "delivery_error"

        return {
            "id": uuid4(),
            "channel_id": channel.id,
            "incident_id": alert.incident_id,
            "event_type": alert.event_type,
            "status": "sent" if error is None else "failed",
            "http_status": http_status,
            "latency_ms": (perf_counter_ns() - started) // 1_000_000,
            "error_message": error,
            "created_at": datetime.now(UTC),
        }

    async def _record(self, attempt: dict) -> RowMapping:
        async with self._database.begin() as connection:
            result = await connection.execute(
                alert_deliveries.insert().values(**attempt).returning(alert_deliveries)
            )
            return result.mappings().one()
