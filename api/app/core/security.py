import hmac
import secrets
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from math import ceil
from time import monotonic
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
_RATE_WINDOW_SECONDS = 60
_MAX_RATE_WINDOWS = 4096
_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
_dummy_hash = _hasher.hash(secrets.token_urlsafe(32))
_bearer = HTTPBearer(auto_error=False)

BearerCredentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
Database = Annotated[AsyncEngine, Depends(get_database)]


class AuthRateLimits:
    """Bound login and account provisioning work per client and worker."""

    def __init__(self) -> None:
        self._windows: OrderedDict[tuple[str, str], tuple[float, int]] = OrderedDict()

    def check(self, request: Request, action: str, limit: int) -> None:
        now = monotonic()
        while self._windows and next(iter(self._windows.values()))[0] <= now:
            self._windows.popitem(last=False)
        key = (action, request.client.host if request.client else "unknown")
        current = self._windows.get(key)
        if current is None and len(self._windows) < _MAX_RATE_WINDOWS:
            self._windows[key] = (now + _RATE_WINDOW_SECONDS, 1)
            return
        if current is not None and current[1] < limit:
            self._windows[key] = (current[0], current[1] + 1)
            return
        expires_at = current[0] if current else next(iter(self._windows.values()))[0]
        raise HTTPException(
            429,
            "Too many authentication requests",
            headers={
                "Retry-After": str(ceil(expires_at - now)),
            },
        )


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
    if not secret or not secret.strip() or len(secret.encode("utf-8")) < 32:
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
                    select(
                        users.c.id,
                        users.c.email,
                        users.c.created_at,
                        users.c.public_slug,
                        users.c.is_status_public,
                    ).where(users.c.id == user_id)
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
    if (
        not expected
        or not expected.strip()
        or len(expected.encode("utf-8")) < 32
        or expected == request.app.state.jwt_secret
    ):
        raise HTTPException(503, "Cron authentication is unavailable")
    if supplied is None or not hmac.compare_digest(
        expected.encode("utf-8"), supplied.encode("utf-8")
    ):
        raise HTTPException(401, "Invalid cron credentials")
