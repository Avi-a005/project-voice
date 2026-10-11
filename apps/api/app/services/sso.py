"""Single sign-on with an OpenID Connect provider (authorization code flow + PKCE).

Flow
----
1. ``/v1/auth/sso/start`` stores state, nonce and the PKCE verifier in Redis
   (10 minutes), binds the state to the browser with a short-lived cookie, and
   redirects to the provider.
2. ``/v1/auth/sso/callback`` checks the state against the cookie (login CSRF),
   exchanges the code, validates the ID token (signature from the provider's
   JWKS, issuer, audience, expiry, nonce), then finds or creates the account:
   by provider identity first, then by verified email (linking it), then a new
   account when sign-up through SSO is allowed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode

import httpx
import jwt
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.models import User
from app.repositories.users import UserRepository
from app.services import audit
from app.services.audit import Actor
from app.services.auth import AuthService, IssuedSession
from app.services.workspaces import WorkspaceService

log = get_logger(__name__)
STATE_SECONDS = 600
METADATA_TTL_SECONDS = 3600
STATE_COOKIE = "pv_sso_state"
_ALLOWED_ALGS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "EdDSA"]


class SsoError(Exception):
    """A sign-in that cannot complete; `code` is shown on the sign-in page."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class SsoStart:
    redirect_url: str
    state: str


@dataclass(frozen=True, slots=True)
class SsoResult:
    issued: IssuedSession
    next_path: str


def safe_next(path: str | None) -> str:
    """Only same-site relative paths ("/agents"), never "//evil" or "https://...".

    Control characters are refused too: browsers drop tabs and newlines from URLs,
    which would turn "/\\t/evil.com" into "//evil.com".
    """
    if not path or not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/"
    if any(ord(c) < 32 or ord(c) == 127 for c in path):
        return "/"
    return path[:500]


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


class OidcClient:
    """Provider metadata and keys, cached per process."""

    def __init__(self, settings: Settings, http: httpx.AsyncClient) -> None:
        self.issuer = (settings.oidc_issuer or "").rstrip("/")
        self.http = http
        self._metadata: dict[str, Any] | None = None
        self._metadata_at = 0.0
        self._jwks: dict[str, Any] | None = None

    async def _get_json(self, url: str) -> dict[str, Any]:
        try:
            response = await self.http.get(url, timeout=10)
        except httpx.HTTPError as exc:
            raise SsoError(
                "provider_unreachable", f"The sign-in provider is unreachable: {exc}"
            ) from exc
        if response.status_code != 200:
            raise SsoError(
                "provider_error", f"The sign-in provider answered {response.status_code}"
            )
        data: dict[str, Any] = response.json()
        return data

    async def metadata(self) -> dict[str, Any]:
        if self._metadata is None or time.monotonic() - self._metadata_at > METADATA_TTL_SECONDS:
            data = await self._get_json(self.issuer + "/.well-known/openid-configuration")
            if data.get("issuer", "").rstrip("/") != self.issuer:
                raise SsoError("provider_error", "The provider's issuer does not match OIDC_ISSUER")
            self._metadata, self._metadata_at, self._jwks = data, time.monotonic(), None
        return self._metadata

    async def signing_key(self, kid: str | None) -> jwt.PyJWK:
        for attempt in range(2):
            if self._jwks is None or attempt == 1:  # unknown kid: keys may have rotated
                self._jwks = await self._get_json((await self.metadata())["jwks_uri"])
            for key in jwt.PyJWKSet.from_dict(self._jwks).keys:
                if kid is None or key.key_id == kid:
                    return key
        raise SsoError("invalid_token", "The provider's signing key was not found")


class SsoService:
    def __init__(
        self,
        db: AsyncSession,
        settings: Settings,
        redis: Redis,
        client: OidcClient,
    ) -> None:
        self.db = db
        self.settings = settings
        self.redis = redis
        self.client = client

    @property
    def redirect_uri(self) -> str:
        return self.settings.base_url + "/api/v1/auth/sso/callback"

    async def start(self, next_path: str | None) -> SsoStart:
        metadata = await self.client.metadata()
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        await self.redis.set(
            f"sso:{state}",
            json.dumps({"nonce": nonce, "verifier": verifier, "next": safe_next(next_path)}),
            ex=STATE_SECONDS,
        )
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.settings.oidc_client_id,
                "redirect_uri": self.redirect_uri,
                "scope": self.settings.oidc_scopes,
                "state": state,
                "nonce": nonce,
                "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
                "code_challenge_method": "S256",
            }
        )
        return SsoStart(f"{metadata['authorization_endpoint']}?{query}", state)

    async def finish(
        self,
        code: str,
        state: str,
        cookie_state: str | None,
        ip: str | None,
        user_agent: str | None,
    ) -> SsoResult:
        if not cookie_state or not secrets.compare_digest(cookie_state, state):
            raise SsoError("state_mismatch", "The sign-in started in another browser or expired")
        raw = await self.redis.getdel(f"sso:{state}")
        if raw is None:
            raise SsoError("expired", "The sign-in took too long. Try again.")
        saved = json.loads(raw)
        tokens = await self._exchange(code, saved["verifier"])
        claims = await self._validate(tokens.get("id_token"), saved["nonce"])
        if not claims.get("email") and tokens.get("access_token"):
            claims = {**(await self._userinfo(tokens["access_token"])), **claims}
        user = await self._resolve_user(claims, ip)
        issued = AuthService(self.db, self.settings).issue_session(user, ip, user_agent, "sso")
        await self.db.commit()
        return SsoResult(issued, saved["next"])

    async def _exchange(self, code: str, verifier: str) -> dict[str, Any]:
        metadata = await self.client.metadata()
        client_id = self.settings.oidc_client_id or ""
        secret = (
            self.settings.oidc_client_secret.get_secret_value()
            if self.settings.oidc_client_secret
            else ""
        )
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.redirect_uri,
            "code_verifier": verifier,
        }
        methods = metadata.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
        headers: dict[str, str] = {}
        if "client_secret_basic" in methods:
            # RFC 6749 2.3.1: form-encode the id and secret before Basic auth.
            basic = f"{quote(client_id, safe='')}:{quote(secret, safe='')}"
            headers["authorization"] = "Basic " + base64.b64encode(basic.encode()).decode()
        else:
            form |= {"client_id": client_id, "client_secret": secret}
        try:
            response = await self.client.http.post(
                metadata["token_endpoint"], data=form, headers=headers, timeout=10
            )
        except httpx.HTTPError as exc:
            raise SsoError(
                "provider_unreachable", f"The sign-in provider is unreachable: {exc}"
            ) from exc
        if response.status_code != 200:
            log.warning("sso_token_exchange_failed", status=response.status_code)
            raise SsoError("exchange_failed", "The sign-in provider refused the sign-in code")
        data: dict[str, Any] = response.json()
        return data

    async def _validate(self, id_token: str | None, nonce: str) -> dict[str, Any]:
        if not id_token:
            raise SsoError("invalid_token", "The provider did not return an ID token")
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError as exc:
            raise SsoError("invalid_token", "The ID token is malformed") from exc
        if header.get("alg") not in _ALLOWED_ALGS:
            raise SsoError("invalid_token", "The ID token uses an unsupported algorithm")
        key = await self.client.signing_key(header.get("kid"))
        try:
            claims: dict[str, Any] = jwt.decode(
                id_token,
                key=key,
                algorithms=[header["alg"]],
                audience=self.settings.oidc_client_id,
                issuer=(await self.client.metadata())["issuer"],
                leeway=60,
                options={"require": ["exp", "iat", "sub", "aud", "iss"]},
            )
        except jwt.PyJWTError as exc:
            raise SsoError("invalid_token", f"The ID token is not valid: {exc}") from exc
        if not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
            raise SsoError("invalid_token", "The ID token does not belong to this sign-in")
        return claims

    async def _userinfo(self, access_token: str) -> dict[str, Any]:
        endpoint = (await self.client.metadata()).get("userinfo_endpoint")
        if not endpoint:
            return {}
        try:
            response = await self.client.http.get(
                endpoint, headers={"authorization": f"Bearer {access_token}"}, timeout=10
            )
        except httpx.HTTPError:
            return {}
        if response.status_code != 200:
            return {}
        data: dict[str, Any] = response.json()
        return data

    async def _resolve_user(self, claims: dict[str, Any], ip: str | None) -> User:
        issuer = self.client.issuer
        subject = str(claims["sub"])
        email = str(claims.get("email") or "").lower().strip()
        verified = claims.get("email_verified") in (True, "true")
        users = UserRepository(self.db)

        user = await self.db.scalar(
            select(User).where(User.oidc_issuer == issuer, User.oidc_subject == subject)
        )
        if user is None:
            if not email:
                raise SsoError("no_email", "The provider did not share an email address")
            if not verified and self.settings.oidc_require_verified_email:
                raise SsoError("email_not_verified", "The provider has not verified this email")
            domain = email.rpartition("@")[2]
            allowed = [d.lower() for d in self.settings.oidc_allowed_domains]
            if allowed and domain not in allowed:
                raise SsoError("domain_not_allowed", f"Accounts from {domain} cannot sign in here")
            user = await users.get_by_email(email)
            if user is not None:
                if user.oidc_subject is not None:
                    raise SsoError(
                        "already_linked", "This account is linked to another sign-in identity"
                    )
                user.oidc_issuer, user.oidc_subject = issuer, subject
                audit.record(self.db, Actor("user", user.id, ip), "auth.sso_linked")
            else:
                if not self.settings.oidc_allow_signup:
                    raise SsoError("no_account", "There is no account for this email yet")
                name = str(claims.get("name") or claims.get("preferred_username") or email)[:120]
                user = users.add(
                    User(
                        id=uuid.uuid4(),
                        email=email,
                        password_hash=None,
                        display_name=name,
                        oidc_issuer=issuer,
                        oidc_subject=subject,
                    )
                )
                await self.db.flush()
                actor = Actor("user", user.id, ip)
                await WorkspaceService(self.db).create(user, f"{name}'s workspace", actor)
                audit.record(
                    self.db,
                    actor,
                    "auth.registered",
                    target_type="user",
                    target_id=user.id,
                    details={"method": "sso"},
                )
        if not user.is_active:
            raise SsoError("account_disabled", "This account is disabled")
        user.last_login_at = datetime.now(UTC)
        audit.record(self.db, Actor("user", user.id, ip), "auth.login", details={"method": "sso"})
        return user
