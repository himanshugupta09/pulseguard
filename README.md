# PulseGuard — Catch silent HTTP 200 API contract breaks before your users do.

A checkout API can return `200 OK` while changing a price from a number to a string, dropping a currency field, or returning `null` where clients expect a SKU. A status-only check passes while the client breaks. PulseGuard probes the endpoint, compares its status and JSON body against the configured contract, shows the differences by JSON Pointer, and opens an incident. It records triage and alert deliveries, then automatically resolves the incident when a probe passes.

## Live production

| Surface | Link |
| --- | --- |
| Live Web App | [PulseGuard Mission Control](https://pulseguard.pulseguard-dca.workers.dev) |
| Interactive API Docs | [FastAPI Swagger UI](https://pulseguard-api-8b443.containers.snapdeploy.app/docs) |
| API Health Check | [SnapDeploy health](https://pulseguard-api-8b443.containers.snapdeploy.app/health) |
| Public Status Page | [Publish and open your page from Alerts](https://pulseguard.pulseguard-dca.workers.dev/alerts). Each demo account starts with public status disabled and no slug. |

> SnapDeploy’s free tier puts the API to sleep after inactivity. If the app can’t connect, open [`/health`](https://pulseguard-api-8b443.containers.snapdeploy.app/health) and wait for `200 OK` with `{"status":"ok"}`.\
> Reload the web app once the API is awake.

## 30-Second Judge Quickstart

1. Open the [live app](https://pulseguard.pulseguard-dca.workers.dev) and choose **Launch Live Demo (1 Click)**. Your workspace starts with Example website, GitHub REST API, and Chaos Lab checkout monitors.
2. In **Mission Control → Chaos Lab**, select **Silent Schema Drift (200 OK)**. The button changes the checkout response and runs a probe. The result shows a contract failure even though the checkout returns HTTP 200.
3. Go to **Incidents → Incident Commander** for the checkout incident. Inspect **Contract diff** for `/total_amount`, `/currency`, and `/items/0/sku`. Check the severity, provider, and client impact in **AI Incident Commander**, then scroll to the **Alert delivery log**. A fresh demo can show **No deliveries recorded** until an alert channel is configured. The deterministic diagnosis rates this drift P2. To see the P1 outage path, resolve the drift with **Healthy (200 OK)**, then select **502 Outage** in Chaos Lab.
4. Select **Healthy (200 OK)** in Chaos Lab after the failure you want to inspect. Confirm that the checkout incident appears under **Incidents → Resolved**.
5. In [Alerts](https://pulseguard.pulseguard-dca.workers.dev/alerts), enter an unused slug under **Public status page**, enable **Publish service health**, and choose **Save settings**. Open the generated link and refresh it after a check to see the latest status and uptime. Use the same page to compare a failing check with recovery.

## Key capabilities and architecture

- **Contract validation.** Set an expected status and JSON shape or infer a starting contract from a live response. Probes compare required keys, types, nullability, and array items. They validate public destinations, pin the connection to a validated address, and disable redirects.
- **Chaos Lab.** A built-in checkout can simulate a healthy response, silent schema drift, latency, or an HTTP 502 outage. The app runs the checkout probe in-process.
- **AI Incident Commander.** Triage tries Gemini, then Groq, then a deterministic diagnosis if the hosted providers are unavailable or unconfigured. The incident view shows the provider, client impact, repro snippets, and a Codex repair brief.
- **Scheduled probes.** GitHub Actions posts to `/api/v1/cron/run-due` every 30 minutes and supports manual dispatch. It skips when either required secret is missing and fails on any non-200 response, including a SnapDeploy cold-start `503`. The workflow has no retry step.
- **Alerts and public status.** Configured channels can notify on incident open and automatic recovery. Opt-in public pages show endpoint names, status, uptime, and recent check history without requiring sign-in.
- **Codex MCP.** Inspect owner-scoped incidents and JSON differences, build a mocked regression, repair the producer, and verify recovery with an authorized probe.

```mermaid
flowchart LR
    Browser["Browser"] --> Web["Cloudflare Workers Static Assets<br/>Expo Web"]
    Browser -->|"HTTPS API requests"| API["SnapDeploy<br/>FastAPI Docker container"]
    Actions["GitHub Actions"] -->|"POST run-due with cron secret"| API
    Codex["Codex CLI"] -->|"stdio"| MCP["PulseGuard MCP server"]
    MCP -->|"HTTPS with owner token"| API
    API <-->|"Async SQLAlchemy over TLS"| DB["Aiven PostgreSQL"]
    API -->|"Guarded HTTP probes"| Targets["Monitored public APIs"]
    API -->|"Triage and notifications"| Providers["AI and alert providers"]
```

The API stores monitor definitions, check history, incident state, and alert delivery records in PostgreSQL. Alembic applies schema changes. `GET /health` and `GET /api/v1/health` report application availability without querying the database. `GET /` returns service information and links to health and docs. [Architecture and API reference](docs/ARCHITECTURE.md)

## Tech stack and repository structure

| Path | Contents |
| --- | --- |
| [`api/`](api/) | Python 3.12, FastAPI, Pydantic v2, async SQLAlchemy 2.0, asyncpg, httpx, and Alembic. `app/` holds routes and services, `alembic/` holds migrations, and `tests/` holds the pytest suite. |
| [`mobile/`](mobile/) | TypeScript, Expo SDK 58, Expo Router, React Native, and React Native Web. `app/` holds routes, `src/` holds shared components and client logic, and `eas.json` defines Android APK and AAB build profiles. |
| [`mcp_server/`](mcp_server/) | Python stdio MCP bridge in `server.py`, dependencies pinned or constrained in `requirements.txt`, and a pytest suite for tools and transport. |
| [`.github/workflows/`](.github/workflows/) | CI and the scheduled probe workflow. |
| [`.agents/skills/`](.agents/skills/) | The repository’s [incident-triage skill](.agents/skills/incident-triage/SKILL.md). |
| [`docs/`](docs/) | Architecture and local demo screenshots. |

## Local development setup

Use Python 3.12, Node.js 22, and PostgreSQL. The example below starts PostgreSQL 18 with Docker. Its credentials are for local development.

### PostgreSQL

Run once from the repository root. Wait until `pg_isready` reports that connections are accepted before applying migrations.

```sh
docker network create pulseguard-local
docker run -d --name pulseguard-postgres --network pulseguard-local -p 127.0.0.1:5432:5432 -e POSTGRES_USER=pulseguard -e POSTGRES_PASSWORD=pulseguard -e POSTGRES_DB=pulseguard postgres:18
docker exec pulseguard-postgres pg_isready -h 127.0.0.1 -U pulseguard -d pulseguard
```

### API — PowerShell

From the repository root. The commands create a local `.env` outside the checkout and explicitly load it for both Alembic and Uvicorn.

```powershell
$apiEnvDir = Join-Path $env:LOCALAPPDATA 'PulseGuard'
New-Item -ItemType Directory -Path $apiEnvDir -Force | Out-Null
$apiEnv = Join-Path $apiEnvDir '.env'

Set-Location api
py -3.12 -m venv .venv
$python = '.\.venv\Scripts\python.exe'
& $python -m pip install '.[test]' 'python-dotenv[cli]'
$jwt = & $python -c 'import secrets; print(secrets.token_hex(32))'
$cron = & $python -c 'import secrets; print(secrets.token_hex(32))'
@(
  'DATABASE_URL=postgresql+asyncpg://pulseguard:pulseguard@127.0.0.1:5432/pulseguard'
  'PUBLIC_BASE_URL=http://127.0.0.1:8000'
  'CORS_ORIGINS=http://localhost:8081,http://127.0.0.1:8081'
  "JWT_SECRET=$jwt"
  "CRON_SECRET=$cron"
) | Set-Content -LiteralPath $apiEnv -Encoding ascii

.\.venv\Scripts\dotenv.exe -f $apiEnv run -- $python -m alembic upgrade head
& $python -m uvicorn app.main:app --reload --port 8000 --env-file $apiEnv
```

### API — Bash

From the repository root.

```bash
api_env_dir="$HOME/.config/pulseguard"
mkdir -p "$api_env_dir"
api_env="$api_env_dir/.env"

cd api
python3.12 -m venv .venv
.venv/bin/python -m pip install '.[test]' 'python-dotenv[cli]'
(
  umask 077
  cat > "$api_env" <<EOF
DATABASE_URL=postgresql+asyncpg://pulseguard:pulseguard@127.0.0.1:5432/pulseguard
PUBLIC_BASE_URL=http://127.0.0.1:8000
CORS_ORIGINS=http://localhost:8081,http://127.0.0.1:8081
JWT_SECRET=$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')
CRON_SECRET=$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')
EOF
)

.venv/bin/dotenv -f "$api_env" run -- .venv/bin/python -m alembic upgrade head
.venv/bin/python -m uvicorn app.main:app --reload --port 8000 --env-file "$api_env"
```

Local Swagger UI is at [`http://localhost:8000/docs`](http://localhost:8000/docs).

### Expo Web — PowerShell and Bash

In a second terminal, start from the repository root. Use the URL printed by Expo. If its origin changes, update `CORS_ORIGINS` and restart the API.

**PowerShell**

```powershell
Set-Location mobile
npm ci
$env:EXPO_PUBLIC_API_URL = 'http://localhost:8000'
npx expo start --web
```

**Bash**

```bash
cd mobile
npm ci
export EXPO_PUBLIC_API_URL=http://localhost:8000
npx expo start --web
```

For persistent local client settings, Expo reads `mobile/.env.local`. See the [checked-in example](mobile/.env.example).

### Docker production parity

Stop the local Uvicorn process before starting the container on port 8000. From the repository root, build the same image used for the API deployment.

```sh
docker build -t pulseguard-api ./api
```

Run it using the PostgreSQL container and `.env` from the previous steps. The command overrides the database host with the name on the Docker network.

**PowerShell**

```powershell
$apiEnv = Join-Path $env:LOCALAPPDATA 'PulseGuard/.env'
docker run --rm --name pulseguard-api-local --network pulseguard-local --env-file "$apiEnv" -e DATABASE_URL=postgresql+asyncpg://pulseguard:pulseguard@pulseguard-postgres:5432/pulseguard -p 127.0.0.1:8000:8000 pulseguard-api
```

**Bash**

```bash
docker run --rm --name pulseguard-api-local --network pulseguard-local --env-file "$HOME/.config/pulseguard/.env" -e DATABASE_URL=postgresql+asyncpg://pulseguard:pulseguard@pulseguard-postgres:5432/pulseguard -p 127.0.0.1:8000:8000 pulseguard-api
```

The [Dockerfile](api/Dockerfile) starts as UID 1000, runs `alembic upgrade head`, and then starts Uvicorn on `0.0.0.0` using `PORT` or `8000`.

### Production deployment

- **SnapDeploy.** Use `api/` as the Docker build context. Set the runtime variables below through the host’s environment and secret configuration, use the Aiven PostgreSQL URL with `sslmode=require`, and point HTTP readiness at `/health`. Set `PUBLIC_BASE_URL` to the SnapDeploy origin and `CORS_ORIGINS` to the Cloudflare Workers origin.
- **Cloudflare Workers Static Assets.** From `mobile/`, export with the production HTTPS API origin, then deploy `dist/` with the [checked-in Wrangler config](mobile/wrangler.jsonc). Its `assets.not_found_handling` is set to `single-page-application` so direct navigation to a route can load the Expo app. [Cloudflare SPA routing](https://developers.cloudflare.com/workers/static-assets/routing/single-page-application/)

After authenticating Wrangler to the Cloudflare account that owns the Worker, run from `mobile/` in a Bash shell with Node.js 22.

```bash
npm ci
EXPO_PUBLIC_API_URL=https://pulseguard-api-8b443.containers.snapdeploy.app npx expo export --platform web
npx wrangler deploy
```

## Connecting Codex CLI via PulseGuard MCP

Install Codex CLI and run the commands from the repository root after the API is awake. The MCP package uses `requirements.txt` and runs `mcp_server/server.py` over stdio. The demo POST creates a separate demo workspace and returns a token valid for 15 minutes. To inspect an existing incident, use a token for the workspace that owns it.

**PowerShell**

```powershell
py -3.12 -m venv .\mcp_server\.venv
.\mcp_server\.venv\Scripts\python.exe -m pip install -r .\mcp_server\requirements.txt
$env:PULSEGUARD_API_URL = 'https://pulseguard-api-8b443.containers.snapdeploy.app/api/v1'
$env:PULSEGUARD_API_TOKEN = (Invoke-RestMethod -Method Post -Uri "$env:PULSEGUARD_API_URL/auth/demo" -ErrorAction Stop).access_token
codex mcp add pulseguard -- (Resolve-Path .\mcp_server\.venv\Scripts\python.exe).Path (Resolve-Path .\mcp_server\server.py).Path
```

**Bash**

```bash
python3.12 -m venv mcp_server/.venv
mcp_server/.venv/bin/python -m pip install -r mcp_server/requirements.txt
export PULSEGUARD_API_URL=https://pulseguard-api-8b443.containers.snapdeploy.app/api/v1
PULSEGUARD_API_TOKEN="$(mcp_server/.venv/bin/python -c 'import json, os, urllib.request; request = urllib.request.Request(os.environ["PULSEGUARD_API_URL"] + "/auth/demo", method="POST"); print(json.load(urllib.request.urlopen(request, timeout=20))["access_token"])')"
export PULSEGUARD_API_TOKEN
codex mcp add pulseguard -- "$PWD/mcp_server/.venv/bin/python" "$PWD/mcp_server/server.py"
```

In `~/.codex/config.toml`, add these lines under the generated `[mcp_servers.pulseguard]` table. This forwards the token from the shell without storing its value in the configuration. [Codex MCP configuration](https://developers.openai.com/codex/mcp/)

```toml
env_vars = ["PULSEGUARD_API_URL", "PULSEGUARD_API_TOKEN"]
tool_timeout_sec = 90
```

Run `codex mcp get pulseguard`, then launch `codex` from the same shell. When the token expires, obtain a fresh token for the workspace you want to inspect and relaunch Codex. See the [MCP server guide](mcp_server/README.md) for direct startup and Streamable HTTP.

> Use PulseGuard MCP to list open incidents and inspect the checkout incident’s contract diff. Follow the incident-triage skill. Add a mocked pytest regression for the reported drift, repair the response producer, and rerun the regression. If the patched API is deployed and I’ve authorized a live check, run the verification probe and report its outcome and incident transition.

## Environment variables reference

### Backend — `api/`

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | PostgreSQL URL for the API and Alembic. Managed `postgres://` and `postgresql://` URLs are normalized to asyncpg, and `sslmode=require` maps to `ssl=require`. |
| `JWT_SECRET` | JWT signing key. Use a randomly generated value of at least 32 bytes. |
| `CRON_SECRET` | Independent secret of at least 32 bytes for `X-Cron-Secret`. It must differ from `JWT_SECRET`. |
| `CORS_ORIGINS` | Comma-separated HTTP(S) browser origins. Production uses `https://pulseguard.pulseguard-dca.workers.dev`. |
| `PUBLIC_BASE_URL` | HTTP(S) origin for the Chaos Lab checkout URL. Production uses `https://pulseguard-api-8b443.containers.snapdeploy.app`. Defaults to `http://127.0.0.1:8000`. |
| `GEMINI_API_KEY` | Optional key for Gemini, the first hosted triage provider. |
| `GROQ_API_KEY` | Optional key for Groq, the second hosted triage provider. |
| `PORT` | Port used by the Docker entrypoint, default `8000`. |

### Frontend — `mobile/`

| Variable | Purpose |
| --- | --- |
| `EXPO_PUBLIC_API_URL` | Public API origin bundled by Expo. Defaults to `http://localhost:8000`. For production, set it to `https://pulseguard-api-8b443.containers.snapdeploy.app` before exporting. The client builds its API base with `/api/v1`. |
| `NODE_VERSION=22` | Build-host setting if the host supports this convention. The app itself does not read this variable. GitHub Actions selects Node 22 with `actions/setup-node`. |
| `EXPO_OFFLINE=1` | Environment setting used by the CI Web export step. |

### GitHub Actions secrets

| Secret | Purpose |
| --- | --- |
| `API_BASE_URL` | API origin for scheduled probes. Use `https://pulseguard-api-8b443.containers.snapdeploy.app`. The workflow appends `/api/v1/cron/run-due`. |
| `CRON_SECRET` | Same value as the API’s `CRON_SECRET`. The workflow sends it in `X-Cron-Secret`. |

## Verification and Codex evidence

[CI](.github/workflows/ci.yml) runs three jobs on pushes and pull requests to `main`. Run each block from its named directory. Use separate Python 3.12 environments for API and MCP. The API migration step in CI uses a fresh PostgreSQL 18 database. For a local run, set `DATABASE_URL` or run the migration through the local `.env` command above.

**API — `api/`**

```sh
python -m pip install '.[test]'
ruff check .
alembic upgrade head
pytest -v
```

**MCP — `mcp_server/`**

```sh
python -m pip install -r requirements.txt pytest pytest-asyncio jsonschema ruff
ruff check .
pytest -v
```

**Mobile — `mobile/`**

```sh
npm ci
npx tsc --noEmit
EXPO_OFFLINE=1 npx expo export --platform web
```

In PowerShell, set `$env:EXPO_OFFLINE = '1'` before running the export. Mobile also provides `npm run lint` as a local check. The pytest suites use mocked upstream requests.

See [Codex Evidence](CODEX_EVIDENCE.md) for the commit-backed lifecycle, security review, test counts, and production verification. The separate [scheduled probe workflow](.github/workflows/cron-probe.yml) defines the cadence and HTTP handling.
