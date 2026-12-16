import asyncio
import json
import socket

import httpx
import pytest
from sqlalchemy import select
from test_api_routes import _account, _endpoint

from app.core.database import alert_deliveries
from app.services.url_guard import CHAOS_CHECKOUT_URL

pytestmark = pytest.mark.asyncio

_WEBHOOK = "https://webhook.example/hook/private-webhook-key"


async def _channel(client, headers, kind="webhook", target=_WEBHOOK, **fields):
    return await client.post(
        "alerts/channels",
        headers=headers,
        json={
            "channel_type": kind,
            "name": "My alerts",
            "target_url_or_token": target,
            **fields,
        },
    )


@pytest.mark.parametrize(
    ("kind", "target", "host", "path", "payload_field", "reply"),
    [
        (
            "discord",
            "https://discord.com/api/webhooks/123/private-key",
            "discord.com",
            "/api/webhooks/123/private-key",
            "embeds",
            None,
        ),
        (
            "slack",
            "https://hooks.slack.com/services/T/B/private-key",
            "hooks.slack.com",
            "/services/T/B/private-key",
            "blocks",
            None,
        ),
        (
            "telegram",
            "123:private-key",
            "api.telegram.org",
            "/bot123:private-key/sendMessage",
            "chat_id",
            {"ok": True},
        ),
        (
            "expo_push",
            "ExponentPushToken[private-key]",
            "exp.host",
            "/--/api/v2/push/send",
            "to",
            {"data": {"status": "ok", "id": "ticket"}},
        ),
        (
            "webhook",
            _WEBHOOK,
            "webhook.example",
            "/hook/private-webhook-key",
            "event_type",
            None,
        ),
    ],
)
async def test_channel_formats_and_logs_live_test(
    milestone_client,
    upstream,
    kind,
    target,
    host,
    path,
    payload_field,
    reply,
):
    client = milestone_client
    _, headers = await _account(client, "owner@example.com")
    extras = {"telegram_chat_id": "-10023"} if kind == "telegram" else {}
    channel = await _channel(client, headers, kind, target, **extras)
    assert channel.status_code == 201, channel.text
    channel_id = channel.json()["id"]
    assert target not in channel.text

    async def inspect(request):
        assert request.method == "POST"
        assert request.url.path == path
        assert request.url.host != host
        assert request.headers["host"] == request.extensions["sni_hostname"] == host
        payload = json.loads(request.content)
        match kind:
            case "discord":
                assert payload[payload_field][0]["title"] == "PulseGuard test alert"
                assert payload["allowed_mentions"] == {"parse": []}
            case "slack":
                assert payload[payload_field][1]["text"]["text"] == "My alerts"
            case "telegram":
                assert payload[payload_field] == "-10023"
            case "expo_push":
                assert payload[payload_field] == target
                assert payload["data"]["event_type"] == "test"
            case "webhook":
                assert payload[payload_field] == "test"
        return httpx.Response(200, json=reply) if reply else httpx.Response(204)

    upstream.append(inspect)
    ping = await client.post(f"alerts/channels/{channel_id}/test", headers=headers)
    assert ping.status_code == 200, ping.text
    assert ping.json() == {
        **ping.json(),
        "status": "sent",
        "incident_id": None,
        "event_type": "test",
        "channel_id": channel_id,
        "http_status": 200 if reply else 204,
        "error_message": None,
    }
    assert ping.json()["latency_ms"] >= 0
    assert target not in ping.text
    channels = await client.get("alerts/channels", headers=headers)
    assert channels.json()["items"] == [channel.json()]


@pytest.mark.parametrize(
    "target",
    [
        "http://webhook.example/hook",
        CHAOS_CHECKOUT_URL,
        "https://localhost/hook",
        "https://127.0.0.1/hook",
        "https://[::ffff:10.0.0.1]/hook",
        "https://mixed.example/hook",
        "https://internal.example/hook",
        "https://169.254.169.254/hook",
        "https://webhook.example@127.0.0.1/hook",
        "https://webhook.example/hook#secret",
    ],
)
async def test_rejects_untrusted_webhook_destinations(milestone_client, target):
    _, headers = await _account(milestone_client, "owner@example.com")
    response = await _channel(milestone_client, headers, target=target)
    assert response.status_code == 422
    assert target not in response.text


async def test_send_time_dns_revalidation_ignores_redirects_and_redacts_errors(
    milestone_client,
    upstream,
    monkeypatch,
):
    client = milestone_client
    _, headers = await _account(client, "owner@example.com")
    channel = (await _channel(client, headers)).json()
    path = f"alerts/channels/{channel['id']}/test"

    async def redirect(request):
        return httpx.Response(307, headers={"location": "https://127.0.0.1/private"})

    async def error(request):
        raise httpx.ConnectError(f"Cannot connect to {_WEBHOOK}", request=request)

    upstream.extend([redirect, error])
    redirected = (await client.post(path, headers=headers)).json()
    assert (
        redirected["status"],
        redirected["http_status"],
        redirected["error_message"],
    ) == (
        "failed",
        307,
        "http_error",
    )
    failed = await client.post(path, headers=headers)
    assert failed.json()["error_message"] == "network_error"
    assert "private-webhook-key" not in failed.text

    def rebound(_host, port, *_args):
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("10.0.0.1", port),
            )
        ]

    monkeypatch.setattr(socket, "getaddrinfo", rebound)
    blocked = (await client.post(path, headers=headers)).json()
    assert (blocked["status"], blocked["http_status"], blocked["error_message"]) == (
        "failed",
        None,
        "blocked_destination",
    )


async def test_logs_only_incident_open_and_auto_recovery(milestone_client, upstream):
    client = milestone_client
    _, headers = await _account(client, "owner@example.com")
    _, stranger = await _account(client, "stranger@example.com")
    channel = (await _channel(client, headers)).json()
    endpoint = await _endpoint(client, headers)
    sent = []

    async def failed_probe(_request):
        return httpx.Response(502)

    async def healthy_probe(_request):
        return httpx.Response(200, json={"ok": True})

    async def record(request):
        sent.append(json.loads(request.content)["event_type"])
        return httpx.Response(204)

    upstream.extend(
        [failed_probe, record, failed_probe, healthy_probe, record, healthy_probe]
    )
    for outcome in ("contract_failed", "contract_failed", "passed", "passed"):
        check = await client.post(f"endpoints/{endpoint['id']}/check", headers=headers)
        assert check.status_code == 201
        assert check.json()["outcome"] == outcome
    (incident,) = (await client.get("incidents", headers=headers)).json()["items"]
    assert incident["resolution_reason"] == "recovered"
    assert sent == ["incident_opened", "incident_resolved"]
    deliveries_path = f"incidents/{incident['id']}/deliveries"
    channel_path = f"alerts/channels/{channel['id']}"
    assert (await client.get(deliveries_path, headers=stranger)).status_code == 404
    assert (await client.delete(channel_path, headers=stranger)).status_code == 404
    assert (await client.delete(channel_path, headers=headers)).status_code == 204
    assert (
        await client.post(f"{channel_path}/test", headers=headers)
    ).status_code == 404
    deliveries = await client.get(deliveries_path, headers=headers)
    assert {row["event_type"] for row in deliveries.json()["items"]} == set(sent)
    assert all(row["channel_id"] == channel["id"] for row in deliveries.json()["items"])
    assert "private-webhook-key" not in deliveries.text


async def test_cron_sends_summary_before_timed_out_alert(
    milestone_client,
    milestone_app,
    database,
    upstream,
):
    _, headers = await _account(milestone_client, "owner@example.com")
    assert (await _channel(milestone_client, headers)).status_code == 201
    await _endpoint(milestone_client, headers)
    milestone_app.state.alert_dispatcher._timeout = 0.2
    response_sent = asyncio.Event()
    alert_started = asyncio.Event()

    async def failed_probe(_request):
        return httpx.Response(502)

    async def slow_alert(_request):
        assert response_sent.is_set()
        alert_started.set()
        await asyncio.Event().wait()

    async def observe_response(scope, receive, send):
        async def observe(message):
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body"):
                response_sent.set()

        await milestone_app(scope, receive, observe)

    upstream.extend([failed_probe, slow_alert])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=observe_response),
        base_url="http://pulseguard.test",
    ) as client:
        result = await client.post(
            "/api/v1/cron/run-due",
            headers={"X-Cron-Secret": milestone_app.state.cron_secret},
        )
    assert result.status_code == 200
    assert result.json()["checked"] == result.json()["incidents_opened"] == 1
    assert alert_started.is_set()
    async with database.connect() as connection:
        row = (await connection.execute(select(alert_deliveries))).mappings().one()
    assert (row.status, row.error_message, row.event_type) == (
        "failed",
        "timeout",
        "incident_opened",
    )


async def test_failed_channel_keeps_probe_and_other_delivery_working(
    milestone_client,
    database,
    upstream,
):
    client = milestone_client
    _, headers = await _account(client, "owner@example.com")
    failed = (await _channel(client, headers)).json()
    sent = (
        await _channel(client, headers, target="https://webhook.example/healthy")
    ).json()
    endpoint = await _endpoint(client, headers)

    async def drift(_request):
        return httpx.Response(200, json={"ok": "wrong type"})

    async def alert(request):
        if request.url.path.endswith("private-webhook-key"):
            raise httpx.ConnectError(
                f"Could not connect to {request.url}", request=request
            )
        return httpx.Response(204)

    upstream.extend([drift, alert, alert])
    result = await client.post(f"endpoints/{endpoint['id']}/check", headers=headers)
    assert result.status_code == 201
    assert result.json()["outcome"] == "contract_failed"
    (incident,) = (await client.get("incidents", headers=headers)).json()["items"]
    deliveries = await client.get(
        f"incidents/{incident['id']}/deliveries", headers=headers
    )
    assert {
        row["channel_id"]: (row["status"], row["error_message"])
        for row in deliveries.json()["items"]
    } == {failed["id"]: ("failed", "network_error"), sent["id"]: ("sent", None)}
    assert "private-webhook-key" not in deliveries.text

    async with database.begin() as connection:
        await connection.execute(
            alert_deliveries.update()
            .where(alert_deliveries.c.status == "failed")
            .values(error_message=f"Delivery failed for {_WEBHOOK}")
        )
    deliveries = await client.get(
        f"incidents/{incident['id']}/deliveries", headers=headers
    )
    assert deliveries.status_code == 200
    assert "private-webhook-key" not in deliveries.text
    assert {
        row["error_message"]
        for row in deliveries.json()["items"]
        if row["status"] == "failed"
    } == {"delivery_error"}


async def test_cron_continues_other_alerts_after_a_recording_failure(
    milestone_client,
    milestone_app,
    database,
    upstream,
    monkeypatch,
):
    client = milestone_client
    _, headers = await _account(client, "owner@example.com")
    assert (await _channel(client, headers)).status_code == 201
    await _endpoint(client, headers, name="First")
    await _endpoint(client, headers, name="Second")
    dispatcher = milestone_app.state.alert_dispatcher
    original_record = dispatcher._record
    recorded_attempts = []

    async def record(attempt):
        recorded_attempts.append(attempt["incident_id"])
        if len(recorded_attempts) == 1:
            raise RuntimeError("Delivery storage unavailable")
        return await original_record(attempt)

    async def failed_probe(_request):
        return httpx.Response(502)

    async def delivered(_request):
        return httpx.Response(204)

    monkeypatch.setattr(dispatcher, "_record", record)
    upstream.extend([failed_probe, failed_probe, delivered, delivered])
    response = await client.post(
        "cron/run-due", headers={"X-Cron-Secret": milestone_app.state.cron_secret}
    )
    assert response.status_code == 200
    assert response.json()["checked"] == response.json()["incidents_opened"] == 2
    assert len(set(recorded_attempts)) == 2
    async with database.connect() as connection:
        row = (await connection.execute(select(alert_deliveries))).mappings().one()
    assert row.incident_id == recorded_attempts[1]
    assert row.status == "sent"


async def test_expo_rejected_ticket_does_not_expose_provider_error(
    milestone_client, upstream
):
    _, headers = await _account(milestone_client, "owner@example.com")
    target = "ExpoPushToken[private-key]"
    channel = (await _channel(milestone_client, headers, "expo_push", target)).json()

    async def rejected(_request):
        return httpx.Response(
            200, json={"data": {"status": "error", "message": target}}
        )

    upstream.append(rejected)
    response = await milestone_client.post(
        f"alerts/channels/{channel['id']}/test", headers=headers
    )
    assert response.json()["status"] == "failed"
    assert response.json()["error_message"] == "provider_rejected"
    assert target not in response.text
