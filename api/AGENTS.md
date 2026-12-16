# PulseGuard backend

- Follow the root repository guide and `docs/ARCHITECTURE.md`. Keep table definitions and database constraints in sync with Alembic. Give each schema change one descriptive migration based on the current head, and keep the history linear. Production schema changes go through Alembic.
- Route every outbound HTTP URL through `app/services/url_guard.py`, including alert webhooks and hosted notification providers. Revalidate DNS at send time, reject any non-public IPv4 or IPv6 answer, pin the connection address, preserve the original HTTP and TLS host, and disable redirects and environment proxies.
- Keep the Chaos Lab exception exact and in-process. Only the fixed checkout GET can use the local ASGI transport. Never allow a private network connection for any URL.
- Use deterministic pytest coverage for backend changes. Mock outbound HTTP with `httpx.MockTransport` and mock DNS where needed. Tests and CI must never make live external requests.
- Run `ruff check .` and `pytest -v` from `api/` before considering backend work complete. Apply any new migration with `alembic upgrade head` against a fresh test database.
