"""HTTP transport that only connects to addresses vetted by the egress policy.

Every request (including each request an SDK makes on our behalf, such as the
MCP client) is checked against the policy, then sent to the exact IP address
that passed the check. The original host name is kept for the `Host` header
and for TLS (SNI and certificate verification), so HTTPS still validates the
real server name. This closes the DNS-rebinding gap of check-then-connect.
"""

from __future__ import annotations

import ipaddress

import httpx

from app.core.egress import EgressError, EgressPolicy, Resolver, _system_resolver, vet_url


class EgressBlockedError(httpx.TransportError):
    """Raised (as an httpx transport error) when the policy refuses a destination."""


class PinnedTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        policy: EgressPolicy,
        inner: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver = _system_resolver,
    ) -> None:
        self.policy = policy
        self.inner = inner or httpx.AsyncHTTPTransport(retries=0)
        self.resolver = resolver

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        try:
            dest, addresses = await vet_url(str(request.url), self.policy, self.resolver)
        except EgressError as exc:
            raise EgressBlockedError(str(exc), request=request) from exc
        address = addresses[0]
        try:
            literal = ipaddress.ip_address(dest.host.strip("[]"))
        except ValueError:
            literal = None
        if literal is None:
            # Host header is already set from the original URL; keep the name for TLS.
            request.url = request.url.copy_with(host=str(address))
            request.extensions = {**request.extensions, "sni_hostname": dest.host}
        return await self.inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self.inner.aclose()


class SharedTransport(httpx.AsyncBaseTransport):
    """Lends a long-lived transport to a short-lived client without closing it."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self.inner.handle_async_request(request)

    async def aclose(self) -> None:
        return None
