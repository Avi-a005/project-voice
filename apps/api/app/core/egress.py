"""Outbound request policy (SSRF protection).

Used for every server-side request to a URL that a user can influence
(provider base URLs now; tools and webhooks in later phases).

Rules
-----
* Only ``http``/``https``; no embedded credentials.
* Cloud metadata, link-local, multicast, unspecified and reserved addresses
  are always blocked.
* Private/loopback/CGNAT destinations are allowed only when the policy
  enables them (self-hosted models on an internal network).
* Plaintext ``http`` is allowed only for private destinations, so secrets are
  never sent unencrypted across the public internet.

DNS rebinding: `check_url` resolves the host, and the HTTP client resolves it
again when connecting, so a hostile DNS server could answer differently the
second time. Tool calls (user-defined URLs, executed on behalf of a model) use
`app.core.pinned.PinnedTransport`, which connects to the vetted address itself.
Redirects are never followed.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str, int], Awaitable[list[str]]]

_METADATA_ADDRESSES = {
    ipaddress.ip_address("169.254.169.254"),  # AWS, GCP, Azure, OpenStack
    ipaddress.ip_address("100.100.100.200"),  # Alibaba Cloud
    ipaddress.ip_address("fd00:ec2::254"),  # AWS IPv6
}


class EgressError(ValueError):
    """The destination is not allowed by the outbound request policy."""


@dataclass(frozen=True, slots=True)
class EgressPolicy:
    allow_private: bool = False
    # Setting named in the error when a private destination is refused.
    private_setting: str = "PROVIDER_ALLOW_PRIVATE_NETWORKS"


@dataclass(frozen=True, slots=True)
class Destination:
    scheme: str
    host: str
    port: int


def parse_destination(url: str) -> Destination:
    """Static validation (no DNS). Raises EgressError."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise EgressError("URL is malformed") from exc
    if parts.scheme not in ("http", "https"):
        raise EgressError("Only http and https URLs are allowed")
    if not parts.hostname:
        raise EgressError("URL must include a host")
    if parts.username or parts.password:
        raise EgressError("URLs must not contain credentials")
    default_port = 443 if parts.scheme == "https" else 80
    return Destination(parts.scheme, parts.hostname.lower(), port or default_port)


def _normalize(address: IPAddress) -> IPAddress:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped
    return address


def classify(address: IPAddress) -> str:
    """Returns 'blocked', 'private' or 'public'."""
    address = _normalize(address)
    if address.is_loopback:  # checked first: ::1 also falls inside reserved ::/8
        return "private"
    if (
        address in _METADATA_ADDRESSES
        or address.is_link_local
        or address.is_multicast
        or address.is_unspecified
        or address.is_reserved
    ):
        return "blocked"
    if address.is_private or not address.is_global:
        return "private"
    return "public"


async def _system_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


async def vet_url(
    url: str, policy: EgressPolicy, resolver: Resolver = _system_resolver
) -> tuple[Destination, list[IPAddress]]:
    """Validates scheme and every resolved address; returns the vetted addresses."""
    dest = parse_destination(url)
    try:
        literal: IPAddress | None = ipaddress.ip_address(dest.host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [literal]
    else:
        try:
            resolved = await resolver(dest.host, dest.port)
        except OSError as exc:
            raise EgressError(f"Could not resolve host '{dest.host}'") from exc
        addresses = [ipaddress.ip_address(a.split("%")[0]) for a in resolved]
        if not addresses:
            raise EgressError(f"Could not resolve host '{dest.host}'")

    kinds = {classify(a) for a in addresses}
    if "blocked" in kinds:
        raise EgressError("Destination address is not allowed")
    if "private" in kinds and not policy.allow_private:
        raise EgressError(
            f"Private network destinations are disabled (set {policy.private_setting})"
        )
    if dest.scheme == "http" and "public" in kinds:
        raise EgressError("Plain http is only allowed for private network destinations")
    return dest, addresses


async def check_url(
    url: str, policy: EgressPolicy, resolver: Resolver = _system_resolver
) -> Destination:
    """Validates scheme and every resolved address against the policy."""
    dest, _ = await vet_url(url, policy, resolver)
    return dest
