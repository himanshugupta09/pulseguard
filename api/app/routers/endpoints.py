from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import TypeAdapter
from sqlalchemy import case, select
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from ..core.database import check_runs, endpoints, incidents, utc_timestamp
from ..core.pagination import PageCursor, PageLimit, load_page
from ..core.security import DEMO_EMAIL_SUFFIX, CurrentUser, Database
from ..schemas import (
    BodyContract,
    CheckRunRequest,
    CheckRunResponse,
    EndpointCreate,
    EndpointPatch,
    EndpointResponse,
    InferContractRequest,
    InferContractResponse,
    Page,
    ProbeResponse,
    UserResponse,
    validate_status_contract,
)
from ..services.contract_inference import infer_contract
from ..services.probe_runner import ProbeUnavailable
from ..services.url_guard import ProbeTargetError
from .auth import is_demo_target

router = APIRouter(prefix="/endpoints", tags=["endpoints"])
checks_router = APIRouter(prefix="/checks", tags=["checks"])
_inferred_contract = TypeAdapter(BodyContract | None)


async def _owned_endpoint(
    connection: AsyncConnection,
    endpoint_id: UUID,
    user_id: UUID,
    *,
    archived: bool = False,
    lock: bool = False,
) -> RowMapping:
    query = select(endpoints).where(
        endpoints.c.id == endpoint_id, endpoints.c.user_id == user_id
    )
    if not archived:
        query = query.where(endpoints.c.archived_at.is_(None))
    if lock:
        query = query.with_for_update()
    row = (await connection.execute(query)).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Endpoint not found")
    return row


def _require_idle(endpoint: RowMapping, now: datetime) -> None:
    if (
        endpoint.lease_expires_at is not None
        and utc_timestamp(endpoint.lease_expires_at) > now
    ):
        raise HTTPException(409, "Endpoint has an active probe")


async def _check_url(
    payload: EndpointCreate | EndpointPatch, checkout_url: str
) -> None:
    try:
        await payload.validate_url(checkout_url)
    except (ProbeTargetError, TimeoutError) as exc:
        raise HTTPException(
            422, "URL must resolve to an allowed public HTTP or HTTPS destination"
        ) from exc


def _authorize_target(user: UserResponse, url: str, checkout_url: str) -> None:
    if user.email.endswith(DEMO_EMAIL_SUFFIX) and not is_demo_target(url, checkout_url):
        raise HTTPException(403, "Demo accounts can only probe the sample URLs")


@router.post("/infer-contract", response_model=InferContractResponse)
async def infer_endpoint_contract(
    payload: InferContractRequest, user: CurrentUser, request: Request
):
    checkout_url = request.app.state.chaos_checkout_url
    _authorize_target(user, payload.url, checkout_url)
    try:
        result = await infer_contract(
            payload.url,
            payload.method,
            payload.headers,
            transport=request.app.state.probe_transport,
            chaos_app=request.app,
            checkout_url=checkout_url,
        )
        _inferred_contract.validate_python(result["body_contract"])
        return result
    except ProbeTargetError as exc:
        raise HTTPException(
            422, "URL must resolve to an allowed public HTTP or HTTPS destination"
        ) from exc
    except (TimeoutError, httpx.TimeoutException) as exc:
        raise HTTPException(504, "Contract inference timed out") from exc
    except httpx.RequestError as exc:
        raise HTTPException(502, "Could not fetch the response") from exc
    except (ValueError, ArithmeticError, RecursionError) as exc:
        raise HTTPException(
            422, "Response cannot be represented as a PulseGuard JSON contract"
        ) from exc


@router.post("", status_code=201, response_model=EndpointResponse)
async def create_endpoint(
    payload: EndpointCreate, user: CurrentUser, database: Database, request: Request
):
    checkout_url = request.app.state.chaos_checkout_url
    _authorize_target(user, payload.url, checkout_url)
    await _check_url(payload, checkout_url)
    now = datetime.now(UTC)
    async with database.begin() as connection:
        result = await connection.execute(
            endpoints.insert()
            .values(
                **payload.model_dump(mode="json"),
                id=uuid4(),
                user_id=user.id,
                next_due_at=now if payload.enabled else None,
                created_at=now,
                updated_at=now,
            )
            .returning(endpoints)
        )
        return result.mappings().one()


@router.get("", response_model=Page[EndpointResponse])
async def list_endpoints(
    user: CurrentUser,
    database: Database,
    limit: PageLimit = 25,
    cursor: PageCursor = None,
):
    query = select(endpoints).where(
        endpoints.c.user_id == user.id, endpoints.c.archived_at.is_(None)
    )
    return await load_page(
        database, query, endpoints.c.created_at, endpoints.c.id, limit, cursor
    )


@router.get("/{endpoint_id}", response_model=EndpointResponse)
async def get_endpoint(endpoint_id: UUID, user: CurrentUser, database: Database):
    async with database.connect() as connection:
        return await _owned_endpoint(connection, endpoint_id, user.id)


@router.patch("/{endpoint_id}", response_model=EndpointResponse)
async def update_endpoint(
    endpoint_id: UUID,
    payload: EndpointPatch,
    user: CurrentUser,
    database: Database,
    request: Request,
):
    if payload.url is not None:
        async with database.connect() as connection:
            await _owned_endpoint(connection, endpoint_id, user.id)
        checkout_url = request.app.state.chaos_checkout_url
        _authorize_target(user, payload.url, checkout_url)
        await _check_url(payload, checkout_url)

    changes = payload.model_dump(mode="json", exclude_unset=True)
    async with database.begin() as connection:
        endpoint = await _owned_endpoint(connection, endpoint_id, user.id, lock=True)
        if not changes:
            return endpoint
        now = datetime.now(UTC)
        _require_idle(endpoint, now)
        try:
            validate_status_contract(
                changes.get("expected_status", endpoint.expected_status),
                changes.get("body_contract", endpoint.body_contract),
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

        if not changes.get("enabled", endpoint.enabled):
            changes["next_due_at"] = None
        elif not endpoint.enabled:
            changes["next_due_at"] = now
        elif (
            "interval_seconds" in changes
            and changes["interval_seconds"] != endpoint.interval_seconds
        ):
            changes["next_due_at"] = now + timedelta(
                seconds=changes["interval_seconds"]
            )
        result = await connection.execute(
            endpoints.update()
            .where(endpoints.c.id == endpoint_id)
            .values(
                **changes,
                updated_at=now,
            )
            .returning(endpoints)
        )
        return result.mappings().one()


@router.delete("/{endpoint_id}", status_code=204)
async def archive_endpoint(
    endpoint_id: UUID, user: CurrentUser, database: Database
) -> Response:
    async with database.begin() as connection:
        endpoint = await _owned_endpoint(
            connection, endpoint_id, user.id, archived=True, lock=True
        )
        if endpoint.archived_at is None:
            now = datetime.now(UTC)
            _require_idle(endpoint, now)
            await connection.execute(
                endpoints.update()
                .where(endpoints.c.id == endpoint_id)
                .values(
                    enabled=False,
                    archived_at=now,
                    next_due_at=None,
                    lease_token=None,
                    lease_expires_at=None,
                    updated_at=now,
                )
            )
            await connection.execute(
                incidents.update()
                .where(
                    incidents.c.endpoint_id == endpoint_id,
                    incidents.c.resolved_at.is_(None),
                )
                .values(
                    resolved_at=case(
                        (incidents.c.opened_at > now, incidents.c.opened_at), else_=now
                    ),
                    resolution_reason="endpoint_archived",
                )
            )
    return Response(status_code=204)


async def _manual_check(
    endpoint_id: UUID, user: UserResponse, database: AsyncEngine, request: Request
):
    async with database.connect() as connection:
        endpoint = await _owned_endpoint(connection, endpoint_id, user.id)
    _authorize_target(user, endpoint.url, request.app.state.chaos_checkout_url)
    try:
        return await request.app.state.probe_runner.run(endpoint_id)
    except ProbeUnavailable as exc:
        if exc.code == "not_found":
            raise HTTPException(404, "Endpoint not found") from exc
        raise HTTPException(
            409, "Endpoint is paused or a probe is in progress"
        ) from exc


@router.post("/{endpoint_id}/check", status_code=201, response_model=ProbeResponse)
async def run_endpoint_check(
    endpoint_id: UUID, user: CurrentUser, database: Database, request: Request
):
    return await _manual_check(endpoint_id, user, database, request)


@checks_router.post("/run", status_code=201, response_model=CheckRunResponse)
async def run_check(
    payload: CheckRunRequest, user: CurrentUser, database: Database, request: Request
):
    return await _manual_check(payload.endpoint_id, user, database, request)


@router.get("/{endpoint_id}/checks", response_model=Page[CheckRunResponse])
@checks_router.get("", response_model=Page[CheckRunResponse])
async def list_checks(
    endpoint_id: UUID,
    user: CurrentUser,
    database: Database,
    limit: PageLimit = 25,
    cursor: PageCursor = None,
):
    async with database.connect() as connection:
        await _owned_endpoint(connection, endpoint_id, user.id, archived=True)
    query = select(check_runs).where(check_runs.c.endpoint_id == endpoint_id)
    return await load_page(
        database, query, check_runs.c.finished_at, check_runs.c.id, limit, cursor
    )


@checks_router.get("/{run_id}", response_model=CheckRunResponse)
async def get_check(run_id: UUID, user: CurrentUser, database: Database):
    query = (
        select(check_runs)
        .join(endpoints, endpoints.c.id == check_runs.c.endpoint_id)
        .where(
            check_runs.c.id == run_id,
            endpoints.c.user_id == user.id,
        )
    )
    async with database.connect() as connection:
        row = (await connection.execute(query)).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Check run not found")
    return row
