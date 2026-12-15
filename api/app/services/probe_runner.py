import asyncio
import json
import math
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from time import perf_counter_ns
from typing import Any, Literal
from uuid import UUID, uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from ..core.database import check_runs as _runs
from ..core.database import endpoints as _endpoints
from ..core.database import incidents as _incidents
from ..core.database import utc_timestamp
from .contract_diff import MAX_CONTRACT_DEPTH, DriftIssue, iter_contract_issues
from .url_guard import ProbeTargetError, validate_probe_url

_MAX_DIFFERENCES = 100
_MAX_DIAGNOSTIC_BYTES = 64 * 1024

type Trigger = Literal["manual", "scheduled"]
type Outcome = Literal["passed", "contract_failed", "probe_error"]
type IncidentTransition = Literal["opened", "resolved"]


class ProbeUnavailable(RuntimeError):
    """The endpoint could not be reserved, or the reservation became stale."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class CheckRun:
    id: UUID
    endpoint_id: UUID
    trigger: Trigger
    started_at: datetime
    finished_at: datetime
    duration_ms: int
    expected_status: int
    observed_status: int | None
    outcome: Outcome
    differences: list[DriftIssue]
    diff_truncated: bool
    error_code: str | None
    incident_transition: IncidentTransition | None = None


@dataclass(frozen=True)
class _Reservation:
    endpoint_id: UUID
    token: UUID
    url: str
    expected_status: int
    body_contract: dict | None
    strict_mode: bool
    interval_seconds: int


def _unique_object(pairs: list[tuple[str, Any]]) -> dict:
    obj: dict = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON object key")
        # These keys cannot be persisted as JSONB drift paths.
        if "\x00" in key:
            raise ValueError("JSON object key contains a null character")
        key.encode("utf-8")
        obj[key] = value
    return obj


def _reject_constant(value: str) -> Any:
    raise ValueError(f"Invalid JSON constant: {value}")


def _decode_payload(body: bytearray) -> Any:
    payload = json.loads(
        body,
        object_pairs_hook=_unique_object,
        parse_constant=_reject_constant,
        parse_float=Decimal,
        parse_int=Decimal,
    )
    _check_depth(payload, 0)
    return payload


def _check_depth(value: Any, depth: int) -> None:
    if depth > MAX_CONTRACT_DEPTH:
        raise ValueError("Response JSON exceeds the supported nesting depth")
    if isinstance(value, dict):
        value = value.values()
    elif not isinstance(value, list):
        return
    for child in value:
        _check_depth(child, depth + 1)


async def _ignore_redirect_location(response: httpx.Response) -> None:
    # HTTPX otherwise constructs a next request from Location even with redirects disabled.
    if response.is_redirect:
        response.headers.pop("Location", None)


class ProbeRunner:
    def __init__(
        self,
        database: AsyncEngine,
        *,
        timeout: float = 10.0,
        max_body_bytes: int = 1_048_576,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not math.isfinite(timeout) or timeout <= 0 or max_body_bytes <= 0:
            raise ValueError(
                "Probe timeout and response size limit must be positive and finite"
            )
        self._database = database
        self._timeout = timeout
        self._max_body_bytes = max_body_bytes
        self._transport = transport

    async def run(self, endpoint_id: UUID, *, trigger: Trigger = "manual") -> CheckRun:
        reservation = await self._reserve(endpoint_id, trigger)
        run = await self._probe(reservation, trigger)
        transition = await self._finalize(reservation, run)
        return replace(run, incident_transition=transition)

    async def _reserve(self, endpoint_id: UUID, trigger: Trigger) -> _Reservation:
        async with self._database.begin() as connection:
            query = (
                select(_endpoints)
                .where(
                    _endpoints.c.id == endpoint_id, _endpoints.c.archived_at.is_(None)
                )
                .with_for_update(skip_locked=trigger == "scheduled")
            )
            row = (await connection.execute(query)).mappings().one_or_none()
            if row is None:
                raise ProbeUnavailable(
                    "not_found_or_locked" if trigger == "scheduled" else "not_found"
                )
            if not row.enabled:
                raise ProbeUnavailable("paused")

            now = datetime.now(UTC)
            expires_at = row.lease_expires_at
            if expires_at is not None and utc_timestamp(expires_at) > now:
                raise ProbeUnavailable("busy")
            due_at = row.next_due_at
            if trigger == "scheduled" and (
                due_at is None or utc_timestamp(due_at) > now
            ):
                raise ProbeUnavailable("not_due")

            token = uuid4()
            await connection.execute(
                _endpoints.update()
                .where(_endpoints.c.id == endpoint_id)
                .values(
                    lease_token=token,
                    lease_expires_at=now + timedelta(seconds=self._timeout + 5),
                )
            )
            return _Reservation(
                endpoint_id,
                token,
                row.url,
                row.expected_status,
                row.body_contract,
                row.strict_mode,
                row.interval_seconds,
            )

    async def _probe(self, reservation: _Reservation, trigger: Trigger) -> CheckRun:
        started_at = datetime.now(UTC)
        start = perf_counter_ns()
        observed_status = None
        differences: list[DriftIssue] = []
        truncated = False
        error_code = None
        try:
            async with asyncio.timeout(self._timeout):
                target = await validate_probe_url(reservation.url)
                # A fresh connection pool keeps TLS identity scoped to this one request.
                async with (
                    httpx.AsyncClient(
                        timeout=self._timeout,
                        transport=self._transport,
                        trust_env=False,
                        follow_redirects=False,
                        event_hooks={"response": [_ignore_redirect_location]},
                    ) as client,
                    client.stream(
                        "GET",
                        target.url,
                        headers={
                            "Host": target.host_header,
                            "Accept-Encoding": "identity",
                        },
                        extensions={"sni_hostname": target.tls_hostname},
                    ) as response,
                ):
                    if not 200 <= response.status_code <= 599:
                        raise httpx.RemoteProtocolError(
                            "Expected a final HTTP response"
                        )
                    observed_status = response.status_code
                    if observed_status != reservation.expected_status:
                        differences.append(
                            DriftIssue(
                                "status_mismatch",
                                "",
                                reservation.expected_status,
                                observed_status,
                            )
                        )
                    body_contract = reservation.body_contract
                    if body_contract is not None:
                        body_issues, error_code, truncated = await self._body_diff(
                            response,
                            body_contract,
                            reservation.strict_mode,
                            _MAX_DIFFERENCES - len(differences),
                        )
                        differences.extend(body_issues)
        except ProbeTargetError as exc:
            error_code = exc.code
        except (TimeoutError, httpx.TimeoutException):
            error_code = "timeout"
        except httpx.RequestError:
            error_code = "network_error"

        outcome: Outcome = "passed"
        if error_code is not None:
            outcome = "probe_error"
        elif differences or truncated:
            outcome = "contract_failed"

        return CheckRun(
            id=uuid4(),
            endpoint_id=reservation.endpoint_id,
            trigger=trigger,
            started_at=started_at,
            finished_at=max(started_at, datetime.now(UTC)),
            duration_ms=(perf_counter_ns() - start) // 1_000_000,
            expected_status=reservation.expected_status,
            observed_status=observed_status,
            outcome=outcome,
            differences=differences,
            diff_truncated=truncated,
            error_code=error_code,
        )

    async def _body_diff(
        self, response: httpx.Response, contract: dict, strict: bool, limit: int
    ) -> tuple[list[DriftIssue], str | None, bool]:
        # A compressed chunk could expand past the size limit before HTTPX yields it.
        if (
            response.headers.get("content-encoding", "identity").strip().lower()
            != "identity"
        ):
            return [], "unsupported_content_encoding", False
        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > self._max_body_bytes:
                return [], "response_too_large", False
            body.extend(chunk)
        try:
            payload = _decode_payload(body)
        except (ValueError, ArithmeticError, RecursionError):
            return [DriftIssue("invalid_json", "")], None, False
        issues: list[DriftIssue] = []
        size = 0
        for issue in iter_contract_issues(contract, payload, strict):
            size += len(json.dumps(asdict(issue))) + 2
            if size > _MAX_DIAGNOSTIC_BYTES or len(issues) >= limit:
                return issues, None, True
            issues.append(issue)
        return issues, None, False

    async def _finalize(
        self, reservation: _Reservation, run: CheckRun
    ) -> IncidentTransition | None:
        async with self._database.begin() as connection:
            release = (
                _endpoints.update()
                .where(
                    _endpoints.c.id == run.endpoint_id,
                    _endpoints.c.lease_token == reservation.token,
                    _endpoints.c.lease_expires_at > datetime.now(UTC),
                )
                .values(lease_token=None, lease_expires_at=None)
            )
            if run.trigger == "scheduled":
                release = release.values(
                    next_due_at=run.finished_at
                    + timedelta(seconds=reservation.interval_seconds)
                )
            if (
                await connection.execute(release.returning(_endpoints.c.id))
            ).scalar_one_or_none() is None:
                raise ProbeUnavailable("stale")

            values = asdict(run)
            del values["incident_transition"]
            values["differences"] = [
                {key: value for key, value in difference.items() if value is not None}
                for difference in values["differences"]
            ]
            await connection.execute(_runs.insert().values(**values))
            return await _update_incident(connection, run)


async def _update_incident(
    connection: AsyncConnection, run: CheckRun
) -> IncidentTransition | None:
    incident = (
        await connection.execute(
            select(_incidents.c.id, _incidents.c.opened_at).where(
                _incidents.c.endpoint_id == run.endpoint_id,
                _incidents.c.resolved_at.is_(None),
            )
        )
    ).one_or_none()
    if incident is None:
        if run.outcome != "passed":
            await connection.execute(
                _incidents.insert().values(
                    id=uuid4(),
                    endpoint_id=run.endpoint_id,
                    opened_by_check_run_id=run.id,
                    last_failed_check_run_id=run.id,
                    opened_at=run.finished_at,
                )
            )
            return "opened"
        return None

    update_incident = _incidents.update().where(_incidents.c.id == incident.id)
    if run.outcome == "passed":
        await connection.execute(
            update_incident.values(
                resolved_by_check_run_id=run.id,
                resolved_at=max(run.finished_at, utc_timestamp(incident.opened_at)),
                resolution_reason="recovered",
            )
        )
        return "resolved"
    await connection.execute(update_incident.values(last_failed_check_run_id=run.id))
    return None
