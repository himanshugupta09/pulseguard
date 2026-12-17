import pytest
from sqlalchemy.dialects.postgresql.asyncpg import PGDialect_asyncpg

from app.core.config import async_database_url, chaos_checkout_url


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+asyncpg"])
def test_managed_postgres_url_passes_ssl_mode_to_asyncpg(scheme):
    url = async_database_url(
        f"{scheme}://user:p%40ss@db.example:5432/pulseguard?sslmode=require"
        "&prepared_statement_cache_size=0"
    )
    assert url.drivername == "postgresql+asyncpg"
    args, kwargs = PGDialect_asyncpg().create_connect_args(url)
    assert not args
    assert kwargs == {
        "host": "db.example",
        "port": 5432,
        "database": "pulseguard",
        "user": "user",
        "password": "p@ss",
        "ssl": "require",
        "prepared_statement_cache_size": 0,
    }


def test_sqlite_url_keeps_test_driver():
    url = async_database_url("sqlite+aiosqlite:///:memory:")
    assert url.drivername == "sqlite+aiosqlite"
    assert url.database == ":memory:"


@pytest.mark.parametrize(
    "origin",
    [
        "https://api.example/other",
        "https://user@api.example",
        "https://api.example/?",
        "https://api.example/#",
        "https://api.example:0",
        "ftp://api.example",
        "https://",
    ],
)
def test_public_base_url_rejects_non_origins(origin):
    with pytest.raises(ValueError, match="PUBLIC_BASE_URL"):
        chaos_checkout_url(origin)
