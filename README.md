# PulseGuard

PulseGuard monitors public HTTP APIs for outages and breaking response changes. An endpoint can return `200 OK` while dropping a required field, changing its type, or returning an unexpected `null`. PulseGuard checks the expected status and JSON contract, records latency and drift, and tracks each incident through recovery.

- **Live demo** · `<live-demo-url>`
- **Android APK** · `<github-release-apk-url>`

The demo sign-in creates an isolated workspace with two sample monitors. After signing in, select **Run Check** to see a result and any contract differences.

## Architecture

```mermaid
flowchart LR
    Client["Expo Web and Android"] -->|"HTTPS with bearer token"| API["FastAPI v1"]
    Scheduler["External scheduler"] -->|"POST run-due with cron secret"| API
    API --> Runner["Async HTTP probe and contract diff"]
    Runner -->|"GET over validated public IP"| Target["Monitored API"]
    API <-->|"Async SQLAlchemy"| DB["PostgreSQL"]
    Migration["Alembic"] --> DB
```

PostgreSQL stores user-owned monitors, check runs, and incidents. The probe runner validates outbound destinations, records contract differences as JSON Pointers, and resolves an open incident on the first passing check. [Architecture and API reference](docs/ARCHITECTURE.md)

## Run locally

Use Python 3.12, Node.js 22, and PostgreSQL. Create a local database named `pulseguard` and a database user with permission to apply its migrations.

### API

From the repository root in PowerShell, replace `USER` and `PASSWORD` with your local PostgreSQL credentials. URL-encode special characters in the connection URL.

```powershell
cd api
py -3.12 -m venv .venv
$python = '.\.venv\Scripts\python.exe'
& $python -m pip install '.[test]'
$env:DATABASE_URL = 'postgresql+asyncpg://USER:PASSWORD@127.0.0.1:5432/pulseguard'
$env:JWT_SECRET = & $python -c 'import secrets; print(secrets.token_hex(32))'
$env:CRON_SECRET = & $python -c 'import secrets; print(secrets.token_hex(32))'
$env:CORS_ORIGINS = 'http://localhost:8081,http://127.0.0.1:8081'
& $python -m alembic upgrade head
& $python -m uvicorn app.main:app --reload --port 8000
```

The API serves OpenAPI documentation at `http://localhost:8000/docs`. On macOS or Linux, use `python3.12 -m venv .venv`, `.venv/bin/python`, and shell `export` commands for the same variables.

### Expo client

In a separate terminal, open `mobile/` and create `.env.local` from [the example](mobile/.env.example). Its default `EXPO_PUBLIC_API_URL=http://localhost:8000` works with the local web client. Use a reachable HTTPS API origin for Android release builds. Set the API's `CORS_ORIGINS` to match the web origin printed by Expo if its port differs from `8081`.

```sh
npm ci
npx expo start --web
```

### Verification

Run the API commands from `api/` with the virtual environment active. The PostgreSQL migration command uses the database configured in `DATABASE_URL`. The pytest suite uses isolated fixtures and mocked outbound probes.

```sh
ruff check .
alembic upgrade head
pytest -v
```

Run the client commands from `mobile/`. The static web export is written to `mobile/dist/`.

```sh
npx tsc --noEmit
npx expo export --platform web
```

The [CI workflow](.github/workflows/ci.yml) runs these checks in parallel on pushes and pull requests to `main`, with a fresh PostgreSQL service for the migration step. [Lifecycle evidence](CODEX_EVIDENCE.md)

## Deploy

### API container

Build from the repository root using `docker build -t pulseguard-api ./api`. Supply `DATABASE_URL`, `JWT_SECRET`, `CRON_SECRET`, and `CORS_ORIGINS` at runtime through the provider's variables and secret store. Use independent, randomly generated secrets of at least 32 bytes. Set `CORS_ORIGINS` to the deployed web origin, and set `PUBLIC_BASE_URL` to the deployed API origin for Chaos Lab links. The checkout probe runs in-process regardless of `PORT`. Managed PostgreSQL URLs using `postgres://` or `postgresql://` and `?sslmode=require` are accepted by both the API and Alembic. The container applies Alembic migrations before starting Uvicorn. Start one instance for the initial migration before scaling replicas.

| Host | Settings |
| --- | --- |
| Northflank | Use `api/` as the build context and its Dockerfile. Set `PORT=8000` and expose HTTP on container port `8000`. [Northflank port configuration](https://northflank.com/docs/v1/application/network/configure-ports) |
| Hugging Face Docker Spaces | Put the contents of `api/` at the Space repository root. Set `sdk: docker` and `app_port: 7860` in the Space's README metadata, set `PORT=7860` in its settings, and connect an external PostgreSQL database. [Docker Spaces setup](https://huggingface.co/docs/hub/spaces-sdks-docker) |

Set the GitHub Actions repository secrets `API_BASE_URL` and `CRON_SECRET` to enable the scheduled workflow. It sends `POST /api/v1/cron/run-due` every 30 minutes and also supports manual runs.

### Expo Web

Set `EXPO_PUBLIC_API_URL` to the deployed HTTPS API origin before exporting. Use `mobile/` as the Vercel project root and `dist` as the output directory, or publish `mobile/dist/` on Cloudflare Pages. The checked-in Vercel rewrite and exported Cloudflare `_redirects` serve deep routes such as `/endpoint/<id>` and `/status/<slug>`. Deploy the exported files together. [Expo Web output targets](https://docs.expo.dev/guides/publishing-websites/#output-targets)

### Android releases

Link `mobile/` to the project's Expo account with EAS. Configure `EXPO_PUBLIC_API_URL` in the EAS `preview` and `production` environments and supply the project's Android signing credentials when EAS prompts. Run these commands from `mobile/`.

```sh
npx eas-cli@latest build --platform android --profile preview
npx eas-cli@latest build --platform android --profile production
```

Attach the signed `preview` APK to a GitHub Release. Upload the signed `production` AAB to Google Play Console. The [EAS profiles](mobile/eas.json) use remote signing credentials and increment the production Android version code through EAS. [Expo Android build formats](https://docs.expo.dev/build-reference/apk/), [Google Play submission](https://docs.expo.dev/submit/android/)

## Screenshots

Captured from Expo Web using the local demo workspace and mocked upstream responses.

![PulseGuard dashboard in a desktop browser with two demo monitors](docs/screenshots/dashboard-web.png)

![PulseGuard dashboard at a narrow viewport showing a contract drift result](docs/screenshots/dashboard-narrow.png)
