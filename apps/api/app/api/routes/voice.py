from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, WebSocket, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.api.deps import ConversationServiceDep, DbDep, MemberCtx, ViewerCtx, rate_limit_chat
from app.api.routes.conversations import _out as conversation_out
from app.core.config import Settings
from app.core.errors import BadGatewayError, NotFoundError, UnprocessableError
from app.core.logging import get_logger
from app.models import Conversation, ConversationMessage
from app.schemas.agents import ConversationCreate, ConversationOut
from app.schemas.common import ApiModel
from app.services.agents import AgentService
from app.services.voice_sessions import TOKEN_TTL_SECONDS, VoiceSessionStore, VoiceTicket
from app.storage import RecordingNotFoundError, RecordingStore, S3Error
from app.voice.protocol import INPUT_SAMPLE_RATE, OUTPUT_SAMPLE_RATE
from app.voice.services import VoiceConfigError, build_services
from app.voice.session import VoiceSession
from app.voice.setup import prepare_session, voice_policy
from app.voice.warmup import schedule_voice_warmup

router = APIRouter(tags=["voice"])
log = get_logger(__name__)
WS_ROUTE = "/voice/ws"  # mounted under /v1
WS_PATH = "/v1" + WS_ROUTE  # what clients connect to

# WebSocket close codes (application range).
CLOSE_FORBIDDEN_ORIGIN = 4403
CLOSE_INVALID_TOKEN = 4401
CLOSE_TOO_MANY = 4429
CLOSE_CONFIG = 4422


class VoiceSessionOut(ApiModel):
    conversation: ConversationOut
    token: str
    ws_path: str
    expires_in: int
    input_sample_rate: int
    output_sample_rate: int


def _store(request_or_ws: Request | WebSocket) -> VoiceSessionStore:
    state = request_or_ws.app.state
    return VoiceSessionStore(state.redis, state.settings.secret_key.get_secret_value())


@router.post(
    "/agents/{agent_id}/voice-sessions",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_chat)],
    summary="Start a real-time voice conversation",
    description=(
        "Checks the voice setup, starts a conversation and returns a single-use token "
        "for the WebSocket at `ws_path` (valid 60 seconds)."
    ),
)
async def create_voice_session(
    agent_id: uuid.UUID,
    body: ConversationCreate,
    request: Request,
    ctx: MemberCtx,
    db: DbDep,
    service: ConversationServiceDep,
) -> VoiceSessionOut:
    state = request.app.state
    agent = await AgentService(db).get(ctx.workspace, agent_id)
    config = await AgentService(db).resolve_config(agent, body.version)
    try:  # validate the whole voice setup before the browser opens the socket
        await build_services(
            db,
            state.keyring,
            state.provider_http,
            voice_policy(state.settings),
            ctx.workspace.id,
            config,
        )
    except VoiceConfigError as exc:
        raise UnprocessableError(str(exc), code="voice_not_configured") from exc
    await schedule_voice_warmup(db, state.keyring, state.provider_http, ctx.workspace.id, config)
    user_id = ctx.principal.user.id if ctx.principal.user else None
    conversation = await service.start(
        ctx.workspace, agent, body.version, body.variables, user_id, ctx.actor, channel="voice"
    )
    token = await _store(request).issue(VoiceTicket(conversation.id, ctx.workspace.id))
    return VoiceSessionOut(
        conversation=conversation_out(conversation, await service.messages(conversation.id)),
        token=token,
        ws_path=WS_PATH,
        expires_in=TOKEN_TTL_SECONDS,
        input_sample_rate=INPUT_SAMPLE_RATE,
        output_sample_rate=OUTPUT_SAMPLE_RATE,
    )


@router.websocket(WS_ROUTE)
async def voice_socket(websocket: WebSocket, token: str = "") -> None:
    state = websocket.app.state
    settings: Settings = state.settings
    origin = websocket.headers.get("origin")
    # Browsers always send Origin on WebSocket handshakes: reject foreign pages
    # (cross-site WebSocket hijacking). Non-browser clients rely on the token alone.
    if origin is not None and origin.rstrip("/") not in settings.allowed_origins:
        await websocket.close(code=CLOSE_FORBIDDEN_ORIGIN)
        return
    store = _store(websocket)
    ticket = await store.redeem(token)
    if ticket is None:
        await websocket.close(code=CLOSE_INVALID_TOKEN)
        return
    if not await store.acquire_slot(ticket.workspace_id, settings.voice_sessions_per_workspace):
        await websocket.close(code=CLOSE_TOO_MANY)
        return
    try:
        async with state.sessionmaker() as db:
            conversation = await db.get(Conversation, ticket.conversation_id)
            if conversation is None or conversation.workspace_id != ticket.workspace_id:
                await websocket.close(code=CLOSE_INVALID_TOKEN)
                return
            greeting = await db.scalar(
                select(ConversationMessage.content)
                .where(
                    ConversationMessage.conversation_id == conversation.id,
                    ConversationMessage.role == "assistant",
                )
                .order_by(ConversationMessage.created_at)
                .limit(1)
            )
            try:
                parts = await prepare_session(state, db, conversation, source="voice")
            except VoiceConfigError as exc:
                await websocket.accept()
                await websocket.send_json({"type": "error", "message": str(exc)})
                await websocket.close(code=CLOSE_CONFIG)
                return
        await websocket.accept()
        await VoiceSession(
            websocket=websocket,
            conversation=conversation,
            greeting=greeting,
            services=parts.services,
            sessionmaker=state.sessionmaker,
            recordings=state.recordings,
            max_seconds=settings.voice_max_session_minutes * 60,
            tools=parts.tools,
            check_llm=parts.check_llm,
            knowledge=parts.knowledge,
        ).run()
    except Exception:
        log.exception("voice_session_failed", conversation_id=str(ticket.conversation_id))
    finally:
        await store.release_slot(ticket.workspace_id)


@router.get(
    "/conversations/{conversation_id}/recording",
    summary="Download a voice conversation recording (WAV, caller left, agent right)",
    response_class=StreamingResponse,
    responses={200: {"content": {"audio/wav": {"schema": {"type": "string", "format": "binary"}}}}},
)
async def get_recording(
    conversation_id: uuid.UUID,
    ctx: ViewerCtx,
    request: Request,
    service: ConversationServiceDep,
    db: DbDep,
) -> StreamingResponse:
    conversation = await service.get(ctx.workspace, conversation_id)
    if not conversation.recording_path:
        raise NotFoundError("This conversation has no recording")
    store: RecordingStore = request.app.state.recordings
    try:
        chunks = await store.open(conversation.recording_path)
    except RecordingNotFoundError as exc:
        raise NotFoundError("Recording not found") from exc
    except S3Error as exc:
        raise BadGatewayError(str(exc), code="storage_unavailable") from exc
    await db.commit()  # don't hold a pooled connection while the file downloads
    return StreamingResponse(
        chunks,
        media_type="audio/wav",
        headers={"content-disposition": f'attachment; filename="{conversation.id}.wav"'},
    )
