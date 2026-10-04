"""Browser redirects for single sign-on (not part of the public API schema)."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from app.api.deps import DbDep, RedisDep, SettingsDep, client_ip, rate_limit_by_ip
from app.api.routes.auth import set_session_cookie
from app.core.errors import NotFoundError
from app.core.logging import get_logger
from app.services.sso import STATE_COOKIE, STATE_SECONDS, OidcClient, SsoError, SsoService

router = APIRouter(prefix="/auth/sso", tags=["auth"], include_in_schema=False)
log = get_logger(__name__)


def _client(request: Request) -> OidcClient:
    client: OidcClient | None = request.app.state.oidc
    if client is None:
        raise NotFoundError("Single sign-on is not set up on this instance", code="sso_disabled")
    return client


@router.get("/start", dependencies=[Depends(rate_limit_by_ip)])
async def sso_start(
    request: Request, db: DbDep, settings: SettingsDep, redis: RedisDep, next: str | None = None
) -> RedirectResponse:
    service = SsoService(db, settings, redis, _client(request))
    try:
        start = await service.start(next)
    except SsoError as exc:
        return _failed(settings.base_url, exc)
    response = RedirectResponse(start.redirect_url, status_code=302)
    response.set_cookie(
        STATE_COOKIE,
        start.state,
        max_age=STATE_SECONDS,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",  # sent on the provider's top-level redirect back to us
        path="/",
    )
    return response


@router.get("/callback", dependencies=[Depends(rate_limit_by_ip)])
async def sso_callback(
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    redis: RedisDep,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
) -> RedirectResponse:
    service = SsoService(db, settings, redis, _client(request))
    try:
        if error:
            raise SsoError("provider_denied", error_description or error)
        if not code or not state:
            raise SsoError("invalid_request", "The provider's answer is incomplete")
        result = await service.finish(
            code,
            state,
            request.cookies.get(STATE_COOKIE),
            client_ip(request),
            request.headers.get("user-agent"),
        )
    except SsoError as exc:
        log.info("sso_failed", code=exc.code, detail=exc.detail)
        return _failed(settings.base_url, exc)
    response = RedirectResponse(settings.base_url + result.next_path, status_code=302)
    set_session_cookie(response, settings, result.issued)
    response.delete_cookie(STATE_COOKIE, path="/")
    return response


def _failed(base_url: str, exc: SsoError) -> RedirectResponse:
    query = urlencode({"sso_error": exc.code, "detail": exc.detail[:200]})
    response = RedirectResponse(f"{base_url}/login?{query}", status_code=302)
    response.delete_cookie(STATE_COOKIE, path="/")
    return response
