import asyncio
import socket
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
from urllib.parse import urlsplit

import httpx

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


async def validate_probe_url(value: str) -> ProbeTarget:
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
