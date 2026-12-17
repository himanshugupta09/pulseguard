from datetime import UTC, datetime
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from ..core.database import endpoints, users
from ..core.security import (
    DEMO_EMAIL_SUFFIX,
    BearerCredentials,
    CurrentUser,
    Database,
    create_access_token,
    get_current_user,
    get_jwt_secret,
    hash_password,
    invalid_credentials,
    verify_password,
)
from ..schemas import (
    Credentials,
    RegisterRequest,
    StatusSettings,
    TokenResponse,
    UserResponse,
)
from ..services.url_guard import is_chaos_checkout
from .chaos import CHECKOUT_CONTRACT

router = APIRouter(prefix="/auth", tags=["auth"])
_DEMO_SAMPLES = (
    ("Example website", "https://example.com/", None),
    (
        "GitHub REST API",
        "https://api.github.com/",
        {
            "type": "object",
            "properties": {"current_user_url": {"type": "string"}},
            "required": ["current_user_url"],
        },
    ),
)
_DEMO_TARGETS = frozenset(url for _, url, _ in _DEMO_SAMPLES)


def is_demo_target(url: str, checkout_url: str) -> bool:
    return url in _DEMO_TARGETS or is_chaos_checkout(url, checkout_url)


def _demo_endpoint(user_id, now, sample):
    name, url, contract = sample
    return {
        "id": uuid4(),
        "user_id": user_id,
        "name": name,
        "url": url,
        "expected_status": 200,
        "body_contract": contract,
        "next_due_at": now,
        "created_at": now,
        "updated_at": now,
    }


async def _seed_chaos_for_existing_demo(database, user_id, sample):
    _, checkout_url, _ = sample
    async with database.begin() as connection:
        await connection.execute(
            select(users.c.id).where(users.c.id == user_id).with_for_update()
        )
        existing = await connection.scalar(
            select(endpoints.c.id)
            .where(
                endpoints.c.user_id == user_id,
                endpoints.c.url == checkout_url,
                endpoints.c.archived_at.is_(None),
            )
            .limit(1)
        )
        if existing is None:
            await connection.execute(
                endpoints.insert().values(
                    **_demo_endpoint(user_id, datetime.now(UTC), sample)
                )
            )


@router.post("/register", status_code=201)
async def register(
    payload: RegisterRequest, database: Database, request: Request
) -> UserResponse:
    request.app.state.auth_rate_limits.check(request, "register", 5)
    if payload.email.endswith(DEMO_EMAIL_SUFFIX):
        raise HTTPException(422, "That email domain is reserved for demo accounts")
    user = UserResponse(id=uuid4(), email=payload.email, created_at=datetime.now(UTC))
    encoded = await run_in_threadpool(hash_password, payload.password)
    try:
        async with database.begin() as connection:
            await connection.execute(
                users.insert().values(**user.model_dump(), password_hash=encoded)
            )
    except IntegrityError as exc:
        raise HTTPException(409, "Email is already registered") from exc
    return user


@router.post("/login")
async def login(
    payload: Credentials, database: Database, request: Request, response: Response
) -> TokenResponse:
    secret = get_jwt_secret(request)
    request.app.state.auth_rate_limits.check(request, "login", 10)
    async with database.connect() as connection:
        user = (
            (
                await connection.execute(
                    select(users.c.id, users.c.password_hash).where(
                        users.c.email == payload.email
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
    encoded = (
        None
        if user is None or payload.email.endswith(DEMO_EMAIL_SUFFIX)
        else user.password_hash
    )
    if not await run_in_threadpool(verify_password, payload.password, encoded):
        raise invalid_credentials()
    response.headers["Cache-Control"] = "no-store"
    return create_access_token(user.id, secret)


@router.get("/me")
async def me(user: CurrentUser) -> UserResponse:
    return user


@router.patch("/me", response_model=UserResponse)
async def update_settings(
    payload: StatusSettings, user: CurrentUser, database: Database
):
    try:
        async with database.begin() as connection:
            result = await connection.execute(
                users.update()
                .where(users.c.id == user.id)
                .values(**payload.model_dump())
                .returning(users)
            )
            return result.mappings().one()
    except IntegrityError as exc:
        raise HTTPException(409, "Status slug already in use") from exc


@router.post("/demo")
async def demo(
    credentials: BearerCredentials,
    database: Database,
    request: Request,
    response: Response,
) -> TokenResponse:
    secret = get_jwt_secret(request)
    response.headers["Cache-Control"] = "no-store"
    chaos_sample = (
        "Chaos Lab checkout",
        request.app.state.chaos_checkout_url,
        CHECKOUT_CONTRACT,
    )
    if credentials is not None:
        user = await get_current_user(request, credentials, database)
        if user.email.endswith(DEMO_EMAIL_SUFFIX):
            await _seed_chaos_for_existing_demo(database, user.id, chaos_sample)
            return create_access_token(user.id, secret)

    request.app.state.auth_rate_limits.check(request, "demo", 5)
    user_id = uuid4()
    now = datetime.now(UTC)
    async with database.begin() as connection:
        await connection.execute(
            users.insert().values(
                id=user_id,
                email=f"{user_id.hex}{DEMO_EMAIL_SUFFIX}",
                password_hash="!demo",
                created_at=now,
            )
        )
        await connection.execute(
            endpoints.insert(),
            [
                _demo_endpoint(user_id, now, sample)
                for sample in (*_DEMO_SAMPLES, chaos_sample)
            ],
        )
    return create_access_token(user_id, secret)
