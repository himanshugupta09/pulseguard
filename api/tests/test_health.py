import httpx
import pytest
import pytest_asyncio

from app.main import create_app

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def health_client(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
    ) as client:
        yield client


async def test_service_info(health_client):
    response = await health_client.get("/")
    assert response.status_code == 200
    assert response.json() == {
        "service": "PulseGuard API",
        "status": "ok",
        "health": "/health",
        "docs": "/docs",
    }


@pytest.mark.parametrize("path", ["/health", "/api/v1/health"])
async def test_health_without_database(health_client, path):
    response = await health_client.get(path)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
