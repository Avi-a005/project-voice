"""OAuth 2.1 for remote MCP servers (MCP authorization spec).

Flow: discover the authorization server (protected resource metadata, then
authorization server metadata), register a client dynamically when supported,
send the admin through an authorization code + PKCE (S256) sign-in, exchange the
code, and refresh the access token when it expires. The `resource` parameter
(RFC 8707) binds tokens to the MCP server URL.

Every request goes through the tool HTTP client (egress policy, pinned
connections, no redirects).
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx

from app.tools.executor import ToolSetupError

TIMEOUT = 10.0
MAX_BODY = 64_000
RESOURCE_METADATA = re.compile(r'resource_metadata="([^"]+)"')


class OAuthError(ToolSetupError):
    """Sign-in with the MCP server failed; the message is safe to show."""


@dataclass(frozen=True, slots=True)
class AuthServer:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str | None
    scopes_supported: list[str]


@dataclass(frozen=True, slots=True)
class TokenSet:
    access_token: str
    refresh_token: str | None
    expires_at: float | None
    scope: str | None


def canonical_resource(url: str) -> str:
    parts = urlsplit(url)
    path = parts.path.rstrip("/") if parts.path not in ("", "/") else ""
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def _origin(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    return parts.scheme + "://" + parts.netloc, "" if path in ("", "/") else path


async def _get_json(client: httpx.AsyncClient, url: str) -> dict[str, Any] | None:
    try:
        response = await client.get(url, headers={"accept": "application/json"}, timeout=TIMEOUT)
    except httpx.HTTPError:
        return None
    if response.status_code != 200 or len(response.content) > MAX_BODY:
        return None
    try:
        data = response.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


async def _resource_metadata(client: httpx.AsyncClient, mcp_url: str) -> dict[str, Any] | None:
    candidates: list[str] = []
    try:
        probe = await client.post(
            mcp_url,
            json={"jsonrpc": "2.0", "id": 0, "method": "ping"},
            headers={"accept": "application/json, text/event-stream"},
            timeout=TIMEOUT,
        )
        match = RESOURCE_METADATA.search(probe.headers.get("www-authenticate", ""))
        if probe.status_code == 401 and match:
            candidates.append(match.group(1))
    except httpx.HTTPError:
        pass
    origin, path = _origin(mcp_url)
    if path:
        candidates.append(origin + "/.well-known/oauth-protected-resource" + path)
    candidates.append(origin + "/.well-known/oauth-protected-resource")
    for candidate in candidates:
        data = await _get_json(client, candidate)
        if data and isinstance(data.get("authorization_servers"), list):
            return data
    return None


async def discover(client: httpx.AsyncClient, mcp_url: str) -> AuthServer:
    metadata = await _resource_metadata(client, mcp_url)
    scopes: list[str] = []
    if metadata:
        servers = [s for s in metadata["authorization_servers"] if isinstance(s, str)]
        if not servers:
            raise OAuthError("The MCP server lists no authorization server")
        issuer = servers[0]
        scopes = [s for s in metadata.get("scopes_supported", []) if isinstance(s, str)]
    else:
        issuer = _origin(mcp_url)[0]  # older servers: the MCP origin is the issuer
    origin, path = _origin(issuer)
    candidates = [
        origin + "/.well-known/oauth-authorization-server" + path,
        origin + "/.well-known/openid-configuration" + path,
    ]
    if path:
        candidates.append(issuer.rstrip("/") + "/.well-known/openid-configuration")
    for candidate in candidates:
        data = await _get_json(client, candidate)
        if data and data.get("authorization_endpoint") and data.get("token_endpoint"):
            methods = data.get("code_challenge_methods_supported")
            if isinstance(methods, list) and "S256" not in methods:
                raise OAuthError("The authorization server does not support PKCE (S256)")
            registration = data.get("registration_endpoint")
            return AuthServer(
                issuer=str(data.get("issuer") or issuer),
                authorization_endpoint=str(data["authorization_endpoint"]),
                token_endpoint=str(data["token_endpoint"]),
                registration_endpoint=str(registration) if registration else None,
                scopes_supported=scopes
                or [s for s in data.get("scopes_supported", []) if isinstance(s, str)],
            )
    if metadata is None:
        return AuthServer(
            issuer, origin + "/authorize", origin + "/token", origin + "/register", []
        )
    raise OAuthError("Could not find the authorization server metadata")


async def register_client(
    client: httpx.AsyncClient, endpoint: str, redirect_uri: str, client_name: str
) -> tuple[str, str | None]:
    """Dynamic client registration (RFC 7591) as a public client using PKCE."""
    body = {
        "client_name": client_name,
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }
    try:
        response = await client.post(endpoint, json=body, timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        raise OAuthError("Client registration failed (" + type(exc).__name__ + ")") from exc
    if response.status_code not in (200, 201):
        raise OAuthError(
            "Client registration was rejected (HTTP " + str(response.status_code) + ")"
        )
    try:
        data = response.json()
    except ValueError as exc:
        raise OAuthError("Client registration returned invalid JSON") from exc
    if not isinstance(data, dict) or not data.get("client_id"):
        raise OAuthError("Client registration returned no client_id")
    secret = data.get("client_secret")
    return str(data["client_id"]), str(secret) if secret else None


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


def authorization_url(
    endpoint: str,
    *,
    client_id: str,
    redirect_uri: str,
    challenge: str,
    state: str,
    scope: str,
    resource: str,
) -> str:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "resource": resource,
    }
    if scope:
        params["scope"] = scope
    separator = "&" if "?" in endpoint else "?"
    return endpoint + separator + urlencode(params)


async def _token_request(
    client: httpx.AsyncClient, endpoint: str, form: dict[str, str]
) -> TokenSet:
    try:
        response = await client.post(
            endpoint, data=form, headers={"accept": "application/json"}, timeout=TIMEOUT
        )
    except httpx.HTTPError as exc:
        raise OAuthError("The token request failed (" + type(exc).__name__ + ")") from exc
    try:
        data = response.json()
    except ValueError as exc:
        raise OAuthError("The token endpoint returned invalid JSON") from exc
    if response.status_code != 200 or not isinstance(data, dict):
        reason = data.get("error") if isinstance(data, dict) else None
        raise OAuthError(
            "The token request was rejected (" + str(reason or response.status_code) + ")"
        )
    token = data.get("access_token")
    if not isinstance(token, str) or not token:
        raise OAuthError("The token endpoint returned no access token")
    expires_in = data.get("expires_in")
    return TokenSet(
        access_token=token,
        refresh_token=data.get("refresh_token")
        if isinstance(data.get("refresh_token"), str)
        else None,
        expires_at=time.time() + float(expires_in)
        if isinstance(expires_in, (int, float))
        else None,
        scope=data.get("scope") if isinstance(data.get("scope"), str) else None,
    )


def _client_auth(form: dict[str, str], client_id: str, client_secret: str | None) -> dict[str, str]:
    form["client_id"] = client_id
    if client_secret:
        form["client_secret"] = client_secret
    return form


async def exchange_code(
    client: httpx.AsyncClient,
    endpoint: str,
    *,
    code: str,
    verifier: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str | None,
    resource: str,
) -> TokenSet:
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        "resource": resource,
    }
    return await _token_request(client, endpoint, _client_auth(form, client_id, client_secret))


async def refresh_tokens(
    client: httpx.AsyncClient,
    endpoint: str,
    *,
    refresh_token: str,
    client_id: str,
    client_secret: str | None,
    resource: str,
) -> TokenSet:
    form = {"grant_type": "refresh_token", "refresh_token": refresh_token, "resource": resource}
    tokens = await _token_request(client, endpoint, _client_auth(form, client_id, client_secret))
    if tokens.refresh_token is None:  # servers may keep the old refresh token valid
        tokens = TokenSet(tokens.access_token, refresh_token, tokens.expires_at, tokens.scope)
    return tokens
