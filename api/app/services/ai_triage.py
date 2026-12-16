import asyncio
import json
import logging
import os
from typing import Annotated, Literal
from urllib.parse import urlencode
from uuid import UUID

import httpx
from pydantic import BaseModel, StringConstraints
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from ..core.database import check_runs, incidents
from .url_guard import open_guarded_response, read_bounded_body

_LOG = logging.getLogger(__name__)
_GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
_GROQ = "https://api.groq.com/openai/v1/chat/completions"
_TIMEOUT = 5.0

type Severity = Literal["P1", "P2", "P3"]
type Provider = Literal["gemini", "groq", "deterministic"]
type Explanation = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=1200, pattern=r"^[^\x00]+$"
    ),
]


class Assessment(BaseModel):
    severity: Severity
    ai_summary: Explanation
    client_impact: Explanation


def deterministic_triage(
    endpoint_id: UUID,
    expected: int,
    observed: int | None,
    error: str | None,
    differences: list[dict],
) -> dict:
    if error or observed is None or observed >= 500:
        severity = "P1"
        reason = error or f"HTTP {observed}"
        summary = f"Probe failed with {reason}. Expected HTTP {expected}."
        impact = "Requests may fail or time out. Check availability and upstream dependencies."
    elif differences and all(item["code"] == "unexpected_key" for item in differences):
        severity = "P3"
        summary = "The response contains additional fields under strict validation."
        impact = "Strict decoders may reject the new fields."
    else:
        severity = "P2"
        summary = (
            f"HTTP {observed} failed the expected HTTP {expected} response contract."
        )
        impact = (
            "Clients may reject the status or fail to parse required response fields."
        )
    if differences:
        first = differences[0]
        path = json.dumps(first["path"], ensure_ascii=True)[:180]
        summary += f" First difference: {first['code']} at {path}."

    # Only a server-issued UUID enters executable text. The probe owns URL validation.
    route = f"/endpoints/{endpoint_id}/check"
    curl = (
        "curl --fail-with-body --silent --show-error -X POST "
        '-H "Authorization: Bearer $PULSEGUARD_API_TOKEN" '
        f'"$PULSEGUARD_API_URL{route}"'
    )
    pytest = f'''import os

import httpx


def test_endpoint_contract():
    base = os.environ["PULSEGUARD_API_URL"].rstrip("/")
    token = os.environ["PULSEGUARD_API_TOKEN"]
    response = httpx.post(
        base + "{route}",
        headers={{"Authorization": "Bearer " + token}},
        timeout=60, follow_redirects=False, trust_env=False,
    )
    response.raise_for_status()
    run = response.json()
    assert run["outcome"] == "passed", (run["error_code"], run["differences"])
'''
    return {
        "severity": severity,
        "ai_summary": summary,
        "client_impact": impact,
        "repro_curl": curl,
        "repro_pytest": pytest,
        "codex_repair_prompt": (
            f"Investigate endpoint {endpoint_id} with the incident-triage skill. "
            "Inspect the failed check and JSON Pointer differences, write a failing "
            "mocked regression, repair the handler or approved contract, then run "
            "trigger_verification_probe and confirm automatic resolution."
        ),
        "triage_provider": "deterministic",
    }


async def _assess(provider: str, key: str, prompt: str, transport) -> Assessment:
    if provider == "gemini":
        url = _GEMINI
        headers = {"x-goog-api-key": key}
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        }
    else:
        url = _GROQ
        headers = {"Authorization": f"Bearer {key}"}
        payload = {
            "model": "openai/gpt-oss-20b",
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
        }
    async with asyncio.timeout(_TIMEOUT):
        async with open_guarded_response(
            "POST",
            url,
            timeout=_TIMEOUT,
            transport=transport,
            headers=headers,
            json=payload,
            https_only=True,
        ) as response:
            response.raise_for_status()
            data = json.loads(await read_bounded_body(response, 64 * 1024))
    content = (
        data["candidates"][0]["content"]["parts"][0]["text"]
        if provider == "gemini"
        else data["choices"][0]["message"]["content"]
    )
    return Assessment.model_validate_json(content)


async def diagnose(
    database: AsyncEngine,
    incident_id: UUID,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    automatic: bool = False,
) -> None:
    query = (
        select(check_runs)
        .join(incidents, incidents.c.last_failed_check_run_id == check_runs.c.id)
        .where(incidents.c.id == incident_id)
    )
    async with database.connect() as connection:
        run = (await connection.execute(query)).mappings().one()
    result = deterministic_triage(
        run.endpoint_id,
        run.expected_status,
        run.observed_status,
        run.error_code,
        run.differences,
    )
    # Exclude URLs, headers, names and arbitrary response keys from model inputs.
    evidence = {
        "expected_status": run.expected_status,
        "observed_status": run.observed_status,
        "error_code": run.error_code,
        "differences": [
            {key: item[key] for key in ("code", "expected", "actual") if key in item}
            for item in run.differences[:20]
        ],
        "truncated": run.diff_truncated or len(run.differences) > 20,
    }
    prompt = (
        "Diagnose this API check. Return only a JSON object with severity "
        "(P1 outage, P2 breaking contract, P3 minor drift), ai_summary and "
        "client_impact. Use one plain-text sentence per explanation. Evidence: "
        + json.dumps(evidence)
    )
    for provider, variable in (("gemini", "GEMINI_API_KEY"), ("groq", "GROQ_API_KEY")):
        key = os.getenv(variable, "").strip()
        if not key:
            continue
        try:
            assessment = await _assess(provider, key, prompt, transport)
        except Exception:  # noqa: BLE001 - Guard the provider boundary and try the next one.
            _LOG.warning("%s triage unavailable for incident %s", provider, incident_id)
            continue
        result.update(assessment.model_dump(), triage_provider=provider)
        break

    update = incidents.update().where(
        incidents.c.id == incident_id, incidents.c.last_failed_check_run_id == run.id
    )
    if automatic:
        update = update.where(incidents.c.triage_provider == "deterministic")
    async with database.begin() as connection:
        await connection.execute(update.values(**result))


async def enrich_opening(database: AsyncEngine, incident_id: UUID, transport) -> None:
    if not (os.getenv("GEMINI_API_KEY") or os.getenv("GROQ_API_KEY")):
        return
    try:
        await diagnose(database, incident_id, automatic=True, transport=transport)
    except Exception:  # noqa: BLE001 - The opening transaction already saved a diagnosis.
        _LOG.error("Could not enrich incident %s", incident_id)


def github_issue(incident, run, repository: str) -> dict:
    title = f"[{incident.severity}] PulseGuard incident {incident.id} · {run.outcome}"
    diff = json.dumps(run.differences, indent=2, ensure_ascii=True).replace(
        "`", "\\u0060"
    )
    if run.diff_truncated:
        diff += "\n(Additional differences omitted by the probe.)"
    body = (
        f"## Summary\n{incident.ai_summary}\n\n## Client impact\n{incident.client_impact}\n\n"
        f"## Contract diff\nExpected HTTP {run.expected_status}, observed "
        f"{run.observed_status or 'no response'}. Error: {run.error_code or 'none'}.\n"
        f"```json\n{diff}\n```\n\n## Reproduction\n"
        "Set PULSEGUARD_API_URL to the API v1 base and PULSEGUARD_API_TOKEN to an owner token. "
        "Save as test_repro.py and run pytest -v test_repro.py. This runs a live check.\n"
        f"```python\n{incident.repro_pytest}```\n"
    )
    base = f"https://github.com/{repository}/issues/new?"
    url = base + urlencode({"title": title, "body": body})
    if len(url) > 8000:
        url = base + urlencode(
            {"title": title, "body": "Paste the full PulseGuard export here."}
        )
    return {"title": title, "body": body, "url": url}
