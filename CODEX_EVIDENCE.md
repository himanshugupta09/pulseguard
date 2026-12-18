# PulseGuard lifecycle evidence

Repository evidence is anchored to `ae38216`, the checkout inspected on 2026-12-18. Commit references are abbreviated SHAs from `git log --oneline -n 40`. Live HTTP checks and local verification results are recorded below.

## 8-Stage Codex Lifecycle Matrix

| Stage | Commit evidence | Work and verification |
| --- | --- | --- |
| Understand | `9332f75` | Inspected the initial repository and captured the core requirements for endpoint monitoring, contract comparison, incident recovery, and Android and web delivery. |
| Plan | `9332f75`, `7dc4a66`, `9a528d6` | Specified the schema, API, contract and incident lifecycles, and monorepo rules. Extended the architecture for alert delivery, public status, and stored AI diagnoses. |
| Build | `fa64477`, `373b187`, `b74ff22`, `a50cbf7`, `7dc4a66`, `9a528d6`, `a0060f3` | Built the FastAPI service and Alembic schema, guarded probes and recursive contract diffs, JWT auth and owner-scoped routes, manual and scheduled probes, alerts, contract inference, Chaos Lab, public status, and AI triage with deterministic fallback. Added the Codex MCP bridge and Expo Mission Control UI, including alert management and incident details. |
| Test | `ab143ce`, `7dc4a66`, `9a528d6`, `3a4d296`, `e74ba91` | Added deterministic API regressions, MCP schema and stdio checks, managed PostgreSQL URL tests, and health-route coverage. Investigated Alembic import shadowing and verified that the installed package resolves and migrations run in the API suite. Fixed `test_cron_requires_secret_and_reports_batch_transitions` by making the failing monitor explicitly due first so the mocked 502 opens the intended incident and the recovery probe resolves it. |
| Review | `ab143ce`, `7dc4a66`, `3a4d296`, `e74ba91` | Hardened probe destinations and redirects, authentication, API boundaries, and session handling. Reviewed Aiven SSL/TLS URL normalization and SQLAlchemy async pooling. The application sets `pool_pre_ping=True` and the PostgreSQL engine has an effective `pool_size=5`. |
| Document | `9332f75`, `ab143ce`, `e710463`, `7dc4a66`, `9a528d6`, `a0060f3`, `3a4d296` | Recorded the architecture and review fixes, local and release setup, nested engineering guidance, the incident-triage skill, Codex MCP registration, and managed PostgreSQL and hosting configuration. |
| Ship | `e710463`, `3a4d296`, `0117637`, `e74ba91`, `b4873e6`, `ae38216` | Packaged the API container and configured EAS preview APK and production AAB profiles. Deployed the API to SnapDeploy and Expo Web to Cloudflare Workers Static Assets. Added root `GET /health` and `GET /` alongside `/api/v1/health` for readiness and the Wake API flow. Replaced the `_redirects` SPA rewrite after the reported Cloudflare `100324` infinite-loop rejection with `assets.not_found_handling: "single-page-application"` in `mobile/wrangler.jsonc`. Verified live routing, container wake, and the `CORS_ORIGINS` behavior for the deployed web origin. |
| Automate | `e710463`, `9a528d6`, `3a4d296` | GitHub Actions runs API, MCP, and mobile jobs on pushes and pull requests to `main`. CI applies Alembic to fresh PostgreSQL 18, runs pytest and Ruff for API and MCP, and runs TypeScript and the Expo Web export for mobile. A separate workflow runs every 30 minutes or by manual dispatch, uses a secret to call `POST /api/v1/cron/run-due`, prevents concurrent runs, and fails on responses other than HTTP 200 when configured. |

## Model & Reasoning-Effort Discipline

The earlier evidence log identified Codex (GPT-6) and recorded reasoning effort as unavailable. Git history provides no per-task model or effort telemetry. The effort breakdown below describes the work by complexity, with exact historical session settings unverified.

- **Higher effort** went into architecture and transaction boundaries, async PostgreSQL URL normalization and connection pooling, and diagnosing incident state across failure and recovery, including the scheduled batch ordering regression.
- **Medium effort** covered focused regression scaffolding, workflow and deployment configuration, and verification of SPA routing, health routes, and CORS.
- **Low effort** covered routine documentation updates and recording command output and commit references.

## Codex Capabilities & Guardrails Used

- The [root AGENTS.md](AGENTS.md) defines monorepo boundaries, linear Alembic history, secret handling, public-only probe destinations, and deterministic tests. [The API guide](api/AGENTS.md) adds send-time DNS validation, address pinning, redirect restrictions, and the exact in-process Chaos Lab exception. [The mobile guide](mobile/AGENTS.md) covers versioned Expo docs, Expo Router, cross-platform UI, public status routing, and client verification commands.
- The [incident-triage skill](.agents/skills/incident-triage/SKILL.md) uses the opening and latest failing runs to compare expected and observed status and JSON Pointer differences. It calls for a mocked failing regression before a repair and a recovery check that confirms the original incident resolves.
- The [MCP integration](mcp_server/README.md) connects Codex to the owner-scoped API using a bearer token supplied through the environment. It exposes `list_open_incidents`, `get_incident_contract_diff`, `generate_repro_test`, and `trigger_verification_probe`. The live verification probe can change incident state. `set_chaos_mode` is reserved for demos. Local tests use mocked API calls and exercise stdio discovery.
- Review fixes in `ab143ce` cover unsafe URL separators and DNS changes, malformed redirect locations, bounded drift diagnostics, recovery timestamps, cross-user isolation, JWT and cron secret validation, auth throttling, request limits, no-store responses, and CORS on error responses. Client fixes cover contract validation, session expiry and HTTP 401 handling, origin-scoped sessions, browser-tab synchronization, and Android SecureStore. Later Chaos Lab hardening in `3a4d296` kept the checkout inside the app while restricting the exception to the fixed checkout request.
- During the Alembic import-shadowing follow-up, running Python from `api/` with project dependencies installed resolved `alembic` to site-packages. `python -m alembic heads` reported the single head `0003`, and the migration-backed API tests passed. The Git history does not identify a separate import-shadowing fix SHA. `3a4d296` is the tracked change that made the API and Alembic share the managed PostgreSQL URL normalizer.

## Live Production & Verification Summary

### Production checks on 2026-12-18

| Surface | URL | Observed result |
| --- | --- | --- |
| Live Web App | [Cloudflare Workers Static Assets](https://pulseguard.pulseguard-dca.workers.dev) | HTTP 200 HTML for `/` and direct navigation to `/login`. |
| Live API Docs | [SnapDeploy Swagger UI](https://pulseguard-api-8b443.containers.snapdeploy.app/docs) | HTTP 200 HTML after wake. |
| Live API Health | [SnapDeploy root health](https://pulseguard-api-8b443.containers.snapdeploy.app/health) | HTTP 200 JSON with `{"status":"ok"}` after wake. |
| Versioned API health and service root | [Versioned health](https://pulseguard-api-8b443.containers.snapdeploy.app/api/v1/health) and [API root](https://pulseguard-api-8b443.containers.snapdeploy.app/) | Both returned HTTP 200 JSON after wake. The root response identifies PulseGuard and points to health and docs. |

- **SnapDeploy wake and readiness.** The sleeping container first returned HTTP 503 with `X-Wake-Page: true`. SnapDeploy's public Wake API returned HTTP 200, and polling `GET /health` reached HTTP 200. The two health routes report application availability without querying PostgreSQL. [Health route tests](api/tests/test_health.py)
- **Production CORS.** Requests with the Cloudflare Workers origin returned `Access-Control-Allow-Origin: https://pulseguard.pulseguard-dca.workers.dev`. An `OPTIONS` preflight to `/api/v1/health` for `GET` with the `Authorization` request header returned HTTP 200, echoed the same origin, and allowed the header. This verifies the effective production allowlist for the deployed web app. [API CORS configuration](api/app/main.py)
- **Aiven PostgreSQL.** The API and Alembic normalize `postgres://` and `postgresql://` to `postgresql+asyncpg` and translate `sslmode=require` to asyncpg's `ssl=require`. A local engine inspection confirmed an `AsyncAdaptedQueuePool` with pre-ping enabled and the SQLAlchemy default size of five, without opening a database connection. Alembic uses `NullPool` for standalone migrations. [URL normalizer](api/app/core/config.py) · [Alembic environment](api/alembic/env.py)
- **Cloudflare SPA routing.** `3a4d296` introduced the catch-all `_redirects` rewrite and `ae38216` removed it and configured Wrangler to serve the Expo export from `dist` in SPA mode. The reported `100324` validator response is deployment history supplied for this update. The committed replacement and its live navigation behavior were verified. [Wrangler configuration](mobile/wrangler.jsonc) · [Cloudflare SPA routing](https://developers.cloudflare.com/workers/static-assets/routing/single-page-application/)

### Local verification on 2026-12-18

| Area | Tests | Lint and build |
| --- | --- | --- |
| `api/` | `pytest -q -p no:cacheprovider` reported **161 passed**. The suite covers contract comparison, probe safety and recovery, API routes, alerts, Chaos Lab, public status, AI triage, configuration, and health. | `ruff check --no-cache .` passed with **0 violations**. `python -m alembic heads` reported `0003`. |
| `mcp_server/` | `pytest -q -p no:cacheprovider` reported **14 passed**. | `ruff check --no-cache .` passed with **0 violations**. |
| `mobile/` | **0 automated tests run**. The package and CI workflow define no mobile test command. | Expo lint passed with **0 errors and 0 warnings** with `--max-warnings 0`. `tsc --noEmit` passed with **0 errors**. The offline Expo Web export succeeded and emitted **13 JavaScript bundles**. |

Local pytest used installed project environments, mocked upstream requests, and applied migrations to an in-memory test database. The production checks covered public HTTP endpoints and CORS. Signed Android artifacts, the live PostgreSQL connection, and hosted workflow execution were outside this verification. [CI workflow](.github/workflows/ci.yml) · [Scheduled probes](.github/workflows/cron-probe.yml) · [EAS build profiles](mobile/eas.json)
