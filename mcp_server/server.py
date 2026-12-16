"""PulseGuard tools for Codex. The API base and credentials come from the host."""

import argparse
import logging
import os
import sys
from importlib.metadata import version
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel

if version("mcp").split(".")[0] == "1":
    from mcp.server.fastmcp import FastMCP as MCPServer
else:
    from mcp.server import MCPServer

mcp = MCPServer("PulseGuard")
type Mode = Literal["healthy", "schema_drift", "latency_spike", "outage_502"]


class OpenIncident(BaseModel):
    id: UUID
    endpoint_id: UUID
    endpoint_url: str
    severity: Literal["P1", "P2", "P3"] | None
    ai_summary: str | None


class IncidentList(BaseModel):
    incidents: list[OpenIncident]


class Difference(BaseModel):
    path: str
    code: str
    expected: str | int | None = None
    actual: str | int | None = None


class Diagnosis(OpenIncident):
    client_impact: str | None
    codex_repair_prompt: str | None
    triage_provider: str | None
    differences: list[Difference]
    diff_truncated: bool
    error_code: str | None
    expected_status: int
    observed_status: int | None


class Reproduction(BaseModel):
    repro_pytest: str
    repro_curl: str


class Verification(BaseModel):
    id: UUID
    endpoint_id: UUID
    outcome: Literal["passed", "contract_failed", "probe_error"]
    incident_transition: Literal["opened", "resolved"] | None
    observed_status: int | None
    differences: list[Difference]
    diff_truncated: bool
    error_code: str | None


class ModeResult(BaseModel):
    mode: Mode


def _client() -> httpx.AsyncClient:
    token = os.getenv("PULSEGUARD_API_TOKEN", "").strip()
    try:
        url = httpx.URL(os.getenv("PULSEGUARD_API_URL", "").strip())
    except httpx.InvalidURL:
        raise ValueError("Invalid PULSEGUARD_API_URL") from None
    local = url.host in {"127.0.0.1", "::1", "localhost"}
    if (
        not url.host
        or url.userinfo
        or url.query
        or url.fragment
        or (url.scheme != "https" and not (local and url.scheme == "http"))
    ):
        raise ValueError(
            "Set PULSEGUARD_API_URL to an HTTPS API base or local development server"
        )
    if not token or not token.isascii() or not token.isprintable():
        raise ValueError("Set PULSEGUARD_API_TOKEN to a valid bearer token")
    base = str(url).rstrip("/")
    if not base.endswith("/api/v1"):
        base += "/api/v1"
    return httpx.AsyncClient(
        base_url=base + "/",
        headers={"Authorization": f"Bearer {token}"},
        timeout=60,
        follow_redirects=False,
        trust_env=False,
    )


async def _request(client: httpx.AsyncClient, method: str, path: str, **kwargs) -> dict:
    try:
        response = await client.request(method, path, **kwargs)
        response.raise_for_status()
        result = response.json()
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(
            f"PulseGuard returned HTTP {exc.response.status_code}"
        ) from None
    except (httpx.HTTPError, ValueError):
        raise RuntimeError("PulseGuard request failed") from None
    if not isinstance(result, dict):
        raise TypeError("Unexpected PulseGuard response")
    return result


@mcp.tool()
async def list_open_incidents() -> IncidentList:
    """List all open incidents for this account with severity, endpoint URL and summary."""
    incidents = []
    params = {"status": "open", "limit": 100}
    async with _client() as client:
        while True:
            page = await _request(client, "GET", "incidents", params=params)
            incidents.extend(
                OpenIncident.model_validate(item) for item in page["items"]
            )
            if not page.get("next_cursor"):
                break
            params["cursor"] = page["next_cursor"]
    return IncidentList(incidents=incidents)


@mcp.tool()
async def get_incident_contract_diff(incident_id: UUID) -> Diagnosis:
    """Read the latest failing check's JSON Pointer differences and incident diagnosis."""
    async with _client() as client:
        incident = await _request(client, "GET", f"incidents/{incident_id}")
        run_id = UUID(incident["last_failed_check_run_id"])
        run = await _request(client, "GET", f"checks/{run_id}")
    return Diagnosis.model_validate({**run, **incident})


@mcp.tool()
async def generate_repro_test(incident_id: UUID) -> Reproduction:
    """Get the pytest and curl repros. Running either starts a live check."""
    async with _client() as client:
        incident = await _request(client, "GET", f"incidents/{incident_id}")
        if not incident.get("repro_pytest") or not incident.get("repro_curl"):
            incident = await _request(
                client, "POST", f"incidents/{incident_id}/diagnose"
            )
    return Reproduction.model_validate(incident)


@mcp.tool()
async def trigger_verification_probe(endpoint_id: UUID) -> Verification:
    """Run a live probe. An incident_transition of resolved confirms automatic recovery."""
    async with _client() as client:
        result = await _request(client, "POST", f"endpoints/{endpoint_id}/check")
    return Verification.model_validate(result)


@mcp.tool()
async def set_chaos_mode(mode: Mode) -> ModeResult:
    """Change the shared Chaos Lab checkout mode for this API worker."""
    async with _client() as client:
        result = await _request(client, "POST", "chaos/mode", json={"mode": mode})
    return ModeResult.model_validate(result)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--http", action="store_true", help="Serve Streamable HTTP on loopback"
    )
    args = parser.parse_args()
    logging.basicConfig(stream=sys.stderr)
    if args.http:
        mcp.run(transport="streamable-http")
    else:
        mcp.run()


if __name__ == "__main__":
    main()
