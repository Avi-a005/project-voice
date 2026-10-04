from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import StreamingResponse

from app.api.deps import ConversationServiceDep, DbDep, MemberCtx, ViewerCtx, rate_limit_chat
from app.api.idempotency import run_once
from app.models import Conversation, ConversationMessage
from app.schemas.agents import (
    ConversationCreate,
    ConversationOut,
    ConversationSummary,
    MessageCreate,
    MessageOut,
)
from app.services.agents import AgentService
from app.services.conversations import message_payload, sse

router = APIRouter(tags=["conversations"])


def _out(conversation: Conversation, messages: list[ConversationMessage]) -> ConversationOut:
    return ConversationOut(
        id=conversation.id,
        agent_id=conversation.agent_id,
        agent_version=conversation.agent_version,
        channel=conversation.channel,
        variables=conversation.variables,
        model=(conversation.config_snapshot.get("llm") or {}).get("model"),
        created_at=conversation.created_at,
        ended_at=conversation.ended_at,
        workflow_state=conversation.workflow_state,
        has_recording=conversation.recording_path is not None,
        messages=[MessageOut.model_validate(m) for m in messages],
    )


@router.post(
    "/agents/{agent_id}/conversations",
    status_code=status.HTTP_201_CREATED,
    summary="Start a conversation with the draft or a published version",
)
async def start_conversation(
    agent_id: uuid.UUID,
    body: ConversationCreate,
    request: Request,
    ctx: MemberCtx,
    db: DbDep,
    service: ConversationServiceDep,
) -> ConversationOut:
    agent = await AgentService(db).get(ctx.workspace, agent_id)
    user_id = ctx.principal.user.id if ctx.principal.user else None
    conversation = await run_once(
        request,
        ctx.workspace.id,
        "conversations",
        lambda: service.start(
            ctx.workspace, agent, body.version, body.variables, user_id, ctx.actor
        ),
        lambda c: c.id,
        lambda conversation_id: service.get(ctx.workspace, conversation_id),
    )
    return _out(conversation, await service.messages(conversation.id))


@router.get("/agents/{agent_id}/conversations", summary="Recent conversations with an agent")
async def list_conversations(
    agent_id: uuid.UUID, ctx: ViewerCtx, db: DbDep, service: ConversationServiceDep
) -> list[ConversationSummary]:
    agent = await AgentService(db).get(ctx.workspace, agent_id)
    return [
        ConversationSummary(
            id=c.id,
            agent_version=c.agent_version,
            channel=c.channel,
            created_at=c.created_at,
            message_count=count,
            preview=preview,
        )
        for c, count, preview in await service.list_for_agent(agent)
    ]


@router.get("/conversations/{conversation_id}", summary="A conversation with its messages")
async def get_conversation(
    conversation_id: uuid.UUID, ctx: ViewerCtx, service: ConversationServiceDep
) -> ConversationOut:
    conversation = await service.get(ctx.workspace, conversation_id)
    return _out(conversation, await service.messages(conversation.id))


@router.post(
    "/conversations/{conversation_id}/messages",
    dependencies=[Depends(rate_limit_chat)],
    summary="Send a message; the reply streams back as Server-Sent Events",
    description=(
        "Events: `user` (stored user message), `delta` {text}, then `done` {message} "
        "or `error` {code, message}."
    ),
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def send_message(
    conversation_id: uuid.UUID,
    body: MessageCreate,
    ctx: MemberCtx,
    service: ConversationServiceDep,
) -> StreamingResponse:
    conversation = await service.get(ctx.workspace, conversation_id)
    user_message = await service.begin_reply(conversation, body.content)

    async def events() -> AsyncIterator[str]:
        yield sse("user", {"message": message_payload(user_message)})
        async for chunk in service.stream_reply(conversation):
            yield chunk

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
    )
