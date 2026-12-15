import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from .core.database import async_database_url
from .routers import auth, cron, endpoints, incidents
from .services.probe_runner import ProbeRunner


def create_app(
    *,
    database: AsyncEngine | None = None,
    jwt_secret: str | None = None,
    cron_secret: str | None = None,
    probe_transport: httpx.AsyncBaseTransport | None = None,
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

    application = FastAPI(title="PulseGuard", version="1.0.0", lifespan=lifespan)
    application.state.database = engine
    application.state.jwt_secret = (
        os.getenv("JWT_SECRET") if jwt_secret is None else jwt_secret
    )
    application.state.cron_secret = (
        os.getenv("CRON_SECRET") if cron_secret is None else cron_secret
    )
    application.state.probe_runner = (
        ProbeRunner(engine, transport=probe_transport) if engine is not None else None
    )

    origins = [
        origin.strip()
        for origin in os.getenv("CORS_ORIGINS", "").split(",")
        if origin.strip()
    ]
    if origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type"],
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

    for router in (
        auth.router,
        endpoints.router,
        endpoints.checks_router,
        incidents.router,
        cron.router,
    ):
        application.include_router(router, prefix="/api/v1")
    return application


app = create_app()
