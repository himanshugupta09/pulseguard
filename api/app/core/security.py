import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from ..schemas import TokenResponse, UserResponse
from .database import get_database, users

TOKEN_LIFETIME_SECONDS = 900
DEMO_EMAIL_SUFFIX = "@demo.pulseguard.invalid"
_JWT_ISSUER = "pulseguard"
_JWT_AUDIENCE = "pulseguard-api"
_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
_dummy_hash = _hasher.hash(secrets.token_urlsafe(32))
_bearer = HTTPBearer(auto_error=False)

BearerCredentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
Database = Annotated[AsyncEngine, Depends(get_database)]


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, encoded: str | None) -> bool:
    try:
        verified = _hasher.verify(
            encoded if encoded is not None else _dummy_hash, password
        )
    except (VerificationError, InvalidHashError):
        return False
    return encoded is not None and verified


def get_jwt_secret(request: Request) -> str:
    secret = request.app.state.jwt_secret
    if not secret or len(secret.encode("utf-8")) < 32:
        raise HTTPException(503, "Authentication is unavailable")
    return secret


def create_access_token(user_id: UUID, secret: str) -> TokenResponse:
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "sub": str(user_id),
            "iss": _JWT_ISSUER,
            "aud": _JWT_AUDIENCE,
            "iat": now,
            "exp": now + timedelta(seconds=TOKEN_LIFETIME_SECONDS),
        },
        secret,
        algorithm="HS256",
    )
    return TokenResponse(access_token=token, expires_in=TOKEN_LIFETIME_SECONDS)


def decode_access_token(token: str, secret: str) -> UUID:
    claims = jwt.decode(
        token,
        secret,
        algorithms=["HS256"],
        issuer=_JWT_ISSUER,
        audience=_JWT_AUDIENCE,
        options={"require": ["sub", "iat", "exp", "iss", "aud"]},
    )
    return UUID(claims["sub"])


def invalid_credentials() -> HTTPException:
    return HTTPException(
        401, "Invalid credentials", headers={"WWW-Authenticate": "Bearer"}
    )


async def get_current_user(
    request: Request,
    credentials: BearerCredentials,
    database: Database,
) -> UserResponse:
    if credentials is None:
        raise invalid_credentials()
    try:
        user_id = decode_access_token(credentials.credentials, get_jwt_secret(request))
    except (jwt.InvalidTokenError, ValueError) as exc:
        raise invalid_credentials() from exc

    async with database.connect() as connection:
        user = (
            (
                await connection.execute(
                    select(users.c.id, users.c.email, users.c.created_at).where(
                        users.c.id == user_id
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
    if user is None:
        raise invalid_credentials()
    return UserResponse.model_validate(user)


CurrentUser = Annotated[UserResponse, Depends(get_current_user)]


async def verify_cron_secret(
    request: Request,
    supplied: Annotated[str | None, Header(alias="X-Cron-Secret")] = None,
) -> None:
    expected = request.app.state.cron_secret
    if not expected or expected == request.app.state.jwt_secret:
        raise HTTPException(503, "Cron authentication is unavailable")
    if supplied is None or not hmac.compare_digest(
        expected.encode("utf-8"), supplied.encode("utf-8")
    ):
        raise HTTPException(401, "Invalid cron credentials")
