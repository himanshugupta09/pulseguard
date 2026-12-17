import asyncio
import socket
from contextlib import asynccontextmanager
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
from urllib.parse import urlsplit

import httpx
from starlette.types import ASGIApp

from ..core.config import CHAOS_CHECKOUT_URL, LEGACY_CHAOS_CHECKOUT_URL


def is_chaos_checkout(url: str, checkout_url: str) -> bool:
    return url == checkout_url or url == LEGACY_CHAOS_CHECKOUT_URL


_IPV4_PROTOCOL_ASSIGNMENTS = ip_network("192.0.0.0/24")
_GLOBAL_PROTOCOL_ANYCAST = {ip_address("192.0.0.9"), ip_address("192.0.0.10")}

# Older Python releases classify some of these IANA special-use blocks as global.
_BLOCKED_SPECIAL_NETWORKS = (
    ip_network("192.88.99.0/24"),
    ip_network("64:ff9b::/96"),
    ip_network("64:ff9b:1::/48"),
    ip_network("2002::/16"),
    ip_network("3fff::/20"),
    ip_network("5f00::/16"),
)


class ProbeTargetError(ValueError):
    """A destination that cannot be safely used for a probe."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ProbeTarget:
    url: httpx.URL
    host_header: str
    tls_hostname: str


def _public_address(value: str) -> IPv4Address | IPv6Address:
    address = ip_address(value)
    if isinstance(address, IPv6Address):
        if address.scope_id or address.is_site_local:
            raise ProbeTargetError("blocked_destination")
        if address.ipv4_mapped is not None:
            address = address.ipv4_mapped

    if (
        not address.is_global
        or address.is_multicast
        or address.is_reserved
        or (
            address in _IPV4_PROTOCOL_ASSIGNMENTS
            and address not in _GLOBAL_PROTOCOL_ANYCAST
        )
        or any(address in network for network in _BLOCKED_SPECIAL_NETWORKS)
    ):
        raise ProbeTargetError("blocked_destination")
    return address


async def validate_probe_url(value: str, *, https_only: bool = False) -> ProbeTarget:
    """Validate every DNS answer and return an IP-pinned HTTP target."""
    try:
        authority = urlsplit(value).netloc
        url = httpx.URL(value)
    except (ValueError, httpx.InvalidURL) as exc:
        raise ProbeTargetError("blocked_destination") from exc

    hostname = url.raw_host.decode("ascii")
    dns_name = hostname.rstrip(".")
    if (
        url.scheme not in {"http", "https"}
        or (https_only and url.scheme != "https")
        or not authority
        or not dns_name
        or "@" in authority
        or "\\" in value
        or "#" in value
        or "%" in hostname
        or (url.port is not None and not 1 <= url.port <= 65535)
        or dns_name == "localhost"
        or dns_name.endswith(".localhost")
    ):
        raise ProbeTargetError("blocked_destination")

    try:
        literal = ip_address(hostname)
    except ValueError:
        port = url.port or (443 if url.scheme == "https" else 80)
        try:
            answers = await asyncio.get_running_loop().getaddrinfo(
                hostname, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
            )
        except OSError as exc:
            raise ProbeTargetError("dns_failed") from exc
        if not answers:
            raise ProbeTargetError("dns_failed")
        addresses = [_public_address(sockaddr[0]) for _, _, _, _, sockaddr in answers]
        address = addresses[0]
    else:
        address = _public_address(str(literal))

    return ProbeTarget(
        url=url.copy_with(host=str(address)),
        host_header=url.netloc.decode("ascii"),
        tls_hostname=dns_name,
    )


async def _ignore_redirect_location(response: httpx.Response) -> None:
    # HTTPX otherwise constructs a next request from Location even with redirects disabled.
    if response.is_redirect:
        response.headers.pop("Location", None)


@asynccontextmanager
async def open_guarded_response(
    method: str,
    url: str,
    *,
    timeout: float,
    transport: httpx.AsyncBaseTransport | None = None,
    headers: dict[str, str] | None = None,
    json: dict | None = None,
    https_only: bool = False,
    chaos_app: ASGIApp | None = None,
    checkout_url: str = CHAOS_CHECKOUT_URL,
):
    if (
        chaos_app is not None
        and method == "GET"
        and is_chaos_checkout(url, checkout_url)
        and not https_only
    ):
        # The exact checkout URL is served in-process and can never open a socket.
        checkout = httpx.URL(url)
        target = ProbeTarget(checkout, checkout.netloc.decode("ascii"), checkout.host)
        transport = httpx.ASGITransport(app=chaos_app)
        headers = None
    else:
        target = await validate_probe_url(url, https_only=https_only)

    request_headers = httpx.Headers(headers)
    request_headers["Host"] = target.host_header
    request_headers["Accept-Encoding"] = "identity"
    # A fresh pool keeps TLS identity scoped to this one request.
    async with (
        httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            event_hooks={"response": [_ignore_redirect_location]},
        ) as client,
        client.stream(
            method,
            target.url,
            headers=request_headers,
            json=json,
            extensions={"sni_hostname": target.tls_hostname},
        ) as response,
    ):
        if not 200 <= response.status_code <= 599:
            raise httpx.RemoteProtocolError("Expected a final HTTP response")
        yield response


class ResponseBodyError(ValueError):
    pass


async def read_bounded_body(response: httpx.Response, limit: int) -> bytearray:
    # A compressed chunk could exceed the limit before HTTPX yields it.
    if (
        response.headers.get("content-encoding", "identity").strip().lower()
        != "identity"
    ):
        raise ResponseBodyError("unsupported_content_encoding")
    body = bytearray()
    async for chunk in response.aiter_bytes():
        if len(body) + len(chunk) > limit:
            raise ResponseBodyError("response_too_large")
        body.extend(chunk)
    return body
