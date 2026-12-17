from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select
from test_api_routes import _account, _bearer, _endpoint

from app.core.config import CHAOS_CHECKOUT_URL, LEGACY_CHAOS_CHECKOUT_URL
from app.core.database import check_runs, endpoints, users
from app.main import create_app
from app.routers import chaos

pytestmark = pytest.mark.asyncio


async def test_chaos_http_200_drift_opens_and_recovers_incident(milestone_client):
    client = milestone_client
    assert (
        await client.post("chaos/mode", json={"mode": "schema_drift"})
    ).status_code == 401
    headers = _bearer(await client.post("auth/demo"))
    monitors = (await client.get("endpoints", headers=headers)).json()["items"]
    (monitor,) = [item for item in monitors if item["url"] == CHAOS_CHECKOUT_URL]
    check_url = f"endpoints/{monitor['id']}/check"
    first = await client.post(check_url, headers=headers)
    assert first.json()["outcome"] == "passed"

    assert (
        await client.post("chaos/mode", headers=headers, json={"mode": "schema_drift"})
    ).status_code == 200
    checkout = await client.get("chaos/checkout")
    assert checkout.status_code == 200
    assert checkout.json()["total_amount"] == "499.00"
    assert "currency" not in checkout.json()
    assert checkout.json()["items"][0]["sku"] is None

    for _ in range(2):
        check = (await client.post(check_url, headers=headers)).json()
        assert (check["outcome"], check["observed_status"]) == ("contract_failed", 200)
        assert [(issue["code"], issue["path"]) for issue in check["differences"]] == [
            ("missing_required", "/currency"),
            ("nullability_violation", "/items/0/sku"),
            ("type_mismatch", "/total_amount"),
        ]
    (incident,) = (await client.get("incidents", headers=headers)).json()["items"]
    assert incident["status"] == "open"

    await client.post("chaos/mode", headers=headers, json={"mode": "healthy"})
    recovered = (await client.post(check_url, headers=headers)).json()
    assert recovered["outcome"] == "passed"
    assert recovered["incident_transition"] == "resolved"
    incident = await client.get(f"incidents/{incident['id']}", headers=headers)
    assert incident.json()["resolution_reason"] == "recovered"


async def test_status_settings(milestone_client):
    client = milestone_client
    _, headers = await _account(client, "publisher@example.com")
    settings = {"public_slug": "checkout", "is_status_public": True}
    assert (await client.patch("auth/me", json=settings)).status_code == 401
    assert (
        await client.patch("auth/me", headers=headers, json=settings)
    ).status_code == 200
    assert (await client.get("public/status/checkout")).status_code == 200
    settings["is_status_public"] = False
    assert (
        await client.patch("auth/me", headers=headers, json=settings)
    ).status_code == 200
    assert (await client.get("public/status/checkout")).status_code == 404


@pytest.mark.parametrize(
    ("base_url", "port"),
    [("https://pulseguard.example/", "8000"), ("https://pulseguard.hf.space", "7860")],
)
async def test_configured_chaos_checkout_runs_in_process(
    database, monkeypatch, base_url, port
):
    monkeypatch.setenv("PUBLIC_BASE_URL", base_url)
    monkeypatch.setenv("PORT", port)

    async def reject_network(*args, **kwargs):
        pytest.fail(
            "Chaos checkout must never resolve DNS or use an outbound transport"
        )

    def reject_dns(*args, **kwargs):
        pytest.fail("Chaos checkout must never resolve DNS")

    monkeypatch.setattr("socket.getaddrinfo", reject_dns)
    app = create_app(
        database=database,
        jwt_secret="j" * 32,
        probe_transport=httpx.MockTransport(reject_network),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=f"http://container.example:{port}/api/v1",
    ) as client:
        expected = base_url.rstrip("/") + "/api/v1/chaos/checkout"
        headers = _bearer(await client.post("auth/demo"))
        config = await client.get("chaos/config", headers=headers)
        assert config.json() == {"checkout_url": expected}
        items = (await client.get("endpoints", headers=headers)).json()["items"]
        (monitor,) = [item for item in items if item["url"] == expected]
        inference = await client.post(
            "endpoints/infer-contract", headers=headers, json={"url": expected}
        )
        assert inference.json()["expected_status"] == 200
        await client.post("chaos/mode", headers=headers, json={"mode": "outage_502"})
        run = await client.post(f"endpoints/{monitor['id']}/check", headers=headers)
        assert run.json()["observed_status"] == 502

        blocked = await client.post(
            "endpoints/infer-contract",
            headers=headers,
            json={"url": "http://127.0.0.1:7860/api/v1/chaos/checkout"},
        )
        assert blocked.status_code == 403


async def test_legacy_checkout_monitor_still_probes_in_process(milestone_client):
    client = milestone_client
    _, headers = await _account(client, "legacy@example.com")
    endpoint = await _endpoint(
        client, headers, url=LEGACY_CHAOS_CHECKOUT_URL, body_contract=chaos.CHECKOUT_CONTRACT
    )
    run = await client.post(f"endpoints/{endpoint['id']}/check", headers=headers)
    assert run.json()["outcome"] == "passed"


async def test_existing_demo_gets_chaos_monitor_once(milestone_client, database):
    client = milestone_client
    headers = _bearer(await client.post("auth/demo"))
    async with database.begin() as connection:
        await connection.execute(
            endpoints.delete().where(endpoints.c.url == CHAOS_CHECKOUT_URL)
        )

    for _ in range(2):
        resumed = await client.post("auth/demo", headers=headers)
        assert resumed.status_code == 200
    items = (await client.get("endpoints", headers=headers)).json()["items"]
    assert [item["url"] for item in items].count(CHAOS_CHECKOUT_URL) == 1


@pytest.mark.parametrize(
    "target",
    [
        "http://localhost/api/v1/chaos/checkout",
        "http://127.0.0.1/api/v1/chaos/checkout",
        "http://127.0.0.1:8000/api/v1/chaos/checkout?mode=schema_drift",
        "http://127.0.0.1:7860/api/v1/chaos/checkout",
        "http://pulseguard.localhost/api/v1/chaos/mode",
        "http://pulseguard.localhost/api/v1/chaos/checkout?mode=schema_drift",
        "http://pulseguard.localhost:80/api/v1/chaos/checkout",
        "http://internal.example/api/v1/chaos/checkout",
        "http://pulseguard.localhost/api/v1/chaos/%63heckout",
    ],
)
async def test_self_probe_exception_cannot_target_other_urls(
    milestone_client,
    database,
    target,
):
    client = milestone_client
    _, headers = await _account(client, "owner@example.com")
    endpoint = await _endpoint(client, headers, url=CHAOS_CHECKOUT_URL)
    async with database.begin() as connection:
        await connection.execute(
            endpoints.update()
            .where(endpoints.c.id == UUID(endpoint["id"]))
            .values(url=target)
        )

    result = await client.post(f"endpoints/{endpoint['id']}/check", headers=headers)
    assert result.status_code == 201
    assert result.json()["error_code"] == "blocked_destination"
    inferred = await client.post(
        "endpoints/infer-contract", headers=headers, json={"url": target}
    )
    assert inferred.status_code == 422


async def test_chaos_outage_latency_and_inference(milestone_client, monkeypatch):
    client = milestone_client
    headers = _bearer(await client.post("auth/demo"))
    slept = []

    async def delay(seconds):
        slept.append(seconds)

    monkeypatch.setattr(chaos, "_LATENCY_SECONDS", 0.2)
    monkeypatch.setattr(chaos, "sleep", delay)
    await client.post("chaos/mode", headers=headers, json={"mode": "latency_spike"})
    response = await client.post(
        "endpoints/infer-contract", headers=headers, json={"url": CHAOS_CHECKOUT_URL}
    )
    assert response.json()["expected_status"] == 200
    assert slept == [0.2]
    assert "currency" in response.json()["body_contract"]["required"]
    wrong_method = await client.post(
        "endpoints/infer-contract",
        headers=headers,
        json={"url": CHAOS_CHECKOUT_URL, "method": "POST"},
    )
    assert wrong_method.status_code == 422

    await client.post("chaos/mode", headers=headers, json={"mode": "outage_502"})
    assert (await client.get("chaos/checkout")).status_code == 502


async def test_public_status_opt_in_window_and_redaction(milestone_client, database):
    client = milestone_client
    owner, headers = await _account(client, "private-owner@example.com")
    _, other = await _account(client, "other@example.com")
    monitored = await _endpoint(
        client,
        headers,
        name="Checkout",
        url="https://probe.example/?token=private-probe",
    )
    await _endpoint(client, headers, name="New checkout")
    await _endpoint(client, headers, name="Paused", enabled=False)
    await _endpoint(client, other, name="Other account")
    archived = await _endpoint(client, headers, name="Archived")
    await client.delete(f"endpoints/{archived['id']}", headers=headers)
    channel = await client.post(
        "alerts/channels",
        headers=headers,
        json={
            "channel_type": "webhook",
            "name": "Private channel",
            "target_url_or_token": "https://webhook.example/private-alert",
        },
    )
    assert channel.status_code == 201
    owner_id, endpoint_id = UUID(owner["id"]), UUID(monitored["id"])
    async with database.begin() as connection:
        await connection.execute(
            users.update().where(users.c.id == owner_id).values(public_slug="checkout")
        )
        now = datetime.now(UTC)
        for index in range(25):
            checked_at = now + timedelta(seconds=index)
            await connection.execute(
                check_runs.insert().values(
                    id=uuid4(),
                    endpoint_id=endpoint_id,
                    trigger="manual",
                    started_at=checked_at,
                    finished_at=checked_at,
                    duration_ms=index,
                    expected_status=200,
                    observed_status=502 if index in {0, 24} else 200,
                    outcome="contract_failed" if index in {0, 24} else "passed",
                    differences=[{"code": "private-diagnostic"}],
                )
            )
    path = "public/status/checkout"
    assert (await client.get(path)).status_code == 404
    async with database.begin() as connection:
        assert (
            await connection.scalar(
                select(users.c.is_status_public).where(users.c.id == owner_id)
            )
            is False
        )
        await connection.execute(
            users.update().where(users.c.id == owner_id).values(is_status_public=True)
        )

    response = await client.get(path)
    assert response.status_code == 200, response.text
    page = response.json()
    assert set(page) == {"slug", "overall_status", "uptime_percentage", "endpoints"}
    assert page["overall_status"] == "degraded"
    assert page["uptime_percentage"] == 95.83
    checkout, new = page["endpoints"]
    assert checkout["name"] == "Checkout"
    assert set(checkout) == {"name", "status", "uptime_percentage", "latency_bars"}
    assert new == {
        "name": "New checkout",
        "status": "unknown",
        "uptime_percentage": None,
        "latency_bars": [],
    }
    assert [bar["latency_ms"] for bar in checkout["latency_bars"]] == list(range(1, 25))
    assert all(
        set(bar) == {"checked_at", "latency_ms", "passed"}
        for bar in checkout["latency_bars"]
    )
    assert "private-" not in response.text
    assert "Other account" not in response.text
