import asyncio
import socket
import ssl
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import anyio
import httpx
import pytest
import pytest_asyncio
from anyio.streams.tls import TLSStream
from sqlalchemy import Column, MetaData, Table, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.services import probe_runner
from app.services.contract_diff import DriftIssue
from app.services.probe_runner import (
    ProbeRunner,
    ProbeUnavailable,
    _endpoints,
    _incidents,
    _runs,
)
from app.services.url_guard import ProbeTargetError, validate_probe_url

_CONTRACT = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
}

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def dns(monkeypatch):
    answers = {"probe.example": ["93.184.215.14"]}

    def getaddrinfo(host, port, *_args):
        if host not in answers:
            raise socket.gaierror(socket.EAI_NONAME, "Unknown mock hostname")
        results = []
        for address in answers[host]:
            family = socket.AF_INET6 if ":" in address else socket.AF_INET
            sockaddr = (
                (address, port, 0, 0) if family == socket.AF_INET6 else (address, port)
            )
            results.append(
                (family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)
            )
        return results

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return answers


@pytest_asyncio.fixture
async def database():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    metadata = MetaData()
    for source in (_endpoints, _runs, _incidents):
        Table(
            source.name,
            metadata,
            *(
                Column(col.name, col.type, primary_key=col.name == "id")
                for col in source.c
            ),
        )
    try:
        async with engine.begin() as connection:
            await connection.run_sync(metadata.create_all)
            await connection.exec_driver_sql(
                "CREATE UNIQUE INDEX one_open_incident ON incidents (endpoint_id) "
                "WHERE resolved_at IS NULL"
            )
        yield engine
    finally:
        await engine.dispose()


async def _seed(database, **overrides):
    endpoint_id = uuid4()
    values = {
        "url": "https://probe.example:8443/health?json=1",
        "expected_status": 200,
        "body_contract": _CONTRACT,
        "strict_mode": False,
        "interval_seconds": 300,
        "enabled": True,
        "next_due_at": datetime.now(UTC) - timedelta(minutes=1),
    }
    values.update(overrides)
    async with database.begin() as connection:
        await connection.execute(_endpoints.insert().values(id=endpoint_id, **values))
    return endpoint_id


async def _rows(database, table):
    async with database.connect() as connection:
        return (await connection.execute(select(table))).mappings().all()


async def test_pins_public_address_and_records_passing_run(database, monkeypatch):
    endpoint_id = await _seed(database)
    ticks = iter([100_000_000, 125_000_000])
    monkeypatch.setattr(probe_runner, "perf_counter_ns", lambda: next(ticks))

    def handle(request):
        assert request.method == "GET"
        assert str(request.url) == "https://93.184.215.14:8443/health?json=1"
        assert request.headers["host"] == "probe.example:8443"
        assert request.extensions["sni_hostname"] == "probe.example"
        assert request.extensions["timeout"]["read"] == 2.5
        return httpx.Response(200, json={"ok": True, "additive": 1})

    run = await ProbeRunner(
        database, timeout=2.5, transport=httpx.MockTransport(handle)
    ).run(endpoint_id)

    assert (run.outcome, run.observed_status, run.duration_ms, run.differences) == (
        "passed",
        200,
        25,
        [],
    )
    (stored,) = await _rows(database, _runs)
    assert stored.id == run.id
    assert stored.duration_ms == 25
    assert await _rows(database, _incidents) == []


async def test_pins_public_ipv6_and_preserves_original_host(dns):
    dns["probe.example"] = ["2606:4700::1111"]
    target = await validate_probe_url("https://probe.example:8443/test")
    assert str(target.url) == "https://[2606:4700::1111]:8443/test"
    assert target.host_header == "probe.example:8443"


@pytest.mark.parametrize("address", ["192.0.0.9", "192.0.0.10"])
async def test_allows_globally_reachable_protocol_anycast(address):
    target = await validate_probe_url(f"https://{address}")
    assert target.url.host == address


async def test_default_transport_uses_pinned_tcp_address_and_verifies_tls_hostname(
    database, monkeypatch
):
    endpoint_id = await _seed(database)
    tcp_calls = []
    tls_calls = []

    class FakeStream:
        async def aclose(self):
            pass

    async def connect_tcp(*, remote_host, remote_port, **_kwargs):
        tcp_calls.append((remote_host, remote_port))
        return FakeStream()

    async def wrap(_stream, *, hostname, ssl_context, **_kwargs):
        tls_calls.append(
            (hostname, ssl_context.check_hostname, ssl_context.verify_mode)
        )
        raise ssl.SSLCertVerificationError("mock certificate failure")

    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9999")
    monkeypatch.setattr(anyio, "connect_tcp", connect_tcp)
    monkeypatch.setattr(TLSStream, "wrap", wrap)

    run = await ProbeRunner(database).run(endpoint_id)

    assert tcp_calls == [("93.184.215.14", 8443)]
    assert tls_calls == [("probe.example", True, ssl.CERT_REQUIRED)]
    assert (run.outcome, run.error_code) == ("probe_error", "network_error")


@pytest.mark.parametrize(
    "body",
    [
        b"{",
        b"",
        b'{"ok":true,"ok":false}',
        b'{"ok": NaN}',
        rb'{"\u0000": 1}',
        rb'{"\ud800": 1}',
        b"[" * 65 + b"0" + b"]" * 65,
    ],
)
async def test_rejects_invalid_json(database, body):
    endpoint_id = await _seed(database)
    transport = httpx.MockTransport(lambda _: httpx.Response(200, content=body))
    run = await ProbeRunner(database, transport=transport).run(endpoint_id)

    assert (run.outcome, run.error_code) == ("contract_failed", None)
    assert run.differences == [DriftIssue("invalid_json", "")]
    (stored,) = await _rows(database, _runs)
    assert stored.differences == [{"code": "invalid_json", "path": ""}]


async def test_502_timeout_and_recovery_update_one_incident(database):
    endpoint_id = await _seed(database, strict_mode=True)
    responses = iter(
        [
            httpx.Response(502, json={"ok": 0, "new": 1}),
            httpx.ReadTimeout("mock read deadline"),
            httpx.Response(200, json={"ok": True}),
            httpx.Response(502, json={"ok": False}),
        ]
    )

    def handle(_request):
        response = next(responses)
        if isinstance(response, Exception):
            raise response
        return response

    runner = ProbeRunner(database, transport=httpx.MockTransport(handle))
    failure = await runner.run(endpoint_id)
    assert failure.outcome == "contract_failed"
    assert failure.differences == [
        DriftIssue("status_mismatch", "", 200, 502),
        DriftIssue("unexpected_key", "/new"),
        DriftIssue("type_mismatch", "/ok", "boolean", "integer"),
    ]
    (incident,) = await _rows(database, _incidents)
    assert (incident.opened_by_check_run_id, incident.last_failed_check_run_id) == (
        failure.id,
        failure.id,
    )
    assert incident.resolved_at is None

    timeout = await runner.run(endpoint_id)
    assert (timeout.outcome, timeout.error_code, timeout.observed_status) == (
        "probe_error",
        "timeout",
        None,
    )
    (during_outage,) = await _rows(database, _incidents)
    assert during_outage.id == incident.id
    assert during_outage.last_failed_check_run_id == timeout.id
    assert during_outage.resolved_at is None

    recovery = await runner.run(endpoint_id)
    (recovered,) = await _rows(database, _incidents)
    assert recovered.id == incident.id
    assert recovered.resolved_by_check_run_id == recovery.id
    assert recovered.resolved_at.replace(tzinfo=UTC) == recovery.finished_at
    assert recovered.resolution_reason == "recovered"

    relapse = await runner.run(endpoint_id)
    incidents = await _rows(database, _incidents)
    assert len(incidents) == 2
    assert [
        row.opened_by_check_run_id for row in incidents if row.resolved_at is None
    ] == [relapse.id]
    assert {row.id for row in await _rows(database, _runs)} == {
        failure.id,
        timeout.id,
        recovery.id,
        relapse.id,
    }


@pytest.mark.parametrize(
    "target",
    [
        "http://127.0.0.1",
        "http://10.0.0.1",
        "http://172.16.0.1",
        "http://192.168.0.1",
        "http://169.254.169.254",
        "http://224.0.0.1",
        "http://240.0.0.1",
        "http://100.64.0.1",
        "http://192.0.0.8",
        "http://192.0.0.200",
        "http://192.88.99.1",
        "http://[::1]",
        "http://[fc00::1]",
        "http://[fe80::1]",
        "http://[::ffff:10.0.0.1]",
        "http://[ff02::1]",
        "http://[2001:db8::1]",
        "http://[3fff::1]",
        "http://[5f00::1]",
        "http://LOCALHOST./",
        "ftp://probe.example",
        "https://name:password@probe.example",
        "https://probe.example/#",
        "https://mixed.example",
    ],
)
async def test_blocks_unsafe_urls_before_outbound_request(database, dns, target):
    dns["mixed.example"] = ["93.184.215.14", "fc00::1"]
    endpoint_id = await _seed(database, url=target)

    def handle(_request):
        pytest.fail("Blocked URL reached the HTTP transport")

    run = await ProbeRunner(database, transport=httpx.MockTransport(handle)).run(
        endpoint_id
    )
    assert (run.outcome, run.error_code) == ("probe_error", "blocked_destination")


async def test_reports_dns_failure(database):
    endpoint_id = await _seed(database, url="https://missing.example")

    def handle(_request):
        pytest.fail("Unresolved URL reached the HTTP transport")

    run = await ProbeRunner(database, transport=httpx.MockTransport(handle)).run(
        endpoint_id
    )
    assert (run.outcome, run.error_code) == ("probe_error", "dns_failed")


async def test_redirect_is_not_followed_for_status_only_check(database):
    endpoint_id = await _seed(database, expected_status=302, body_contract=None)
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(
            302, headers={"Location": "http://127.0.0.1"}, content=b"invalid JSON"
        )

    run = await ProbeRunner(database, transport=httpx.MockTransport(handle)).run(
        endpoint_id
    )
    assert (run.outcome, run.observed_status) == ("passed", 302)
    assert len(requests) == 1


class Chunks(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"1234"
        yield b"5678"


async def test_body_size_limit_preserves_observed_status_mismatch(database):
    endpoint_id = await _seed(database)
    transport = httpx.MockTransport(lambda _: httpx.Response(502, stream=Chunks()))
    run = await ProbeRunner(database, max_body_bytes=5, transport=transport).run(
        endpoint_id
    )
    assert (run.outcome, run.error_code, run.observed_status) == (
        "probe_error",
        "response_too_large",
        502,
    )
    assert run.differences == [DriftIssue("status_mismatch", "", 200, 502)]


async def test_rejects_compressed_body_without_decoding(database):
    endpoint_id = await _seed(database)

    def handler(request):
        assert request.headers["Accept-Encoding"] == "identity"
        return httpx.Response(
            200, stream=Chunks(), headers={"Content-Encoding": "gzip"}
        )

    run = await ProbeRunner(database, transport=httpx.MockTransport(handler)).run(
        endpoint_id
    )
    assert (run.outcome, run.error_code) == (
        "probe_error",
        "unsupported_content_encoding",
    )


async def test_limits_total_differences_with_status_first(database):
    endpoint_id = await _seed(
        database, body_contract={"type": "array", "items": {"type": "boolean"}}
    )
    transport = httpx.MockTransport(lambda _: httpx.Response(502, json=[0] * 100))
    run = await ProbeRunner(database, transport=transport).run(endpoint_id)
    assert run.diff_truncated
    assert len(run.differences) == 100
    assert run.differences[0] == DriftIssue("status_mismatch", "", 200, 502)
    assert run.differences[-1] == DriftIssue(
        "type_mismatch", "/98", "boolean", "integer"
    )


async def test_enforces_total_deadline_even_if_transport_does_not(database):
    endpoint_id = await _seed(database, url="https://93.184.215.14")

    async def handle(_request):
        await asyncio.Future()

    run = await ProbeRunner(
        database, timeout=0.05, transport=httpx.MockTransport(handle)
    ).run(endpoint_id)
    assert (run.outcome, run.error_code) == ("probe_error", "timeout")


async def test_schedule_advances_only_for_scheduled_runs(database):
    due = datetime.now(UTC) - timedelta(seconds=5)
    endpoint_id = await _seed(database, next_due_at=due)
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"ok": True}))
    runner = ProbeRunner(database, transport=transport)

    await runner.run(endpoint_id)
    (endpoint,) = await _rows(database, _endpoints)
    assert endpoint.next_due_at.replace(tzinfo=UTC) == due

    scheduled = await runner.run(endpoint_id, trigger="scheduled")
    (endpoint,) = await _rows(database, _endpoints)
    assert endpoint.next_due_at.replace(
        tzinfo=UTC
    ) == scheduled.finished_at + timedelta(seconds=300)
    assert endpoint.lease_token is None
    with pytest.raises(ProbeUnavailable, match="not_due"):
        await runner.run(endpoint_id, trigger="scheduled")


async def test_lost_reservation_prevents_stale_run_from_committing(database):
    endpoint_id = await _seed(database)
    replacement_token = uuid4()

    async def handle(_request):
        async with database.begin() as connection:
            await connection.execute(
                _endpoints.update()
                .where(_endpoints.c.id == endpoint_id)
                .values(
                    lease_token=replacement_token,
                )
            )
        return httpx.Response(502, json={"ok": True})

    with pytest.raises(ProbeUnavailable, match="stale"):
        await ProbeRunner(database, transport=httpx.MockTransport(handle)).run(
            endpoint_id
        )
    assert await _rows(database, _runs) == []
    assert await _rows(database, _incidents) == []
    (endpoint,) = await _rows(database, _endpoints)
    assert endpoint.lease_token == replacement_token


async def test_active_lease_blocks_a_probe_and_expired_lease_can_be_reclaimed(database):
    endpoint_id = await _seed(
        database,
        lease_token=uuid4(),
        lease_expires_at=datetime.now(UTC) + timedelta(minutes=1),
    )
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"ok": True}))
    runner = ProbeRunner(database, transport=transport)

    with pytest.raises(ProbeUnavailable, match="busy"):
        await runner.run(endpoint_id)
    assert await _rows(database, _runs) == []

    async with database.begin() as connection:
        await connection.execute(
            _endpoints.update()
            .where(_endpoints.c.id == endpoint_id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    run = await runner.run(endpoint_id, trigger="scheduled")
    assert run.outcome == "passed"
    (endpoint,) = await _rows(database, _endpoints)
    assert (endpoint.lease_token, endpoint.lease_expires_at) == (None, None)


async def test_incident_write_failure_rolls_back_check_and_schedule(database):
    endpoint_id = await _seed(database)
    (original,) = await _rows(database, _endpoints)
    async with database.begin() as connection:
        await connection.exec_driver_sql(
            "CREATE TRIGGER reject_incident BEFORE INSERT ON incidents "
            "BEGIN SELECT RAISE(ABORT, 'mock incident write failure'); END"
        )
    transport = httpx.MockTransport(lambda _: httpx.Response(502, json={"ok": True}))
    with pytest.raises(IntegrityError, match="mock incident write failure"):
        await ProbeRunner(database, transport=transport).run(
            endpoint_id, trigger="scheduled"
        )
    assert await _rows(database, _runs) == []
    (endpoint,) = await _rows(database, _endpoints)
    assert endpoint.next_due_at == original.next_due_at
    assert endpoint.lease_token is not None


async def test_rejects_ambiguous_url_separators_before_dns(dns):
    dns["probe.example\\"] = ["93.184.215.14"]
    with pytest.raises(ProbeTargetError, match="blocked_destination"):
        await validate_probe_url("https://probe.example\\/health")


async def test_recorded_redirect_status_does_not_depend_on_location_syntax(database):
    endpoint_id = await _seed(database, expected_status=302, body_contract=None)
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            302, headers={"Location": "https://probe.example:invalid"}
        )
    )
    run = await ProbeRunner(database, transport=transport).run(endpoint_id)
    assert (run.outcome, run.observed_status, run.error_code) == ("passed", 302, None)


async def test_rechecks_dns_and_never_connects_after_address_changes(database, dns):
    endpoint_id = await _seed(database)
    await validate_probe_url("https://probe.example/")
    dns["probe.example"] = ["::ffff:127.0.0.1"]

    def no_request(_request):
        pytest.fail("The blocked destination must never reach the transport")

    run = await ProbeRunner(database, transport=httpx.MockTransport(no_request)).run(
        endpoint_id
    )
    assert (run.outcome, run.error_code) == ("probe_error", "blocked_destination")


async def test_html_gateway_error_keeps_status_and_body_diagnostics(database):
    endpoint_id = await _seed(database)
    transport = httpx.MockTransport(
        lambda _: httpx.Response(502, text="<h1>Bad Gateway</h1>")
    )
    run = await ProbeRunner(database, transport=transport).run(endpoint_id)
    assert run.outcome == "contract_failed"
    assert run.differences == [
        DriftIssue("status_mismatch", "", 200, 502),
        DriftIssue("invalid_json", ""),
    ]


async def test_amplified_drift_paths_have_a_byte_budget(database, monkeypatch):
    monkeypatch.setattr(probe_runner, "_MAX_DIAGNOSTIC_BYTES", 400, raising=False)
    key = "a" * 120
    contract = {
        "type": "object",
        "properties": {key: {"type": "object", "properties": {}}},
    }
    endpoint_id = await _seed(database, body_contract=contract, strict_mode=True)
    payload = {key: {f"unexpected-{index}": True for index in range(10)}}
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
    run = await ProbeRunner(database, transport=transport).run(endpoint_id)
    assert run.outcome == "contract_failed"
    assert run.diff_truncated
    assert 0 < len(run.differences) < 4


async def test_automatic_recovery_never_precedes_incident_opening(database):
    endpoint_id = await _seed(database)
    answers = iter(
        [
            httpx.Response(502, text="Upstream unavailable"),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    runner = ProbeRunner(
        database, transport=httpx.MockTransport(lambda _: next(answers))
    )
    await runner.run(endpoint_id)
    later = datetime.now(UTC) + timedelta(minutes=1)
    async with database.begin() as connection:
        await connection.execute(_incidents.update().values(opened_at=later))
    recovered = await runner.run(endpoint_id)
    (incident,) = await _rows(database, _incidents)
    assert incident.resolved_by_check_run_id == recovered.id
    assert incident.resolved_at == incident.opened_at
