import json
import sys
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from jsonschema import validate
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import server

pytestmark = pytest.mark.asyncio
_ID = str(UUID(int=1))
_ENDPOINT = str(UUID(int=2))
_RUN = str(UUID(int=3))
_OPEN = {
    "id": _ID,
    "endpoint_id": _ENDPOINT,
    "endpoint_url": "https://shop.example/checkout",
    "severity": "P2",
    "ai_summary": "Checkout changed the amount type.",
}
_INCIDENT = {
    **_OPEN,
    "client_impact": "Numeric decoders may fail.",
    "triage_provider": "deterministic",
    "codex_repair_prompt": "Repair the amount field.",
    "repro_pytest": "def test_checkout(): pass",
    "repro_curl": "curl https://shop.example/checkout",
    "last_failed_check_run_id": _RUN,
}
_CHECK = {
    "id": _RUN,
    "endpoint_id": _ENDPOINT,
    "expected_status": 200,
    "observed_status": 200,
    "outcome": "contract_failed",
    "error_code": None,
    "diff_truncated": False,
    "differences": [
        {
            "path": "/items/0/amount",
            "code": "type_mismatch",
            "expected": "number",
            "actual": "string",
        },
        {"path": "/a~1b", "code": "missing_required", "expected": None, "actual": None},
    ],
}


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("PULSEGUARD_API_URL", "https://pulseguard.example/api/v1/")
    monkeypatch.setenv("PULSEGUARD_API_TOKEN", "test-credential")
    expected = []
    original_client = httpx.AsyncClient

    def handle(request):
        assert request.headers["authorization"] == "Bearer test-credential"
        method, path, payload, response = expected.pop(0)
        assert request.method == method
        assert str(request.url) == "https://pulseguard.example/api/v1/" + path
        assert (json.loads(request.content) if request.content else None) == payload
        return (
            response
            if isinstance(response, httpx.Response)
            else httpx.Response(200, json=response)
        )

    def mocked_client(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return original_client(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", mocked_client)
    yield expected
    assert not expected


async def _call(name, **arguments):
    tools = {tool.name: tool for tool in await server.mcp.list_tools()}
    validate(arguments, tools[name].input_schema)
    response = await server.mcp.call_tool(name, arguments)
    assert not response.is_error
    data = response.structured_content
    validate(data, tools[name].output_schema)
    assert "test-credential" not in json.dumps(data)
    return data


async def test_all_tool_schemas():
    tools = {tool.name: tool for tool in await server.mcp.list_tools()}
    expected = {
        "list_open_incidents": [],
        "get_incident_contract_diff": ["incident_id"],
        "generate_repro_test": ["incident_id"],
        "trigger_verification_probe": ["endpoint_id"],
        "set_chaos_mode": ["mode"],
    }
    assert tools.keys() == expected.keys()
    for name, arguments in expected.items():
        schema = tools[name].input_schema
        assert list(schema["properties"]) == schema.get("required", []) == arguments
        assert tools[name].output_schema["type"] == "object"
        if arguments and arguments[0].endswith("_id"):
            assert schema["properties"][arguments[0]]["format"] == "uuid"
    modes = tools["set_chaos_mode"].input_schema["$defs"]["Mode"]["enum"]
    assert modes == ["healthy", "schema_drift", "latency_spike", "outage_502"]


async def test_stdio_handshake_and_discovery():
    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", str(Path(server.__file__).resolve())],
    )
    async with (
        stdio_client(params) as (reader, writer),
        ClientSession(reader, writer) as session,
    ):
        await session.initialize()
        result = await session.list_tools()
        assert {item.name for item in result.tools} == {
            item.name for item in await server.mcp.list_tools()
        }


async def test_active_incidents_pagination(api):
    second = {**_OPEN, "id": str(UUID(int=4))}
    api.extend(
        [
            (
                "GET",
                "incidents?status=open&limit=100",
                None,
                {"items": [_INCIDENT], "next_cursor": "abc"},
            ),
            (
                "GET",
                "incidents?status=open&limit=100&cursor=abc",
                None,
                {"items": [second], "next_cursor": None},
            ),
        ]
    )
    assert await _call("list_open_incidents") == {"incidents": [_OPEN, second]}


async def test_latest_failing_check_and_diagnosis(api):
    api.extend(
        [
            ("GET", f"incidents/{_ID}", None, _INCIDENT),
            ("GET", f"checks/{_RUN}", None, _CHECK),
        ]
    )
    diagnosis = await _call("get_incident_contract_diff", incident_id=_ID)
    assert diagnosis["id"] == _ID
    assert diagnosis["differences"] == _CHECK["differences"]
    assert diagnosis["ai_summary"] == _OPEN["ai_summary"]
    assert diagnosis["client_impact"] == _INCIDENT["client_impact"]
    assert diagnosis["triage_provider"] == "deterministic"


@pytest.mark.parametrize("legacy", [False, True])
async def test_reproduction(api, legacy):
    api.append(("GET", f"incidents/{_ID}", None, {} if legacy else _INCIDENT))
    if legacy:
        api.append(("POST", f"incidents/{_ID}/diagnose", None, _INCIDENT))
    assert await _call("generate_repro_test", incident_id=_ID) == {
        name: _INCIDENT[name] for name in ("repro_pytest", "repro_curl")
    }


async def test_probe_returns_actual_resolution(api):
    result = {
        **_CHECK,
        "outcome": "passed",
        "differences": [],
        "incident_transition": "resolved",
    }
    api.append(("POST", f"endpoints/{_ENDPOINT}/check", None, result))
    probe = await _call("trigger_verification_probe", endpoint_id=_ENDPOINT)
    assert probe["outcome"] == "passed" and probe["incident_transition"] == "resolved"


@pytest.mark.parametrize(
    "mode", ["healthy", "schema_drift", "latency_spike", "outage_502"]
)
async def test_chaos_mode(api, mode):
    api.append(("POST", "chaos/mode", {"mode": mode}, {"mode": mode}))
    assert await _call("set_chaos_mode", mode=mode) == {"mode": mode}


async def test_api_failure_does_not_echo_response(api):
    api.append(
        ("GET", f"incidents/{_ID}", None, httpx.Response(401, text="private error"))
    )
    with pytest.raises(RuntimeError, match="^PulseGuard returned HTTP 401$"):
        await server.generate_repro_test(UUID(_ID))


@pytest.mark.parametrize("args", [[], ["--http"]])
async def test_entrypoints(monkeypatch, args, capsys):
    calls = []
    monkeypatch.setattr(sys, "argv", ["server.py", *args])
    monkeypatch.setattr(server.mcp, "run", lambda **options: calls.append(options))
    server.main()
    assert calls == ([{"transport": "streamable-http"}] if args else [{}])
    assert not capsys.readouterr().out
