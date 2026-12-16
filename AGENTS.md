# PulseGuard repository guide

PulseGuard is an API Contract & Outage Sentinel. It probes monitored HTTP endpoints, compares responses with configured contracts, and tracks incidents until recovery.

## Monorepo

- `api/` contains the Python 3.12 backend. It uses FastAPI, async SQLAlchemy 2.0, Alembic, PostgreSQL, httpx, Pydantic v2, and pytest.
- `mobile/` contains the TypeScript React Native client. It uses Expo Router and targets both Android APK and Expo Web.
- `mcp_server/` connects Codex to the authenticated PulseGuard API. Follow [the setup guide](mcp_server/README.md) to register `pulseguard`. Start with `list_open_incidents` and `get_incident_contract_diff`, then use the [incident-triage skill](.agents/skills/incident-triage/SKILL.md) for a regression test and repair. Run `trigger_verification_probe` for an authorized live check. Reserve `set_chaos_mode` for demos.
- `docs/ARCHITECTURE.md` defines the planned data model, contract comparison, and API. `CODEX_EVIDENCE.md` tracks the build lifecycle.

## Engineering rules

- Apply every database schema change through Alembic. Give each migration a unique revision ID and descriptive filename, base it on the current head, and keep one linear migration history. Never use `create_all` to bypass migrations in production.
- Never commit `.env` files, secrets, local SQLite test files, or sample uploads. Keep credentials in local environment configuration or the deployment secret store.
- Validate every outbound probe URL and block `localhost`, loopback, link-local, RFC1918 private IPv4 ranges, and other non-public destinations. Check IPv4 and IPv6 destinations, including DNS results, before connecting. Connect to a validated address and disable redirects. [OWASP SSRF Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html)
- Add deterministic pytest unit tests for every new backend module. Mock outbound httpx responses and failures in probe-related tests. CI must make zero live external network calls during tests.

## Standard commands

Run these once the corresponding app and dependencies are in place.

| From | Command | Purpose |
| --- | --- | --- |
| `api/` | `uvicorn app.main:app --reload` | Run the local API with reload. |
| `api/` | `alembic upgrade head` | Apply committed migrations to the configured database. |
| `api/` | `pytest` | Run the backend test suite. |
| `api/` | `ruff check .` | Lint backend Python files. |
| `mobile/` | `npx expo export --platform web` | Export the Expo Web build. |
