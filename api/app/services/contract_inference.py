import asyncio
from collections import defaultdict
from time import perf_counter_ns
from typing import Any

import httpx
from starlette.types import ASGIApp

from ..core.config import CHAOS_CHECKOUT_URL
from .contract_diff import decode_payload, json_type
from .url_guard import open_guarded_response, read_bounded_body


def _infer(values: list[Any]) -> dict:
    present = [value for value in values if value is not None]
    types = {json_type(value) for value in present}
    if len(types) > 1 and not types <= {"integer", "number"}:
        raise ValueError("mixed_json_types")

    # PulseGuard has no unconstrained descriptor for nulls or empty arrays.
    kind = "number" if "number" in types else next(iter(types), "string")
    descriptor: dict = {"type": kind}
    if len(present) != len(values):
        descriptor["nullable"] = True
    if kind == "object":
        samples = defaultdict(list)
        for item in present:
            for key, value in item.items():
                samples[key].append(value)
        descriptor["properties"] = {
            key: _infer(samples[key]) for key in sorted(samples)
        }
        descriptor["required"] = [
            key for key in sorted(samples) if len(samples[key]) == len(present)
        ]
    elif kind == "array":
        items = [child for array in present for child in array]
        descriptor["items"] = (
            _infer(items) if items else {"type": "string", "nullable": True}
        )
    return descriptor


async def infer_contract(
    url: str,
    method: str,
    headers: dict[str, str],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    chaos_app: ASGIApp | None = None,
    checkout_url: str = CHAOS_CHECKOUT_URL,
) -> dict:
    timeout = 10
    start = perf_counter_ns()
    async with asyncio.timeout(timeout):
        async with open_guarded_response(
            method,
            url,
            timeout=timeout,
            transport=transport,
            headers=headers,
            chaos_app=chaos_app,
            checkout_url=checkout_url,
        ) as response:
            status = response.status_code
            body = (
                None
                if method == "HEAD" or status in {204, 205, 304}
                else await read_bounded_body(response, 1_048_576)
            )
    latency = (perf_counter_ns() - start) // 1_000_000
    return {
        "expected_status": status,
        "body_contract": _infer([decode_payload(body)]) if body else None,
        "latency_ms": latency,
    }
