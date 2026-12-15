import base64
import secrets
import socket
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import httpx
import jwt
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.database import endpoints, users
from app.main import create_app
from app.routers import auth, cron

pytestmark = pytest.mark.asyncio

_ROOT = Path(__file__).resolve().parents[1]
_PREFIX = "/api/v1"
_PASSWORD = "test-only passphrase"
_ENDPOINT = {
    "name": "Sample health check",
    "url": "https://probe.example/health",
    "expected_status": 200,
    "body_contract": {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}},
        "required": ["ok"],
    },
}


@pytest_asyncio.fixture
async def database():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.close()

    def migrate(connection):
        config = Config(str(_ROOT / "alembic.ini"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    try:
        async with engine.begin() as connection:
            await connection.run_sync(migrate)
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def replies(monkeypatch):
    def getaddrinfo(host, port, *_args):
        hostnames = {"probe.example": "93.184.215.14", "private.example": "10.0.0.1"}
        if host not in hostnames:
            raise socket.gaierror(socket.EAI_NONAME, "Unknown mock hostname")
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                (hostnames[host], port),
            )
        ]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return deque()


@pytest.fixture
def application(database, replies):
    def handle(request):
        assert request.method == "GET"
        assert request.url.host == "93.184.215.14"
        if not replies:
            pytest.fail(f"Unexpected outbound probe: {request.url}")
        return replies.popleft()

    return create_app(
        database=database,
        jwt_secret=secrets.token_hex(32),
        cron_secret=secrets.token_hex(32),
        probe_transport=httpx.MockTransport(handle),
    )


@pytest_asyncio.fixture
async def client(application):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application),
        base_url=f"http://pulseguard.test{_PREFIX}",
    ) as session:
        yield session


async def _account(client, email):
    user = await client.post(
        "auth/register", json={"email": email, "password": _PASSWORD}
    )
    assert user.status_code == 201, user.text
    login = await client.post(
        "auth/login", json={"email": email, "password": _PASSWORD}
    )
    assert login.status_code == 200, login.text
    return user.json(), _bearer(login)


def _bearer(response):
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _endpoint(client, headers, **overrides):
    response = await client.post(
        "endpoints", headers=headers, json={**_ENDPOINT, **overrides}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_registration_login_and_me(client, database):
    user, headers = await _account(client, "  Owner@Example.COM  ")
    assert user["email"] == "owner@example.com"
    assert set(user) == {"id", "email", "created_at"}
    assert (await client.get("auth/me", headers=headers)).json() == user
    assert (await client.get("auth/me")).status_code == 401

    wrong = await client.post(
        "auth/login", json={"email": user["email"], "password": "wrong"}
    )
    unknown = await client.post(
        "auth/login", json={"email": "missing@example.com", "password": "wrong"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert wrong.headers["www-authenticate"] == "Bearer"
    duplicate = await client.post(
        "auth/register", json={"email": user["email"], "password": _PASSWORD}
    )
    assert duplicate.status_code == 409

    async with database.connect() as connection:
        encoded = (await connection.execute(select(users.c.password_hash))).scalar_one()
    assert encoded.startswith("$argon2id$") and _PASSWORD not in encoded


@pytest.mark.parametrize("case", ["expired", "wrong_algorithm", "tampered"])
async def test_invalid_bearer_tokens(client, application, case):
    user, headers = await _account(client, "owner@example.com")
    now = datetime.now(UTC)
    if case == "tampered":
        token = headers["Authorization"].split()[1]
        payload, signature = token.rsplit(".", 1)
        token = f"{payload}.{'A' if signature[0] != 'A' else 'B'}{signature[1:]}"
    else:
        token = jwt.encode(
            {
                "sub": user["id"],
                "aud": "pulseguard-api",
                "iss": "pulseguard",
                "iat": now - timedelta(seconds=60),
                "exp": now + timedelta(seconds=-1 if case == "expired" else 60),
            },
            application.state.jwt_secret,
            algorithm="HS384" if case == "wrong_algorithm" else "HS256",
        )
    assert (
        await client.get("auth/me", headers={"Authorization": f"Bearer {token}"})
    ).status_code == 401


async def test_auth_demo_isolates_accounts_and_reuses_valid_demo_session(
    client, application
):
    first = await client.post("auth/demo")
    second = await client.post("auth/demo")
    assert first.status_code == second.status_code == 200
    assert first.headers["cache-control"] == "no-store"
    first_headers, second_headers = _bearer(first), _bearer(second)
    first_items = (await client.get("endpoints", headers=first_headers)).json()["items"]
    second_items = (await client.get("endpoints", headers=second_headers)).json()[
        "items"
    ]
    assert len(first_items) == len(second_items) == 2
    assert {item["id"] for item in first_items}.isdisjoint(
        item["id"] for item in second_items
    )

    resume = await client.post("auth/demo", headers=first_headers)
    assert resume.status_code == 200
    assert (await client.get("endpoints", headers=_bearer(resume))).json()[
        "items"
    ] == first_items
    assert (
        await client.get(f"endpoints/{first_items[0]['id']}", headers=second_headers)
    ).status_code == 404
    batch = await client.post(
        "cron/run-due", headers={"X-Cron-Secret": application.state.cron_secret}
    )
    assert batch.status_code == 200
    assert batch.json()["checked"] == 0


async def test_owner_scoped_crud_pagination_and_check_history(client, replies):
    owner, owner_headers = await _account(client, "owner@example.com")
    _, other_headers = await _account(client, "other@example.com")
    endpoint = await _endpoint(client, owner_headers)
    second = await _endpoint(client, owner_headers, name="Other target")
    path = f"endpoints/{endpoint['id']}"
    assert endpoint["user_id"] == owner["id"]
    assert "lease_token" not in endpoint
    listing = await client.get("endpoints", headers=owner_headers, params={"limit": 1})
    assert [item["id"] for item in listing.json()["items"]] == [second["id"]]
    next_page = await client.get(
        "endpoints",
        headers=owner_headers,
        params={"limit": 1, "cursor": listing.json()["next_cursor"]},
    )
    assert [item["id"] for item in next_page.json()["items"]] == [endpoint["id"]]
    assert next_page.json()["next_cursor"] is None
    assert (await client.get("endpoints", headers=other_headers)).json()["items"] == []

    for method, suffix in [
        ("GET", ""),
        ("DELETE", ""),
        ("GET", "/checks"),
        ("POST", "/check"),
    ]:
        assert (
            await client.request(method, f"{path}{suffix}", headers=other_headers)
        ).status_code == 404
    assert (
        await client.patch(path, headers=other_headers, json={"name": "stolen"})
    ).status_code == 404
    assert (
        await client.post(
            "checks/run", headers=other_headers, json={"endpoint_id": endpoint["id"]}
        )
    ).status_code == 404
    assert (
        await client.get(
            "checks", headers=other_headers, params={"endpoint_id": endpoint["id"]}
        )
    ).status_code == 404
    assert (
        await client.get(
            "incidents", headers=other_headers, params={"endpoint_id": endpoint["id"]}
        )
    ).status_code == 404

    patched = await client.patch(
        path, headers=owner_headers, json={"name": "Renamed", "enabled": False}
    )
    assert patched.status_code == 200
    assert patched.json()["next_due_at"] is None
    assert (
        await client.post(f"{path}/check", headers=owner_headers)
    ).status_code == 409
    patched = await client.patch(path, headers=owner_headers, json={"enabled": True})
    assert patched.json()["next_due_at"] is not None

    replies.append(httpx.Response(200, json={"ok": True}))
    check = await client.post(
        "checks/run", headers=owner_headers, json={"endpoint_id": endpoint["id"]}
    )
    assert check.status_code == 201
    assert check.json()["outcome"] == "passed"
    assert check.json()["trigger"] == "manual"
    assert check.json()["duration_ms"] >= 0
    assert (
        await client.get(f"checks/{check.json()['id']}", headers=other_headers)
    ).status_code == 404
    assert (
        await client.get(f"checks/{check.json()['id']}", headers=owner_headers)
    ).json() == check.json()
    assert (
        await client.get(
            "checks", headers=owner_headers, params={"endpoint_id": endpoint["id"]}
        )
    ).json()["items"] == [check.json()]

    assert (await client.delete(path, headers=owner_headers)).status_code == 204
    assert (await client.delete(path, headers=owner_headers)).status_code == 204
    assert (await client.get(path, headers=owner_headers)).status_code == 404
    assert (
        await client.post(f"{path}/check", headers=owner_headers)
    ).status_code == 404
    assert (await client.get(f"{path}/checks", headers=owner_headers)).json()[
        "items"
    ] == [check.json()]


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1", "https://private.example", "ftp://probe.example"]
)
async def test_blocks_ssrf_on_create_and_update(client, url):
    _, headers = await _account(client, "owner@example.com")
    rejected = await client.post(
        "endpoints", headers=headers, json={**_ENDPOINT, "url": url}
    )
    assert rejected.status_code == 422
    assert (await client.get("endpoints", headers=headers)).json()["items"] == []
    endpoint = await _endpoint(client, headers)
    rejected = await client.patch(
        f"endpoints/{endpoint['id']}", headers=headers, json={"url": url}
    )
    assert rejected.status_code == 422
    saved = await client.get(f"endpoints/{endpoint['id']}", headers=headers)
    assert saved.json()["url"] == _ENDPOINT["url"]


async def test_strict_request_schema_and_body_contract_patch(client):
    invalid = await client.post(
        "auth/register", json={"email": "owner@example.com", "password": "short"}
    )
    assert invalid.status_code == 422
    assert '"short"' not in invalid.text
    _, headers = await _account(client, "owner@example.com")
    for changes in (
        {"expected_status": "200"},
        {"strict_mode": 1},
        {"user_id": "foreign"},
        {
            "body_contract": {
                "type": "object",
                "properties": {},
                "required": ["missing"],
            }
        },
    ):
        assert (
            await client.post(
                "endpoints", headers=headers, json={**_ENDPOINT, **changes}
            )
        ).status_code == 422

    endpoint = await _endpoint(client, headers)
    path = f"endpoints/{endpoint['id']}"
    assert (
        await client.patch(path, headers=headers, json={"url": None})
    ).status_code == 422
    assert (
        await client.patch(path, headers=headers, json={"expected_status": 204})
    ).status_code == 422
    updated = await client.patch(
        path, headers=headers, json={"expected_status": 204, "body_contract": None}
    )
    assert updated.status_code == 200 and updated.json()["body_contract"] is None
    assert (
        await client.get("endpoints", headers=headers, params={"cursor": "invalid!"})
    ).status_code == 422


async def test_manual_check_and_incident_filters_resolution_and_archive(
    client, replies
):
    _, owner = await _account(client, "owner@example.com")
    _, other = await _account(client, "other@example.com")
    endpoint = await _endpoint(client, owner)
    path = f"endpoints/{endpoint['id']}"
    replies.append(httpx.Response(502, json={"ok": True}))
    failed = await client.post(f"{path}/check", headers=owner)
    assert failed.status_code == 201 and failed.json()["outcome"] == "contract_failed"
    assert failed.json()["differences"][0]["code"] == "status_mismatch"

    (incident,) = (
        await client.get("incidents", headers=owner, params={"status": "open"})
    ).json()["items"]
    assert incident["opened_by_check_run_id"] == failed.json()["id"]
    incident_path = f"incidents/{incident['id']}"
    assert (await client.get(incident_path, headers=other)).status_code == 404
    assert (
        await client.post(f"{incident_path}/resolve", headers=other)
    ).status_code == 404
    assert (await client.get("incidents", headers=other)).json()["items"] == []

    resolved = await client.post(f"{incident_path}/resolve", headers=owner)
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolution_reason"] == "manual"
    assert resolved.json()["resolved_by_check_run_id"] is None
    assert (
        await client.post(f"{incident_path}/resolve", headers=owner)
    ).json() == resolved.json()
    assert (
        await client.get("incidents", headers=owner, params={"status": "open"})
    ).json()["items"] == []

    replies.append(httpx.Response(502, json={"ok": True}))
    assert (await client.post(f"{path}/check", headers=owner)).status_code == 201
    assert (await client.delete(path, headers=owner)).status_code == 204
    archived = await client.get(
        "incidents",
        headers=owner,
        params={"endpoint_id": endpoint["id"], "status": "resolved"},
    )
    assert {item["resolution_reason"] for item in archived.json()["items"]} == {
        "manual",
        "endpoint_archived",
    }


async def test_cron_requires_secret_and_reports_batch_transitions(
    client, application, database, replies, monkeypatch
):
    monkeypatch.setattr(cron, "_PAGE_SIZE", 1)
    assert (await client.post("cron/run-due")).status_code == 401
    assert (
        await client.post("cron/run-due", headers={"X-Cron-Secret": "incorrect"})
    ).status_code == 401
    headers = {"X-Cron-Secret": application.state.cron_secret}
    _, owner = await _account(client, "owner@example.com")
    down = await _endpoint(client, owner)
    await _endpoint(client, owner, name="Healthy")
    await _endpoint(client, owner, name="Paused", enabled=False)
    future = await _endpoint(client, owner, name="Future")
    async with database.begin() as connection:
        await connection.execute(
            endpoints.update()
            .where(endpoints.c.id == UUID(future["id"]))
            .values(next_due_at=datetime.now(UTC) + timedelta(hours=1))
        )
    replies.extend(
        [httpx.Response(502, json={"ok": True}), httpx.Response(200, json={"ok": True})]
    )
    batch = await client.post("cron/run-due", headers=headers)
    assert batch.status_code == 200
    assert batch.json() == {
        "checked": 2,
        "passed": 1,
        "failed": 1,
        "incidents_opened": 1,
        "incidents_resolved": 0,
        "completed_count": 2,
    }

    async with database.begin() as connection:
        await connection.execute(
            endpoints.update()
            .where(endpoints.c.id == UUID(down["id"]))
            .values(next_due_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    replies.append(httpx.Response(200, json={"ok": True}))
    recovery = await client.post("cron/run-due", headers=headers)
    assert recovery.json() == {
        "checked": 1,
        "passed": 1,
        "failed": 0,
        "incidents_opened": 0,
        "incidents_resolved": 1,
        "completed_count": 1,
    }
    assert (await client.post("cron/run-due", headers=headers)).json()["checked"] == 0


async def test_cron_fails_closed_without_distinct_configured_secret(
    client, application
):
    for secret in (None, application.state.jwt_secret):
        application.state.cron_secret = secret
        assert (
            await client.post("cron/run-due", headers={"X-Cron-Secret": "irrelevant"})
        ).status_code == 503


async def test_short_cron_secret_is_rejected(client, application):
    application.state.cron_secret = "short"
    response = await client.post("cron/run-due", headers={"X-Cron-Secret": "short"})
    assert response.status_code == 503


async def test_blank_jwt_key_disables_token_issuance(client, application):
    application.state.jwt_secret = " " * 32
    assert (await client.post("auth/demo")).status_code == 503


async def test_new_accounts_require_a_longer_password_without_mfa(client):
    response = await client.post(
        "auth/register", json={"email": "owner@example.com", "password": "shorttest"}
    )
    assert response.status_code == 422


async def test_private_api_responses_are_not_cacheable(client):
    _, headers = await _account(client, "owner@example.com")
    response = await client.get("endpoints", headers=headers)
    assert response.headers["cache-control"] == "no-store"


async def test_login_throttles_a_source_before_more_password_work(client, monkeypatch):
    checked = []

    def reject_password(password, encoded):
        checked.append(password)
        return False

    monkeypatch.setattr(auth, "verify_password", reject_password)
    credentials = {"email": "owner@example.com", "password": _PASSWORD}
    for _ in range(10):
        assert (await client.post("auth/login", json=credentials)).status_code == 401
    rejected = await client.post("auth/login", json=credentials)
    assert rejected.status_code == 429
    assert int(rejected.headers["retry-after"]) > 0
    assert len(checked) == 10


async def test_demo_account_creation_has_a_source_limit(client):
    for _ in range(5):
        assert (await client.post("auth/demo")).status_code == 200
    assert (await client.post("auth/demo")).status_code == 429


async def test_demo_cannot_add_or_change_to_other_probe_targets(client):
    headers = _bearer(await client.post("auth/demo"))
    rejected = await client.post("endpoints", headers=headers, json=_ENDPOINT)
    assert rejected.status_code == 403
    demo_endpoints = (await client.get("endpoints", headers=headers)).json()["items"]
    patched = await client.patch(
        f"endpoints/{demo_endpoints[0]['id']}",
        headers=headers,
        json={"url": _ENDPOINT["url"]},
    )
    assert patched.status_code == 403


async def test_existing_demo_targets_are_checked_before_manual_probes(
    client, database, replies
):
    headers = _bearer(await client.post("auth/demo"))
    monitor = (await client.get("endpoints", headers=headers)).json()["items"][0]
    async with database.begin() as connection:
        await connection.execute(
            endpoints.update()
            .where(endpoints.c.id == UUID(monitor["id"]))
            .values(url=_ENDPOINT["url"])
        )
    replies.append(httpx.Response(200, json={"ok": True}))
    rejected = await client.post(f"endpoints/{monitor['id']}/check", headers=headers)
    assert rejected.status_code == 403
    assert len(replies) == 1


async def test_cron_defers_backlog_beyond_the_invocation_limit(
    client, application, monkeypatch, replies
):
    monkeypatch.setattr(cron, "_MAX_PER_INVOCATION", 1, raising=False)
    _, owner = await _account(client, "owner@example.com")
    await _endpoint(client, owner)
    await _endpoint(client, owner, name="Deferred target")
    replies.extend(
        [httpx.Response(200, json={"ok": True}), httpx.Response(200, json={"ok": True})]
    )
    headers = {"X-Cron-Secret": application.state.cron_secret}
    assert (await client.post("cron/run-due", headers=headers)).json()["checked"] == 1
    assert (await client.post("cron/run-due", headers=headers)).json()["checked"] == 1


@pytest.mark.parametrize("streamed", [False, True])
async def test_large_api_request_is_rejected_before_parsing(client, streamed):
    data = (
        b'{"email":"owner@example.com","password":"test-only passphrase","extra":"'
        + b"a" * 1_048_576
        + b'"}'
    )

    async def chunks():
        for index in range(0, len(data), 65536):
            yield data[index : index + 65536]

    response = await client.post(
        "auth/register",
        headers={"Content-Type": "application/json"},
        content=chunks() if streamed else data,
    )
    assert response.status_code == 413


async def test_api_limits_apply_when_the_service_has_a_proxy_prefix(application):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application, root_path="/proxy"),
        base_url="https://api.example",
    ) as proxy:
        response = await proxy.post(
            "/proxy/api/v1/auth/register", content=b" " * 1_048_577
        )
    assert response.status_code == 413
    assert response.headers["cache-control"] == "no-store"


async def test_validation_error_handles_invalid_unicode_in_field_names(client):
    response = await client.post(
        "auth/register",
        headers={"Content-Type": "application/json"},
        content=rb'{"email":"owner@example.com","password":"test-only passphrase","\ud800":true}',
    )
    assert response.status_code == 422
    assert _PASSWORD not in response.text


async def test_cursor_timestamp_must_be_representable_in_utc(client):
    _, owner = await _account(client, "owner@example.com")
    cursor = base64.urlsafe_b64encode(
        b"0001-01-01T00:00:00+01:00|00000000-0000-0000-0000-000000000000"
    ).decode()
    response = await client.get("endpoints", headers=owner, params={"cursor": cursor})
    assert response.status_code == 422


async def test_cors_normalizes_configured_origin_and_covers_server_errors(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "https://web.example/ , https://plain.example")
    app = create_app()

    @app.get("/api/v1/test-error")
    async def error():
        raise RuntimeError("test failure")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="https://api.example",
    ) as browser:
        preflight = await browser.options(
            "/api/v1/endpoints",
            headers={
                "Origin": "https://web.example",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == "https://web.example"
        failed = await browser.get(
            "/api/v1/test-error", headers={"Origin": "https://plain.example"}
        )
        assert failed.status_code == 500
        assert failed.headers["access-control-allow-origin"] == "https://plain.example"
        unknown = await browser.get(
            "/api/v1/test-error", headers={"Origin": "https://other.example"}
        )
        assert "access-control-allow-origin" not in unknown.headers
