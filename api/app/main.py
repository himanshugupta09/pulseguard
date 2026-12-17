import os
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from starlette.types import ASGIApp

from .core.config import async_database_url, chaos_checkout_url
from .core.http import APIRequestLimits
from .core.security import AuthRateLimits
from .routers import alerts, auth, chaos, cron, endpoints, incidents, public_status
from .services.alert_dispatcher import AlertDispatcher
from .services.probe_runner import ProbeRunner


class PulseGuardApp(FastAPI):
    def build_middleware_stack(self) -> ASGIApp:
        stack = APIRequestLimits(super().build_middleware_stack())
        if self.state.cors_origins:
            return CORSMiddleware(
                stack,
                allow_origins=self.state.cors_origins,
                allow_methods=["GET", "POST", "PATCH", "DELETE"],
                allow_headers=["Authorization", "Content-Type"],
                expose_headers=["Retry-After"],
            )
        return stack


def _cors_origins(value: str) -> list[str]:
    origins = []
    for item in value.split(","):
        origin = item.strip()
        if not origin:
            continue
        parts = urlsplit(origin)
        if (
            parts.scheme not in {"https", "http"}
            or not parts.hostname
            or parts.username is not None
            or parts.path not in {"", "/"}
            or "?" in origin
            or "#" in origin
        ):
            raise ValueError("CORS_ORIGINS must contain explicit HTTP or HTTPS origins")
        origins.append(str(httpx.URL(origin)).rstrip("/"))
    return origins


def create_app(
    *,
    database: AsyncEngine | None = None,
    jwt_secret: str | None = None,
    cron_secret: str | None = None,
    probe_transport: httpx.AsyncBaseTransport | None = None,
    alert_transport: httpx.AsyncBaseTransport | None = None,
    triage_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    url = os.getenv("DATABASE_URL")
    own_database = (
        create_async_engine(async_database_url(url), pool_pre_ping=True)
        if database is None and url
        else None
    )
    engine = database if database is not None else own_database

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            if own_database is not None:
                await own_database.dispose()

    application = PulseGuardApp(title="PulseGuard", version="1.0.0", lifespan=lifespan)
    application.state.database = engine
    application.state.auth_rate_limits = AuthRateLimits()
    application.state.cors_origins = _cors_origins(os.getenv("CORS_ORIGINS", ""))
    application.state.jwt_secret = (
        os.getenv("JWT_SECRET") if jwt_secret is None else jwt_secret
    )
    application.state.cron_secret = (
        os.getenv("CRON_SECRET") if cron_secret is None else cron_secret
    )
    application.state.chaos_checkout_url = chaos_checkout_url(
        os.getenv("PUBLIC_BASE_URL")
    )
    application.state.chaos_mode = "healthy"
    application.state.probe_transport = probe_transport
    application.state.triage_transport = triage_transport
    application.state.alert_dispatcher = None
    application.state.probe_runner = None
    if engine is not None:
        dispatcher = AlertDispatcher(engine, transport=alert_transport)
        application.state.alert_dispatcher = dispatcher
        application.state.probe_runner = ProbeRunner(
            engine,
            transport=probe_transport,
            alert_dispatcher=dispatcher,
            triage_transport=triage_transport,
            chaos_app=application,
            checkout_url=application.state.chaos_checkout_url,
        )

    @application.exception_handler(RequestValidationError)
    async def validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # The default error details can echo submitted passwords.
        return JSONResponse(
            status_code=422,
            content={
                "detail": [
                    {key: error[key] for key in ("type", "loc", "msg")}
                    for error in exc.errors()
                ]
            },
        )

    @application.get("/")
    async def service_info() -> dict[str, str]:
        return {
            "service": "PulseGuard API",
            "status": "ok",
            "health": "/health",
            "docs": "/docs",
        }

    @application.get("/health")
    @application.get("/api/v1/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    for router in (
        auth.router,
        endpoints.router,
        endpoints.checks_router,
        incidents.router,
        alerts.router,
        chaos.router,
        public_status.router,
        cron.router,
    ):
        application.include_router(router, prefix="/api/v1")
    return application


app = create_app()
