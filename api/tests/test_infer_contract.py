import httpx
import pytest
from test_api_routes import _account, _endpoint

from app.services.contract_diff import compare_contract

pytestmark = pytest.mark.asyncio


async def test_infers_nested_contract_from_one_pinned_request(
    milestone_client, upstream
):
    client = milestone_client
    _, headers = await _account(client, "owner@example.com")
    observed = {
        "cart": {
            "id": "a",
            "active": True,
            "items": [
                {"sku": "1", "amount": 20, "discount": None},
                {"sku": "2", "amount": 1.25},
            ],
        },
        "notes": [],
    }

    async def upstream_response(request):
        assert request.method == "POST"
        assert request.url.host == "93.184.215.14"
        assert (
            request.headers["host"]
            == request.extensions["sni_hostname"]
            == "probe.example"
        )
        assert request.headers["authorization"] == "Bearer upstream-secret"
        return httpx.Response(201, json=observed)

    upstream.append(upstream_response)
    reply = await client.post(
        "endpoints/infer-contract",
        headers=headers,
        json={
            "url": "https://probe.example/items",
            "method": "post",
            "headers": {"Authorization": "Bearer upstream-secret"},
        },
    )
    assert reply.status_code == 200, reply.text
    inferred = reply.json()
    assert inferred["expected_status"] == 201
    assert inferred["latency_ms"] >= 0
    contract = inferred["body_contract"]
    assert compare_contract(contract, observed, strict=True) == []
    assert contract["required"] == ["cart", "notes"]
    items = contract["properties"]["cart"]["properties"]["items"]["items"]
    assert items["required"] == ["amount", "sku"]
    assert items["properties"]["amount"] == {"type": "number"}
    assert items["properties"]["discount"] == {"type": "string", "nullable": True}
    assert "upstream-secret" not in reply.text
    await _endpoint(client, headers, expected_status=201, body_contract=contract)


@pytest.mark.parametrize(
    ("url", "headers"),
    [
        ("http://127.0.0.1/private", {}),
        ("https://mixed.example/status", {}),
        ("https://probe.example/", {"Host": "localhost"}),
        ("https://probe.example/", {"Authorization": "token\r\nHost: localhost"}),
    ],
)
async def test_rejects_prohibited_urls_and_request_headers(
    milestone_client, url, headers
):
    _, auth_headers = await _account(milestone_client, "owner@example.com")
    response = await milestone_client.post(
        "endpoints/infer-contract",
        headers=auth_headers,
        json={"url": url, "headers": headers},
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (204, b"", 200),
        (304, b"", 200),
        (200, b'{"x":true,"x":false}', 422),
        (200, b'["a", true]', 422),
        (200, b"[" * 65 + b"]" * 65, 422),
        (200, b"not JSON", 422),
    ],
)
async def test_inference_handles_status_only_and_unrepresentable_body(
    milestone_client,
    upstream,
    status,
    body,
    expected,
):
    _, headers = await _account(milestone_client, "owner@example.com")

    async def reply(_request):
        return httpx.Response(
            status, content=body, headers={"location": "http://127.0.0.1/"}
        )

    upstream.append(reply)
    response = await milestone_client.post(
        "endpoints/infer-contract",
        headers=headers,
        json={"url": "https://probe.example/"},
    )
    assert response.status_code == expected
    if expected == 200:
        assert response.json()["expected_status"] == status
        assert response.json()["body_contract"] is None
