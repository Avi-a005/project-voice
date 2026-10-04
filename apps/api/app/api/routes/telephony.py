"""Public endpoints for phone providers: call webhooks and call media streams.

No session or API key here: each webhook is verified with the provider's
signature for the account in the URL, and media streams need a single-use
token that only the platform hands out (inside a verified webhook reply or an
outbound call request).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request, WebSocket
from fastapi.responses import Response

from app.core.config import Settings
from app.core.logging import get_logger
from app.telephony.base import WebhookReply, WebhookRequest
from app.telephony.service import TelephonyService

router = APIRouter(prefix="/telephony", tags=["telephony webhooks"], include_in_schema=False)
log = get_logger(__name__)
METHODS = ["GET", "POST"]  # Vonage calls answer URLs with GET unless told otherwise


async def _webhook(request: Request) -> WebhookRequest:
    settings: Settings = request.app.state.settings
    # Signatures cover the URL the provider called: rebuild it from the public
    # base, since the proxy in front may have rewritten scheme, host and prefix.
    url = settings.telephony_url + request.url.path
    if request.url.query:
        url += "?" + request.url.query
    return WebhookRequest(
        url=url,
        method=request.method,
        headers={k.lower(): v for k, v in request.headers.items()},
        body=await request.body(),
        query=dict(request.query_params),
    )


def _response(reply: WebhookReply) -> Response:
    return Response(content=reply.body, media_type=reply.content_type)


@router.api_route("/accounts/{credential_id}/inbound", methods=METHODS)
async def account_inbound(credential_id: uuid.UUID, request: Request) -> Response:
    async with request.app.state.sessionmaker() as db:
        service = TelephonyService(db, request.app.state)
        return _response(await service.account_webhook(credential_id, await _webhook(request)))


@router.api_route("/accounts/{credential_id}/events", methods=METHODS)
async def account_events(credential_id: uuid.UUID, request: Request) -> Response:
    async with request.app.state.sessionmaker() as db:
        service = TelephonyService(db, request.app.state)
        return _response(await service.account_webhook(credential_id, await _webhook(request)))


@router.api_route("/calls/{call_id}/answer", methods=METHODS)
async def call_answer(call_id: uuid.UUID, request: Request) -> Response:
    async with request.app.state.sessionmaker() as db:
        service = TelephonyService(db, request.app.state)
        reply = await service.call_webhook(call_id, await _webhook(request), answer=True)
        return _response(reply)


@router.api_route("/calls/{call_id}/events", methods=METHODS)
async def call_events(call_id: uuid.UUID, request: Request) -> Response:
    async with request.app.state.sessionmaker() as db:
        service = TelephonyService(db, request.app.state)
        reply = await service.call_webhook(call_id, await _webhook(request), answer=False)
        return _response(reply)


@router.websocket("/media/{token}")
async def media_stream(websocket: WebSocket, token: str) -> None:
    settings: Settings = websocket.app.state.settings
    origin = websocket.headers.get("origin")
    # Phone providers send no Origin; a browser page must not open call streams.
    if origin is not None and origin.rstrip("/") not in settings.allowed_origins:
        await websocket.close(code=4403)
        return
    async with websocket.app.state.sessionmaker() as db:
        await TelephonyService(db, websocket.app.state).run_media(websocket, token)
