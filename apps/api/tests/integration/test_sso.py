"""Single sign-on against a fake OpenID Connect provider (real tokens, real signatures)."""

from __future__ import annotations

import base64
import hashlib
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from asgi_lifespan import LifespanManager
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI

from app.main import create_app
from tests.integration.conftest import ORIGIN, ClientFactory, RegisterFn, make_settings

ISSUER = "https://idp.example.com/realms/acme"
CLIENT_ID = "project-voice"
CLIENT_SECRET = "s3cret/with:chars"


@dataclass
class FakeIdp:
    """Discovery, JWKS and token endpoints of an OpenID provider."""

    key: rsa.RSAPrivateKey = field(
        default_factory=lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048)
    )
    claims: dict[str, Any] = field(default_factory=dict)
    nonce: str = ""
    challenge: str = ""
    token_requests: list[httpx.Request] = field(default_factory=list)
    audience: str = CLIENT_ID

    def id_token(self) -> str:
        now = int(time.time())
        payload = {
            "iss": ISSUER,
            "aud": self.audience,
            "iat": now,
            "exp": now + 300,
            "nonce": self.nonce,
            **self.claims,
        }
        return jwt.encode(payload, self.key, algorithm="RS256", headers={"kid": "k1"})

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": ISSUER + "/auth",
                    "token_endpoint": ISSUER + "/token",
                    "jwks_uri": ISSUER + "/certs",
                    "token_endpoint_auth_methods_supported": ["client_secret_basic"],
                },
            )
        if path.endswith("/certs"):
            jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
            return httpx.Response(200, json={"keys": [{**jwk, "kid": "k1", "use": "sig"}]})
        if path.endswith("/token"):
            self.token_requests.append(request)
            form = parse_qs(request.content.decode())
            verifier = form["code_verifier"][0]
            digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            if digest.decode().rstrip("=") != self.challenge or form["code"] != ["good-code"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"id_token": self.id_token(), "access_token": "at"})
        return httpx.Response(404)


@pytest.fixture
async def sso_app(migrated_db: None, app: FastAPI) -> AsyncIterator[tuple[FastAPI, FakeIdp]]:
    application = create_app(
        make_settings(
            oidc_issuer=ISSUER,
            oidc_client_id=CLIENT_ID,
            oidc_client_secret=CLIENT_SECRET,
            oidc_display_name="Acme SSO",
            oidc_allowed_domains="example.com",
            auth_rate_limit_per_minute=100,
        )
    )
    idp = FakeIdp()
    async with LifespanManager(application):
        application.state.oidc.http = httpx.AsyncClient(transport=httpx.MockTransport(idp.handler))
        yield application, idp


async def _sign_in(
    client: httpx.AsyncClient, idp: FakeIdp, code: str = "good-code"
) -> httpx.Response:
    start = await client.get("/v1/auth/sso/start", params={"next": "/agents"})
    assert start.status_code == 302, start.text
    query = parse_qs(urlparse(start.headers["location"]).query)
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == [ORIGIN + "/api/v1/auth/sso/callback"]
    idp.nonce = query["nonce"][0]
    idp.challenge = query["code_challenge"][0]
    return await client.get(
        "/v1/auth/sso/callback", params={"code": code, "state": query["state"][0]}
    )


def _error(response: httpx.Response) -> str:
    assert response.status_code == 302
    location = urlparse(response.headers["location"])
    assert location.path == "/login"
    return parse_qs(location.query)["sso_error"][0]


async def test_sso_creates_account_and_session(
    sso_app: tuple[FastAPI, FakeIdp], make_client: ClientFactory
) -> None:
    application, idp = sso_app
    idp.claims = {"sub": "u-1", "email": "Lin@Example.com", "email_verified": True, "name": "Lin"}
    client = make_client(application)
    options = (await client.get("/v1/auth/options")).json()
    assert options["sso"] is True
    assert options["sso_display_name"] == "Acme SSO"

    done = await _sign_in(client, idp)
    assert done.status_code == 302
    assert done.headers["location"] == ORIGIN + "/agents"
    assert "pv_session" in client.cookies
    basic = idp.token_requests[0].headers["authorization"]
    assert base64.b64decode(basic.split()[1]).decode() == "project-voice:s3cret%2Fwith%3Achars"

    me = (await client.get("/v1/auth/me")).json()
    assert me["user"]["email"] == "lin@example.com"
    assert me["user"]["sso_linked"] is True
    assert me["user"]["has_password"] is False
    assert me["workspaces"][0]["name"] == "Lin's workspace"
    sessions = (await client.get("/v1/account/sessions")).json()
    assert sessions[0]["auth_method"] == "sso"

    # Second sign-in finds the same account by its provider identity, even if the email changed.
    idp.claims["email"] = "lin.new@example.com"
    again = make_client(application)
    await _sign_in(again, idp)
    assert (await again.get("/v1/auth/me")).json()["user"]["id"] == me["user"]["id"]


async def test_sso_links_existing_password_account(
    sso_app: tuple[FastAPI, FakeIdp], make_client: ClientFactory, register: RegisterFn
) -> None:
    application, idp = sso_app
    owner = make_client(application)
    await register(owner, email="ada@example.com")
    idp.claims = {"sub": "u-9", "email": "ada@example.com", "email_verified": True}
    client = make_client(application)
    await _sign_in(client, idp)
    me = (await client.get("/v1/auth/me")).json()
    assert me["user"]["sso_linked"] is True
    assert me["user"]["has_password"] is True


async def test_sso_rejections(sso_app: tuple[FastAPI, FakeIdp], make_client: ClientFactory) -> None:
    application, idp = sso_app
    idp.claims = {"sub": "u-2", "email": "eve@example.com", "email_verified": False}
    assert _error(await _sign_in(make_client(application), idp)) == "email_not_verified"

    idp.claims = {"sub": "u-3", "email": "eve@other.org", "email_verified": True}
    assert _error(await _sign_in(make_client(application), idp)) == "domain_not_allowed"

    idp.claims = {"sub": "u-4", "email": "eve@example.com", "email_verified": True}
    assert _error(await _sign_in(make_client(application), idp, code="bad")) == "exchange_failed"

    idp.audience = "someone-else"
    assert _error(await _sign_in(make_client(application), idp)) == "invalid_token"
    idp.audience = CLIENT_ID

    # A callback without the browser's state cookie (login CSRF) is refused.
    client = make_client(application)
    start = await client.get("/v1/auth/sso/start")
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    client.cookies.clear()
    missing = await client.get(
        "/v1/auth/sso/callback", params={"code": "good-code", "state": state}
    )
    assert _error(missing) == "state_mismatch"

    # Unsafe "next" values fall back to the dashboard root.
    start = await make_client(application).get(
        "/v1/auth/sso/start", params={"next": "//evil.example"}
    )
    assert start.status_code == 302


async def test_sso_disabled_by_default(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/auth/sso/start")
    assert response.status_code == 404
