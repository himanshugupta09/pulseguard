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
from ..schemas import Credentials, RegisterRequest, TokenResponse, UserResponse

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
DEMO_TARGETS = frozenset(url for _, url, _ in _DEMO_SAMPLES)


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


@router.post("/demo")
async def demo(
    credentials: BearerCredentials,
    database: Database,
    request: Request,
    response: Response,
) -> TokenResponse:
    secret = get_jwt_secret(request)
    response.headers["Cache-Control"] = "no-store"
    if credentials is not None:
        user = await get_current_user(request, credentials, database)
        if user.email.endswith(DEMO_EMAIL_SUFFIX):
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
                {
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
                for name, url, contract in _DEMO_SAMPLES
            ],
        )
    return create_access_token(user_id, secret)
