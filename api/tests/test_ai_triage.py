import json
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select
from test_api_routes import _account, _endpoint

from app.core.database import incidents
from app.services.ai_triage import deterministic_triage

pytestmark = pytest.mark.asyncio
_ASSESSMENT = {
    "severity": "P2",
    "ai_summary": "The response contains a string where a boolean is required.",
    "client_impact": "Typed checkout clients can reject the response.",
}


async def _drift(_request):
    return httpx.Response(200, json={"ok": "secret-value"})


async def _open(client, upstream, *providers):
    _, headers = await _account(client, "owner@example.com")
    endpoint = await _endpoint(
        client, headers, url="https://probe.example/health?key=private-token"
    )
    upstream.extend([_drift, *providers])
    result = await client.post(f"endpoints/{endpoint['id']}/check", headers=headers)
    assert result.status_code == 201
    assert result.json()["incident_transition"] == "opened"
    (incident,) = (await client.get("incidents", headers=headers)).json()["items"]
    return headers, incident


def _assert_guarded(request, host):
    assert request.method == "POST"
    assert request.url.scheme == "https"
    assert request.url.host != host
    assert request.headers["host"] == request.extensions["sni_hostname"] == host
    assert not request.url.query
    for secret in (
        b"private-token",
        b"secret-value",
        b"probe.example",
        b"provider-key",
    ):
        assert secret not in request.content


async def _gemini(request):
    _assert_guarded(request, "generativelanguage.googleapis.com")
    assert request.headers["x-goog-api-key"] == "provider-key"
    assert request.url.path.endswith("/gemini-2.5-flash:generateContent")
    return httpx.Response(
        200,
        json={
            "candidates": [{"content": {"parts": [{"text": json.dumps(_ASSESSMENT)}]}}]
        },
    )


async def _groq(request):
    _assert_guarded(request, "api.groq.com")
    assert request.headers["authorization"] == "Bearer groq-key"
    assert request.url.path == "/openai/v1/chat/completions"
    return httpx.Response(
        200, json={"choices": [{"message": {"content": json.dumps(_ASSESSMENT)}}]}
    )


async def test_gemini_runs_once_on_open_and_persists(
    milestone_client,
    upstream,
    database,
    monkeypatch,
):
    monkeypatch.setenv("GEMINI_API_KEY", "provider-key")
    monkeypatch.setenv("GROQ_API_KEY", "groq-key")
    client = milestone_client
    headers, incident = await _open(client, upstream, _gemini)
    assert incident["triage_provider"] == "gemini"
    assert incident["endpoint_url"] == "https://probe.example/health"
    assert all(incident[key] == value for key, value in _ASSESSMENT.items())
    upstream.append(_drift)
    repeat = await client.post(
        f"endpoints/{incident['endpoint_id']}/check", headers=headers
    )
    assert repeat.json()["incident_transition"] is None
    async with database.connect() as connection:
        stored = (await connection.execute(select(incidents))).mappings().one()
    assert stored.ai_summary == _ASSESSMENT["ai_summary"]
    assert stored.triage_provider == "gemini"
    assert not upstream


async def test_gemini_503_falls_back_to_groq(milestone_client, upstream, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "provider-key")
    monkeypatch.setenv("GROQ_API_KEY", "groq-key")

    async def unavailable(_request):
        return httpx.Response(503)

    _, incident = await _open(milestone_client, upstream, unavailable, _groq)
    assert incident["triage_provider"] == "groq"
    assert incident["client_impact"] == _ASSESSMENT["client_impact"]
    assert not upstream


async def test_offline_triage_owner_export_and_repro(
    milestone_client,
    upstream,
    monkeypatch,
):
    client = milestone_client
    headers, incident = await _open(client, upstream)
    assert incident["severity"] == "P2"
    assert incident["triage_provider"] == "deterministic"
    assert "/ok" in incident["ai_summary"]
    assert "private-token" not in json.dumps(incident)
    path = f"incidents/{incident['id']}"
    _, other = await _account(client, "other@example.com")
    assert (await client.post(path + "/diagnose", headers=other)).status_code == 404
    assert (
        await client.get(path + "/export/github-issue", headers=other)
    ).status_code == 404
    export = await client.get(
        path + "/export/github-issue",
        headers=headers,
        params={"repository": "acme/checkout"},
    )
    assert export.status_code == 200, export.text
    issue = export.json()
    assert "P2" in issue["title"]
    assert all(
        term in issue["body"]
        for term in (
            "/ok",
            "type_mismatch",
            incident["client_impact"],
            incident["repro_pytest"],
        )
    )
    url = urlsplit(issue["url"])
    assert url.netloc == "github.com" and url.path == "/acme/checkout/issues/new"
    assert parse_qs(url.query) == {"title": [issue["title"]], "body": [issue["body"]]}
    assert "private-token" not in export.text
    assert incident["endpoint_id"] in incident["repro_curl"]
    monkeypatch.setenv("PULSEGUARD_API_URL", "https://pulseguard.test/api/v1")
    monkeypatch.setenv("PULSEGUARD_API_TOKEN", "fake")

    def mocked_probe(url, **kwargs):
        assert url.endswith(f"/endpoints/{incident['endpoint_id']}/check")
        assert kwargs["headers"]["Authorization"] == "Bearer fake"
        return httpx.Response(
            201, request=httpx.Request("POST", url), json={"outcome": "passed"}
        )

    monkeypatch.setattr(httpx, "post", mocked_probe)
    code = {}
    exec(incident["repro_pytest"], code)  # noqa: S102 - Local template, mocked HTTP and no provider.
    code["test_endpoint_contract"]()

    monkeypatch.setenv("GEMINI_API_KEY", "provider-key")
    upstream.append(_gemini)
    reply = await client.post(path + "/diagnose", headers=headers)
    assert reply.json()["triage_provider"] == "gemini"
    assert (await client.get(path, headers=headers)).json() == reply.json()


async def test_timeout_and_malformed_response_keep_deterministic_diagnosis(
    milestone_client,
    upstream,
    monkeypatch,
):
    monkeypatch.setenv("GEMINI_API_KEY", "provider-key")
    monkeypatch.setenv("GROQ_API_KEY", "groq-key")

    async def timeout(_request):
        raise httpx.ReadTimeout("secret timeout details")

    async def malformed(_request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    _, incident = await _open(milestone_client, upstream, timeout, malformed)
    assert incident["triage_provider"] == "deterministic"
    assert "secret" not in incident["ai_summary"]
    assert not upstream


async def test_cron_opening_uses_groq_when_only_groq_configured(
    milestone_client,
    milestone_app,
    upstream,
    monkeypatch,
):
    monkeypatch.setenv("GROQ_API_KEY", "groq-key")
    _, headers = await _account(milestone_client, "owner@example.com")
    await _endpoint(milestone_client, headers)
    upstream.extend([_drift, _groq])
    result = await milestone_client.post(
        "cron/run-due", headers={"X-Cron-Secret": milestone_app.state.cron_secret}
    )
    assert result.json()["incidents_opened"] == 1
    (incident,) = (await milestone_client.get("incidents", headers=headers)).json()[
        "items"
    ]
    assert incident["triage_provider"] == "groq"


async def test_rule_severity_for_outage_and_additive_drift():
    endpoint_id = UUID(int=1)
    outage = deterministic_triage(endpoint_id, 200, None, "timeout", [])
    assert outage["severity"] == "P1"
    extra = deterministic_triage(
        endpoint_id, 200, 200, None, [{"code": "unexpected_key", "path": "/added"}]
    )
    assert extra["severity"] == "P3"


async def test_pre_migration_incident_supports_offline_reads_and_export(
    milestone_client,
    upstream,
    database,
    monkeypatch,
):
    client = milestone_client
    headers, incident = await _open(client, upstream)
    async with database.begin() as connection:
        await connection.execute(
            incidents.update().values(
                severity=None,
                ai_summary=None,
                client_impact=None,
                repro_curl=None,
                repro_pytest=None,
                codex_repair_prompt=None,
                triage_provider=None,
            )
        )
    monkeypatch.setenv("GEMINI_API_KEY", "provider-key")
    path = f"incidents/{incident['id']}"
    (listed,) = (await client.get("incidents", headers=headers)).json()["items"]
    assert listed == incident
    assert (await client.get(path, headers=headers)).json() == incident
    export = await client.get(path + "/export/github-issue", headers=headers)
    assert incident["repro_pytest"] in export.json()["body"]
    async with database.connect() as connection:
        assert await connection.scalar(select(incidents.c.triage_provider)) is None
