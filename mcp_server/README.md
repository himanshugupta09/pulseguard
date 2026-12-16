# PulseGuard MCP server

Run the server on the machine running Codex. The server calls the owner-scoped REST API with a PulseGuard bearer token. Python 3.12 and the pinned official `mcp==2.3.0` SDK are the tested setup. The entry point uses `MCPServer` on v2 and imports `FastMCP` only when an existing installation reports v1.

## Install and configure

From the repository root in PowerShell, install into a dedicated environment and set the API v1 base. Replace the example host. Enter the `access_token` returned by `POST /api/v1/auth/login` or `POST /api/v1/auth/demo` at the prompt. The server supplies the bearer prefix.

```powershell
py -3.12 -m venv .\mcp_server\.venv
.\mcp_server\.venv\Scripts\python.exe -m pip install -r .\mcp_server\requirements.txt
$env:PULSEGUARD_API_URL = "https://your-pulseguard-host.example/api/v1"
$env:PULSEGUARD_API_TOKEN = [System.Net.NetworkCredential]::new("", (Read-Host "PulseGuard token" -AsSecureString)).Password
```

Use HTTPS for production. Loopback development servers can use HTTP. Launch Codex from the shell that holds the variables. When the short-lived access token expires, refresh the variable and restart the server.

## Register stdio

Run this command from the repository root. The resolved paths allow Codex to launch the server from other working directories.

```powershell
codex mcp add pulseguard -- (Resolve-Path .\mcp_server\.venv\Scripts\python.exe).Path (Resolve-Path .\mcp_server\server.py).Path
```

In `~/.codex/config.toml`, add the `env_vars` line under the generated `[mcp_servers.pulseguard]` table so Codex forwards both variables. For a manual setup, the complete entry below assumes a checkout at `C:\work\pulseguard`. Adjust both paths to your checkout. [Codex MCP configuration](https://developers.openai.com/codex/mcp/)

```toml
[mcp_servers.pulseguard]
command = 'C:\work\pulseguard\mcp_server\.venv\Scripts\python.exe'
args = ['C:\work\pulseguard\mcp_server\server.py']
env_vars = ["PULSEGUARD_API_URL", "PULSEGUARD_API_TOKEN"]
tool_timeout_sec = 90
```

Verify registration with `codex mcp get pulseguard`. The default transport reserves stdout for MCP protocol messages.

## Streamable HTTP

For a local HTTP setup, run the server in a shell with both variables set. The pinned SDK listens on `127.0.0.1:8000/mcp`. Use a separate port for a local PulseGuard API. Keep this listener private because every connected client uses the configured account.

```powershell
.\mcp_server\.venv\Scripts\python.exe .\mcp_server\server.py --http
```

Register the HTTP transport from another terminal when using this setup.

```powershell
codex mcp add pulseguard --url http://127.0.0.1:8000/mcp
```

The equivalent HTTP configuration uses a single table.

```toml
[mcp_servers.pulseguard]
url = "http://127.0.0.1:8000/mcp"
tool_timeout_sec = 90
```

## Investigate an incident

1. Call `list_open_incidents()` and select an incident UUID. The API omits endpoint query strings.
2. Call `get_incident_contract_diff(incident_id)` to inspect JSON Pointer paths, expected and observed types, truncation, and the diagnosis.
3. Use `generate_repro_test(incident_id)` for pytest and curl repros. Both use the API v1 base and token from the environment. Running either creates a live check and may change incident state. Use the [incident-triage skill](../.agents/skills/incident-triage/SKILL.md) for the mocked regression.
4. After a repair, call `trigger_verification_probe(endpoint_id)`. A passing check with `incident_transition` equal to `resolved` confirms automatic resolution.
5. For demos, `set_chaos_mode(mode)` changes the API worker's checkout response. Choose `healthy`, `schema_drift`, `latency_spike`, or `outage_502`. Restore `healthy` after the demo.

From `mcp_server/` with the environment active, run `python -m pip install pytest pytest-asyncio jsonschema ruff`, `ruff check .`, and `pytest -v`. The tests mock REST requests and exercise stdio tool discovery locally.
