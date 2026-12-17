import socket
from collections import deque
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.ext.asyncio import create_async_engine

from app.main import create_app

_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def offline_triage(monkeypatch):
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)


@pytest_asyncio.fixture
async def database():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.close()

    def migrate(connection):
        config = Config(str(_ROOT / "alembic.ini"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    try:
        async with engine.begin() as connection:
            await connection.run_sync(migrate)
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def upstream(monkeypatch):
    def getaddrinfo(host, port, *_args):
        addresses = {
            "probe.example": ["93.184.215.14"],
            "webhook.example": ["93.184.215.14"],
            "mixed.example": ["93.184.215.14", "::ffff:10.0.0.1"],
            "internal.example": ["10.0.0.1"],
            "discord.com": ["162.159.128.233"],
            "exp.host": ["104.18.20.17"],
            "api.telegram.org": ["149.154.167.220"],
            "hooks.slack.com": ["3.93.218.146"],
            "generativelanguage.googleapis.com": ["142.250.190.10"],
            "api.groq.com": ["104.18.1.10"],
        }.get(host, [])
        if not addresses:
            raise socket.gaierror(socket.EAI_NONAME, "Unknown mock hostname")
        return [
            (
                socket.AF_INET6 if ":" in address else socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                (address, port),
            )
            for address in addresses
        ]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return deque()


@pytest.fixture
def milestone_app(database, upstream):
    async def respond(request):
        if not upstream:
            pytest.fail("Unexpected network request")
        return await upstream.popleft()(request)

    transport = httpx.MockTransport(respond)
    return create_app(
        database=database,
        jwt_secret="j" * 32,
        cron_secret="c" * 32,
        probe_transport=transport,
        alert_transport=transport,
        triage_transport=transport,
    )


@pytest_asyncio.fixture
async def milestone_client(milestone_app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=milestone_app),
        base_url="http://pulseguard.test/api/v1",
    ) as client:
        yield client
