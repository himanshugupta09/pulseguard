from asyncio import sleep
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..core.security import CurrentUser
from ..schemas import RequestModel

router = APIRouter(prefix="/chaos", tags=["chaos"])
type ChaosMode = Literal["healthy", "schema_drift", "latency_spike", "outage_502"]
_LATENCY_SECONDS = 2.5

CHECKOUT_CONTRACT = {
    "type": "object",
    "required": [
        "checkout_id",
        "total_amount",
        "currency",
        "items",
        "shipping",
        "status",
    ],
    "properties": {
        "checkout_id": {"type": "string"},
        "total_amount": {"type": "number"},
        "currency": {"type": "string"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["sku", "name", "quantity", "unit_amount"],
                "properties": {
                    "sku": {"type": "string"},
                    "name": {"type": "string"},
                    "quantity": {"type": "integer"},
                    "unit_amount": {"type": "number"},
                },
            },
        },
        "shipping": {
            "type": "object",
            "required": ["method", "amount"],
            "properties": {"method": {"type": "string"}, "amount": {"type": "number"}},
        },
        "status": {"type": "string"},
    },
}


class ChaosConfig(RequestModel):
    checkout_url: str


@router.get("/config")
async def config(request: Request, _user: CurrentUser) -> ChaosConfig:
    return ChaosConfig(checkout_url=request.app.state.chaos_checkout_url)


class ModeRequest(RequestModel):
    mode: ChaosMode


@router.post("/mode")
async def set_mode(
    payload: ModeRequest, request: Request, _user: CurrentUser
) -> ModeRequest:
    request.app.state.chaos_mode = payload.mode
    return payload


@router.get("/checkout")
async def checkout(request: Request):
    mode = request.app.state.chaos_mode
    if mode == "outage_502":
        return JSONResponse({"error": "checkout_upstream_unavailable"}, status_code=502)
    if mode == "latency_spike":
        await sleep(_LATENCY_SECONDS)

    payload = {
        "checkout_id": "chk_demo_1001",
        "total_amount": 499.00,
        "currency": "USD",
        "items": [
            {
                "sku": "HEADPHONES-01",
                "name": "Wireless headphones",
                "quantity": 1,
                "unit_amount": 449.00,
            },
            {
                "sku": "CASE-02",
                "name": "Travel case",
                "quantity": 1,
                "unit_amount": 40.00,
            },
        ],
        "shipping": {"method": "standard", "amount": 10.00},
        "status": "ready",
    }
    if mode == "schema_drift":
        payload["total_amount"] = "499.00"
        del payload["currency"]
        payload["items"][0]["sku"] = None
    return payload
