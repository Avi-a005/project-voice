"""Request-scoped dependencies: settings, DB session, principal and workspace context.

Authentication
--------------
* ``Authorization: Bearer pv_...``: API key, bound to exactly one workspace.
* Session cookie: dashboard user; the target workspace is selected with the
  ``X-Workspace-Id`` header and verified against membership.

Cookie-authenticated, state-changing requests must come from an allowed Origin
(CSRF defence in depth on top of SameSite=Lax).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ForbiddenError, NotFoundError, RateLimitedError, UnauthorizedError
from app.core.ratelimit import RateLimiter
from app.mail import Mailer
from app.models import ApiKey, AuthSession, Role, User, Workspace
from app.repositories.workspaces import WorkspaceRepository
from app.services.audit import Actor
from app.services.auth import AuthService
from app.services.conversations import ConversationService
from app.services.credentials import CredentialService
from app.services.knowledge import KnowledgeService
from app.services.tools import ToolService

WORKSPACE_HEADER = "x-workspace-id"
# Sign-in methods that satisfy a workspace's "require two-factor" policy.
STRONG_METHODS = frozenset({"mfa", "sso"})
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session


def get_redis(request: Request) -> Redis:
    redis: Redis = request.app.state.redis
    return redis


def get_mailer(request: Request) -> Mailer:
    mailer: Mailer = request.app.state.mailer
    return mailer


def get_rate_limiter(request: Request) -> RateLimiter:
    limiter: RateLimiter = request.app.state.rate_limiter
    return limiter


SettingsDep = Annotated[Settings, Depends(get_settings)]
DbDep = Annotated[AsyncSession, Depends(get_db)]
LimiterDep = Annotated[RateLimiter, Depends(get_rate_limiter)]
RedisDep = Annotated[Redis, Depends(get_redis)]
MailerDep = Annotated[Mailer, Depends(get_mailer)]


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def enforce_trusted_origin(request: Request, settings: Settings) -> None:
    """Rejects cross-site state-changing browser requests.

    Browsers always send `Origin` on cross-origin and POST requests; non-browser
    clients (no Origin) cannot be used for CSRF and are allowed through.
    """
    if request.method not in _UNSAFE_METHODS:
        return
    origin = request.headers.get("origin")
    if origin is not None and origin.rstrip("/") not in settings.allowed_origins:
        raise ForbiddenError("Cross-origin request rejected", code="origin_not_allowed")


async def rate_limit_by_ip(request: Request, settings: SettingsDep, limiter: LimiterDep) -> None:
    """Strict limit for unauthenticated endpoints (login, register)."""
    ip = client_ip(request) or "unknown"
    result = await limiter.hit(f"auth:{ip}", settings.auth_rate_limit_per_minute)
    if not result.allowed:
        raise RateLimitedError(result.retry_after_seconds)


# --- Principal ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Principal:
    user: User | None = None
    session: AuthSession | None = None
    api_key: ApiKey | None = None

    @property
    def kind(self) -> str:
        return "api_key" if self.api_key else "user"

    @property
    def id(self) -> uuid.UUID:
        return self.api_key.id if self.api_key else self.require_user().id

    def require_user(self) -> User:
        if self.user is None:
            raise ForbiddenError(
                "This endpoint requires a user session", code="user_session_required"
            )
        return self.user


async def get_principal(
    request: Request, db: DbDep, settings: SettingsDep, limiter: LimiterDep
) -> Principal:
    auth = AuthService(db, settings)
    authorization = request.headers.get("authorization")

    if authorization:
        scheme, _, credential = authorization.partition(" ")
        if scheme.lower() != "bearer" or not credential:
            raise UnauthorizedError("Malformed Authorization header")
        key = await auth.resolve_api_key(credential.strip())
        if key is None:
            raise UnauthorizedError("Invalid or revoked API key", code="invalid_api_key")
        principal = Principal(api_key=key)
    else:
        token = request.cookies.get(settings.session_cookie_name)
        resolved = await auth.resolve_session(token) if token else None
        if resolved is None:
            raise UnauthorizedError("Authentication required", code="not_authenticated")
        enforce_trusted_origin(request, settings)
        session, user = resolved
        principal = Principal(user=user, session=session)

    result = await limiter.hit(
        f"api:{principal.kind}:{principal.id}", settings.api_rate_limit_per_minute
    )
    if not result.allowed:
        raise RateLimitedError(result.retry_after_seconds)
    return principal


PrincipalDep = Annotated[Principal, Depends(get_principal)]


async def require_user(principal: PrincipalDep) -> User:
    """Endpoints that manage credentials or membership require a dashboard session,
    so a leaked API key cannot mint new keys or escalate access."""
    return principal.require_user()


UserDep = Annotated[User, Depends(require_user)]


async def rate_limit_secret_checks(
    user: UserDep, settings: SettingsDep, limiter: LimiterDep
) -> None:
    """Strict per-user limit for signed-in endpoints that check a password or a code
    (changing the password, two-factor settings), so a stolen session cannot be used
    to guess them at the general API rate."""
    result = await limiter.hit(f"secret-check:{user.id}", settings.auth_rate_limit_per_minute)
    if not result.allowed:
        raise RateLimitedError(result.retry_after_seconds)


# --- Workspace context ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WorkspaceContext:
    principal: Principal
    workspace: Workspace
    role: Role
    ip: str | None

    @property
    def actor(self) -> Actor:
        return Actor(self.principal.kind, self.principal.id, self.ip)  # type: ignore[arg-type]


async def get_workspace_context(
    request: Request, principal: PrincipalDep, db: DbDep
) -> WorkspaceContext:
    repo = WorkspaceRepository(db)
    header = request.headers.get(WORKSPACE_HEADER)
    requested: uuid.UUID | None = None
    if header:
        try:
            requested = uuid.UUID(header)
        except ValueError as exc:
            raise NotFoundError("Workspace not found") from exc

    if principal.api_key is not None:
        key = principal.api_key
        if requested is not None and requested != key.workspace_id:
            raise ForbiddenError(
                "API key is not valid for this workspace", code="workspace_mismatch"
            )
        workspace = await repo.get(key.workspace_id)
        if workspace is None:
            raise UnauthorizedError("Invalid or revoked API key", code="invalid_api_key")
        return WorkspaceContext(principal, workspace, key.role, client_ip(request))

    user = principal.require_user()
    if requested is None:
        raise NotFoundError(
            f"Select a workspace with the {WORKSPACE_HEADER} header", code="workspace_required"
        )
    membership = await repo.get_membership(requested, user.id)
    # Non-members get 404 rather than 403 so workspace IDs cannot be probed.
    if membership is None:
        raise NotFoundError("Workspace not found")
    workspace = await repo.get(requested)
    if workspace is None:
        raise NotFoundError("Workspace not found")
    session = principal.session
    if workspace.require_mfa and (session is None or session.auth_method not in STRONG_METHODS):
        raise ForbiddenError(
            "This workspace requires two-factor sign-in. Turn it on in your account, then "
            "sign in again.",
            code="workspace_requires_mfa",
        )
    return WorkspaceContext(principal, workspace, membership.role, client_ip(request))


WorkspaceDep = Annotated[WorkspaceContext, Depends(get_workspace_context)]


def require_role(minimum: Role) -> Callable[[WorkspaceContext], Awaitable[WorkspaceContext]]:
    async def dependency(ctx: WorkspaceDep) -> WorkspaceContext:
        if not ctx.role.at_least(minimum):
            raise ForbiddenError(
                f"Requires the '{minimum.value}' role or higher", code="insufficient_role"
            )
        return ctx

    return dependency


ViewerCtx = Annotated[WorkspaceContext, Depends(require_role(Role.VIEWER))]
MemberCtx = Annotated[WorkspaceContext, Depends(require_role(Role.MEMBER))]
AdminCtx = Annotated[WorkspaceContext, Depends(require_role(Role.ADMIN))]
OwnerCtx = Annotated[WorkspaceContext, Depends(require_role(Role.OWNER))]


# --- Providers -----------------------------------------------------------------


def get_credential_service(request: Request, db: DbDep) -> CredentialService:
    return CredentialService(db, request.app.state.keyring, request.app.state.provider_http)


CredentialServiceDep = Annotated[CredentialService, Depends(get_credential_service)]


async def rate_limit_provider_ops(
    ctx: WorkspaceDep, settings: SettingsDep, limiter: LimiterDep
) -> None:
    """Caps calls that spend the workspace's provider quota (tests, previews, listings)."""
    result = await limiter.hit(f"provider:{ctx.workspace.id}", settings.provider_ops_per_minute)
    if not result.allowed:
        raise RateLimitedError(result.retry_after_seconds)


# --- Agents ------------------------------------------------------------------


def get_conversation_service(request: Request, db: DbDep) -> ConversationService:
    state = request.app.state
    return ConversationService(
        db,
        state.sessionmaker,
        state.keyring,
        state.provider_http,
        state.redis,
        state.tools,
        state.knowledge,
    )


ConversationServiceDep = Annotated[ConversationService, Depends(get_conversation_service)]


async def rate_limit_chat(ctx: WorkspaceDep, settings: SettingsDep, limiter: LimiterDep) -> None:
    result = await limiter.hit(f"chat:{ctx.workspace.id}", settings.chat_messages_per_minute)
    if not result.allowed:
        raise RateLimitedError(result.retry_after_seconds)


# --- Tools -------------------------------------------------------------------


def get_tool_service(request: Request, db: DbDep) -> ToolService:
    return ToolService(db, request.app.state.tools)


ToolServiceDep = Annotated[ToolService, Depends(get_tool_service)]


# --- Knowledge -----------------------------------------------------------------


def get_knowledge_service(request: Request, db: DbDep) -> KnowledgeService:
    state = request.app.state
    return KnowledgeService(db, state.knowledge, state.tools, state.knowledge_worker)


KnowledgeServiceDep = Annotated[KnowledgeService, Depends(get_knowledge_service)]
