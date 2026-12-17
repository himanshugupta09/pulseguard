from urllib.parse import urlsplit

import httpx
from sqlalchemy.engine import URL, make_url

DEFAULT_PUBLIC_BASE_URL = "http://127.0.0.1:8000"
CHAOS_CHECKOUT_PATH = "/api/v1/chaos/checkout"
CHAOS_CHECKOUT_URL = DEFAULT_PUBLIC_BASE_URL + CHAOS_CHECKOUT_PATH
LEGACY_CHAOS_CHECKOUT_URL = "http://pulseguard.localhost" + CHAOS_CHECKOUT_PATH


def async_database_url(value: str) -> URL:
    url = make_url(value)
    if url.drivername in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+asyncpg")
    if url.drivername == "postgresql+asyncpg" and "sslmode" in url.query:
        mode = url.query["sslmode"]
        if not isinstance(mode, str) or (
            "ssl" in url.query and url.query["ssl"] != mode
        ):
            raise ValueError("DATABASE_URL must specify one PostgreSQL SSL mode")
        url = url.difference_update_query(["sslmode"]).update_query_dict({"ssl": mode})
    return url


def chaos_checkout_url(public_base_url: str | None) -> str:
    value = (public_base_url or DEFAULT_PUBLIC_BASE_URL).strip()
    try:
        parts = urlsplit(value)
        url = httpx.URL(value)
        if (
            url.scheme in {"http", "https"}
            and url.host
            and (url.port is None or 1 <= url.port <= 65535)
            and parts.path in {"", "/"}
            and not any(char in value for char in "@?#\\")
            and not any(char.isspace() for char in value)
        ):
            return str(url).rstrip("/") + CHAOS_CHECKOUT_PATH
    except (ValueError, httpx.InvalidURL):
        pass
    raise ValueError("PUBLIC_BASE_URL must be an HTTP(S) origin")
