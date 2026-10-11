"""Agent conversations: start (prompt frozen at start) and streamed replies."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.config import AgentConfig
from app.agents.messages import OPENING_TEXT, conversation_messages
from app.core.crypto import Keyring
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.core.logging import get_logger
from app.core.telemetry import CONVERSATIONS
from app.knowledge.indexing import KnowledgeServices
from app.knowledge.runtime import FUNCTION as KNOWLEDGE_FUNCTION
from app.knowledge.runtime import KnowledgeRuntime, last_user_text, with_reference
from app.models import Agent, Conversation, ConversationMessage, Workspace
from app.providers.catalog import get_spec
from app.providers.errors import ProviderError
from app.providers.http import ProviderHttp
from app.providers.interfaces import (
    Capability,
    ChatMessage,
    ChatRequest,
    Finish,
    LLMProvider,
    ProviderKind,
    Reasoning,
    TextDelta,
    ToolCall,
    Usage,
)
from app.repositories.credentials import CredentialRepository
from app.services import audit
from app.services.agents import AgentService, dump
from app.services.audit import Actor
from app.services.credentials import CredentialService
from app.tools.runtime import ToolRuntime, ToolServices, load_runtime
from app.usage.budget import BudgetGuard
from app.usage.recorder import save_usage, snapshot_credential, usage_event
from app.webhooks.events import emit
from app.workflows.checker import check_step
from app.workflows.engine import StepResult, WorkflowEngine, WorkflowState
from app.workflows.validation import has_errors

log = get_logger(__name__)
REPLY_LOCK_SECONDS = 300  # covers several tool rounds
MAX_TOOL_ROUNDS = 5  # model -> tools -> model cycles per reply
# Background warm-up tasks; referenced so they are not garbage-collected mid-flight.
_WARMUPS: set[asyncio.Task[None]] = set()
HISTORY_LIMIT = 40  # most recent messages sent to the model


def sse(event: str, data: dict[str, Any]) -> str:
    return "event: " + event + "\ndata: " + json.dumps(data, default=str) + "\n\n"


def message_payload(message: ConversationMessage) -> dict[str, Any]:
    return {
        "id": str(message.id),
        "role": message.role,
        "content": message.content,
        "metrics": message.metrics,
        "created_at": message.created_at.isoformat(),
    }


def _delta_text(chunk: str) -> str:
    data = chunk.split("data: ", 1)[1].strip()
    return str(json.loads(data)["text"])


def build_messages(system_prompt: str, history: list[ConversationMessage]) -> list[ChatMessage]:
    """See app.agents.messages: greeting kept as a turn, same-role turns merged."""
    turns = history[-HISTORY_LIMIT:]
    return conversation_messages(system_prompt, [(m.role, m.content) for m in turns])


class ConversationService:
    def __init__(
        self,
        db: AsyncSession,
        sessionmaker: async_sessionmaker[AsyncSession],
        keyring: Keyring,
        http: ProviderHttp,
        redis: Redis,
        tools: ToolServices,
        knowledge: KnowledgeServices,
    ) -> None:
        self.db = db
        self.sessionmaker = sessionmaker
        self.keyring = keyring
        self.http = http
        self.redis = redis
        self.tools = tools
        self.knowledge = knowledge

    async def start(
        self,
        workspace: Workspace,
        agent: Agent,
        version: int | None,
        overrides: dict[str, str],
        user_id: uuid.UUID | None,
        actor: Actor,
        channel: str = "playground",
    ) -> Conversation:
        await BudgetGuard(self.redis).check(self.db, workspace.id)
        agents = AgentService(self.db)
        config = await agents.resolve_config(agent, version)
        compiled = agents.preview_config(agent, config, overrides)
        if config.workflow.enabled and has_errors(await agents.workflow_issues(workspace, config)):
            raise UnprocessableError(
                "The workflow has errors. Fix them on the Workflow tab first.",
                code="workflow_invalid",
            )
        conversation = Conversation(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            agent_id=agent.id,
            agent_version=version,
            channel=channel,
            config_snapshot=dump(config),
            system_prompt=compiled.system_prompt,
            variables=compiled.variables,
            created_by_user_id=user_id,
        )
        self.db.add(conversation)
        if compiled.first_message:
            self.db.add(
                ConversationMessage(
                    id=uuid.uuid4(),
                    conversation_id=conversation.id,
                    role="assistant",
                    content=compiled.first_message,
                    metrics={"kind": "greeting"},
                )
            )
        audit.record(
            self.db,
            actor,
            "conversation.started",
            workspace_id=workspace.id,
            target_type="conversation",
            target_id=conversation.id,
            details={"agent_id": str(agent.id), "version": version, "channel": channel},
        )
        await emit(
            self.db,
            workspace.id,
            "conversation.started",
            {
                "conversation_id": str(conversation.id),
                "agent_id": str(agent.id),
                "agent_version": version,
                "channel": channel,
            },
        )
        await self.db.commit()
        await self.db.refresh(conversation)
        CONVERSATIONS.add(1, {"channel": channel})
        if config.workflow.enabled:
            await self._begin_workflow(conversation, config)
        await self._schedule_warmup(conversation, config)
        return conversation

    async def _schedule_warmup(self, conversation: Conversation, config: AgentConfig) -> None:
        """Self-hosted models (Ollama, vLLM) are unloaded when idle, and the first
        reply also has to process the whole system prompt. A one-token request at
        conversation start loads the model and fills its prompt cache, so the first
        real reply is fast. Only done for self-hosted providers, where it is free."""
        if config.llm.credential_id is None or not config.llm.model:
            return
        credential = await CredentialRepository(self.db).get_in_workspace(
            conversation.workspace_id, config.llm.credential_id
        )
        spec = get_spec(credential.provider) if credential else None
        support = spec.kinds.get(ProviderKind.LLM) if spec else None
        if credential is None or support is None:
            return
        if Capability.CUSTOM_BASE_URL not in support.capabilities:
            return
        llm = CredentialService(self.db, self.keyring, self.http).llm_for(credential)
        request = ChatRequest(
            model=config.llm.model,
            messages=[*build_messages(conversation.system_prompt, []), ChatMessage("user", "Hi")],
            max_tokens=1,
        )

        async def warm() -> None:
            try:
                async for _ in llm.stream_chat(request):
                    pass
            except ProviderError as exc:
                log.info("warmup_failed", error=exc.kind.value)

        task = asyncio.create_task(warm())
        _WARMUPS.add(task)
        task.add_done_callback(_WARMUPS.discard)

    async def _begin_workflow(self, conversation: Conversation, config: AgentConfig) -> None:
        """Leaves the Start node (automatic nodes may run tools) and stores the state."""
        runtime = await load_runtime(
            self.tools,
            self.db,
            conversation.workspace_id,
            config.tools,
            source=conversation.channel,
            conversation_id=conversation.id,
        )
        knowledge = await KnowledgeRuntime.load(
            self.knowledge,
            self.db,
            conversation.workspace_id,
            config.knowledge,
            source=conversation.channel,
            conversation_id=conversation.id,
        )
        try:
            engine = WorkflowEngine(
                config.workflow,
                base_prompt=conversation.system_prompt,
                runtime=runtime,
                variables=conversation.variables,
                knowledge=knowledge.passages if knowledge else None,
            )
            state = engine.new_state()
            await engine.begin(state)
        finally:
            await runtime.aclose()
        conversation.workflow_state = state.dump()
        if state.ended:
            conversation.ended_at = datetime.now(UTC)
        await self.db.commit()
        await self.db.refresh(conversation)

    async def _save_workflow_state(self, conversation_id: uuid.UUID, state: WorkflowState) -> None:
        async with self.sessionmaker() as db:
            values: dict[str, Any] = {"workflow_state": state.dump()}
            if state.ended:
                values["ended_at"] = datetime.now(UTC)
            await db.execute(
                update(Conversation).where(Conversation.id == conversation_id).values(**values)
            )
            await db.commit()

    async def get(self, workspace: Workspace, conversation_id: uuid.UUID) -> Conversation:
        result = await self.db.execute(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.workspace_id == workspace.id
            )
        )
        conversation = result.scalar_one_or_none()
        if conversation is None:
            raise NotFoundError("Conversation not found")
        return conversation

    async def messages(self, conversation_id: uuid.UUID) -> list[ConversationMessage]:
        result = await self.db.execute(
            select(ConversationMessage)
            .where(ConversationMessage.conversation_id == conversation_id)
            .order_by(ConversationMessage.created_at, ConversationMessage.id)
        )
        return list(result.scalars())

    async def list_for_agent(
        self, agent: Agent, limit: int = 50
    ) -> list[tuple[Conversation, int, str]]:
        counts = (
            select(
                ConversationMessage.conversation_id,
                func.count().label("n"),
            )
            .group_by(ConversationMessage.conversation_id)
            .subquery()
        )
        result = await self.db.execute(
            select(Conversation, func.coalesce(counts.c.n, 0))
            .outerjoin(counts, counts.c.conversation_id == Conversation.id)
            .where(Conversation.agent_id == agent.id)
            .order_by(Conversation.created_at.desc())
            .limit(limit)
        )
        rows = []
        for conversation, count in result.all():
            first_user = await self.db.scalar(
                select(ConversationMessage.content)
                .where(
                    ConversationMessage.conversation_id == conversation.id,
                    ConversationMessage.role == "user",
                )
                .order_by(ConversationMessage.created_at)
                .limit(1)
            )
            rows.append((conversation, int(count), (first_user or "")[:120]))
        return rows

    # --- Replies ------------------------------------------------------------

    def _lock_key(self, conversation_id: uuid.UUID) -> str:
        return "conversation-reply:" + str(conversation_id)

    async def begin_reply(self, conversation: Conversation, content: str) -> ConversationMessage:
        """Claims the conversation for one reply and stores the user message.
        Must be called before streaming so a concurrent send gets a clean 409."""
        if (conversation.workflow_state or {}).get("ended"):
            raise ConflictError("This conversation has ended", code="conversation_ended")
        locked = await self.redis.set(
            self._lock_key(conversation.id), "1", nx=True, ex=REPLY_LOCK_SECONDS
        )
        if not locked:
            raise ConflictError("A reply is already being generated", code="reply_in_progress")
        try:
            message = ConversationMessage(
                id=uuid.uuid4(), conversation_id=conversation.id, role="user", content=content
            )
            self.db.add(message)
            await self.db.commit()
            await self.db.refresh(message)
            # End the read transaction the refresh opened: the request session lives until
            # the streamed reply finishes, and must not hold a pooled connection that long.
            await self.db.commit()
            return message
        except BaseException:
            await self.redis.delete(self._lock_key(conversation.id))
            raise

    async def stream_reply(self, conversation: Conversation) -> AsyncIterator[str]:
        """Streams Server-Sent Events: `delta` (text), then `done` or `error`.
        Uses its own database sessions because it outlives the request handler."""
        config = AgentConfig.model_validate(conversation.config_snapshot)
        metrics: dict[str, Any] = {"model": config.llm.model}
        text: list[str] = []
        started = time.perf_counter()
        saved = False
        runtime: ToolRuntime | None = None
        try:
            async with self.sessionmaker() as db:
                credential = (
                    await CredentialRepository(db).get_in_workspace(
                        conversation.workspace_id, config.llm.credential_id
                    )
                    if config.llm.credential_id
                    else None
                )
                history = list(
                    (
                        await db.execute(
                            select(ConversationMessage)
                            .where(ConversationMessage.conversation_id == conversation.id)
                            .order_by(ConversationMessage.created_at, ConversationMessage.id)
                        )
                    ).scalars()
                )
                if credential is None or not config.llm.model:
                    yield sse(
                        "error",
                        {
                            "code": "llm_not_configured",
                            "message": "Choose a language model for this agent first.",
                        },
                    )
                    return
                metrics["provider"] = credential.provider
                llm = CredentialService(db, self.keyring, self.http).llm_for(credential)
                runtime = await load_runtime(
                    self.tools,
                    db,
                    conversation.workspace_id,
                    config.tools,
                    source="chat",
                    conversation_id=conversation.id,
                )
                knowledge = await KnowledgeRuntime.load(
                    self.knowledge,
                    db,
                    conversation.workspace_id,
                    config.knowledge,
                    source="chat",
                    conversation_id=conversation.id,
                )
                workflow: tuple[WorkflowEngine, WorkflowState] | None = None
                if config.workflow.enabled:
                    raw_state = await db.scalar(
                        select(Conversation.workflow_state).where(
                            Conversation.id == conversation.id
                        )
                    )
                    engine = WorkflowEngine(
                        config.workflow,
                        base_prompt=conversation.system_prompt,
                        runtime=runtime,
                        variables=conversation.variables,
                        knowledge=knowledge.passages if knowledge else None,
                    )
                    state = WorkflowState.load(raw_state) if raw_state else engine.new_state()
                    workflow = (engine, state)

            messages = build_messages(conversation.system_prompt, history)
            try:
                async for chunk in self._run_model(
                    llm, config, runtime, messages, metrics, text, workflow, knowledge
                ):
                    yield chunk
            except ProviderError as exc:
                metrics["error"] = {"code": "provider_" + exc.kind.value, "message": exc.message}
            finally:
                if workflow is not None:
                    await self._save_workflow_state(conversation.id, workflow[1])
            metrics["total_ms"] = round((time.perf_counter() - started) * 1000)

            message = await self._save_assistant(conversation.id, "".join(text), metrics)
            saved = True
            await self._record_usage(conversation, metrics)
            if "error" in metrics:
                yield sse("error", metrics["error"] | {"message_id": str(message.id)})
            else:
                yield sse("done", {"message": message_payload(message)})
        finally:
            if not saved and text:
                # Client disconnected mid-stream: keep what was generated.
                metrics["interrupted"] = True
                metrics["total_ms"] = round((time.perf_counter() - started) * 1000)
                try:
                    await self._save_assistant(conversation.id, "".join(text), metrics)
                    await self._record_usage(conversation, metrics)
                except Exception:
                    log.warning("partial_reply_not_saved", conversation_id=str(conversation.id))
            if runtime is not None:
                await runtime.aclose()  # MCP sessions live for one reply
            await self.redis.delete(self._lock_key(conversation.id))

    async def _run_model(
        self,
        llm: LLMProvider,
        config: AgentConfig,
        runtime: ToolRuntime,
        messages: list[ChatMessage],
        metrics: dict[str, Any],
        text: list[str],
        workflow: tuple[WorkflowEngine, WorkflowState] | None = None,
        knowledge: KnowledgeRuntime | None = None,
    ) -> AsyncIterator[str]:
        """Streams the model reply. When it calls tools, runs them, sends the
        results back and continues, up to MAX_TOOL_ROUNDS times; the last round
        offers no tools so the model has to answer. In workflow conversations each
        round uses the current step's prompt and functions; a step exit moves the
        conversation on, and reaching an End node finishes the reply."""
        started = time.perf_counter()
        tool_log: list[dict[str, Any]] = []
        if workflow is not None and workflow[0].workflow.check_steps:
            engine, state = workflow
            turns = [
                (m.role, m.content)
                for m in messages[1:]
                if m.role in ("user", "assistant") and m.content != OPENING_TEXT
            ]
            check = await check_step(llm, config.llm.model or "", engine, state, turns)
            metrics["step_check_ms"] = check.duration_ms
            for key, count in (
                ("input_tokens", check.input_tokens),
                ("output_tokens", check.output_tokens),
            ):
                if count:
                    metrics[key] = (metrics.get(key) or 0) + count
            if check.function is not None:
                moved = await engine.transition(state, check.function, check.details)
                if moved.ok:
                    metrics.setdefault("workflow", []).extend(e["name"] for e in moved.entered)
                    yield self._workflow_event(engine, state, moved)
                    if moved.ended:
                        metrics["workflow_ended"] = True
                        if moved.closing:
                            text.append(moved.closing)
                            yield sse("delta", {"text": moved.closing})
                        return
        base_system = messages[0].content
        if knowledge is not None and knowledge.always:
            question = last_user_text(
                (m.role, m.content) for m in messages[1:] if m.role in ("user", "assistant")
            )
            if question:
                lookup = await knowledge.lookup(question)
                metrics["retrieval_ms"] = lookup.duration_ms
                metrics["sources"] = lookup.sources
                yield sse("sources", {"sources": lookup.sources, "duration_ms": lookup.duration_ms})
                block = knowledge.reference_block(lookup)
                last = max(i for i, m in enumerate(messages) if m.role == "user")
                if block:
                    messages[last] = ChatMessage(
                        "user", with_reference(messages[last].content, block)
                    )
        for round_number in range(MAX_TOOL_ROUNDS + 1):
            last_round = round_number == MAX_TOOL_ROUNDS
            if workflow is not None:
                engine, state = workflow
                messages[0] = ChatMessage("system", engine.system_prompt(state))
                offered = () if last_round else engine.tool_specs(state)
            else:
                messages[0] = ChatMessage("system", base_system)
                offered = () if last_round or not runtime else runtime.specs
            if knowledge is not None and not knowledge.always and not last_round:
                offered = (*offered, knowledge.spec)
            request = ChatRequest(
                model=config.llm.model or "",
                messages=messages,
                temperature=config.llm.temperature,
                max_tokens=config.llm.max_tokens,
                tools=offered,
            )
            calls: list[ToolCall] = []
            round_text: list[str] = []
            async for event in llm.stream_chat(request):
                if isinstance(event, TextDelta):
                    if "ttft_ms" not in metrics:
                        metrics["ttft_ms"] = round((time.perf_counter() - started) * 1000)
                    round_text.append(event.text)
                    text.append(event.text)
                    yield sse("delta", {"text": event.text})
                elif isinstance(event, ToolCall):
                    calls.append(event)
                elif isinstance(event, Usage):
                    for key, value in (
                        ("input_tokens", event.input_tokens),
                        ("output_tokens", event.output_tokens),
                    ):
                        if value is not None:
                            metrics[key] = (metrics.get(key) or 0) + value
                elif isinstance(event, Reasoning):
                    metrics["reasoning_chars"] = metrics.get("reasoning_chars", 0) + event.chars
                elif isinstance(event, Finish):
                    metrics["finish_reason"] = event.reason
            if not calls or not offered:
                break
            if round_text and not "".join(round_text).endswith((" ", "\n")):
                text.append(" ")  # keep sentences from separate rounds apart
            messages.append(ChatMessage("assistant", "".join(round_text), tool_calls=tuple(calls)))
            for call in calls:
                if knowledge is not None and call.name == KNOWLEDGE_FUNCTION:
                    query = str(call.arguments.get("query") or "")
                    yield sse(
                        "tool_call", {"id": call.id, "name": call.name, "arguments": call.arguments}
                    )
                    found = await knowledge.lookup(query)
                    entry = {
                        "id": call.id,
                        "name": call.name,
                        "status": "ok" if found.error is None else "unavailable",
                        "duration_ms": found.duration_ms,
                        "execution_id": None,
                    }
                    tool_log.append(entry)
                    metrics["tools"] = tool_log
                    metrics["tool_ms"] = sum(t["duration_ms"] for t in tool_log)
                    metrics["sources"] = metrics.get("sources", []) + found.sources
                    yield sse("tool_result", entry)
                    yield sse(
                        "sources", {"sources": found.sources, "duration_ms": found.duration_ms}
                    )
                    messages.append(
                        ChatMessage(
                            "tool", knowledge.tool_text(found), tool_call_id=call.id, name=call.name
                        )
                    )
                    continue
                if workflow is not None and workflow[0].is_transition(workflow[1], call.name):
                    closing = self._transition(workflow, call, messages, metrics)
                    async for chunk in closing:
                        if chunk is None:
                            return  # the workflow reached an End node
                        if chunk.startswith("event: delta"):
                            text.append(_delta_text(chunk))
                        yield chunk
                    continue
                if workflow is not None and not workflow[0].allows_tool(workflow[1], call.name):
                    messages.append(
                        ChatMessage(
                            "tool",
                            "That tool is not available in this step.",
                            tool_call_id=call.id,
                            name=call.name,
                        )
                    )
                    continue
                yield sse(
                    "tool_call", {"id": call.id, "name": call.name, "arguments": call.arguments}
                )
                result = await runtime.execute(call.name, call.arguments, call.raw_arguments)
                entry = {
                    "id": call.id,
                    "name": call.name,
                    "status": result.outcome.status.value,
                    "duration_ms": result.duration_ms,
                    "execution_id": str(result.execution_id) if result.execution_id else None,
                }
                tool_log.append(entry)
                metrics["tools"] = tool_log
                metrics["tool_ms"] = sum(t["duration_ms"] for t in tool_log)
                yield sse("tool_result", entry)
                messages.append(
                    ChatMessage(
                        "tool", result.outcome.content, tool_call_id=call.id, name=call.name
                    )
                )

    @staticmethod
    def _workflow_event(engine: WorkflowEngine, state: WorkflowState, result: StepResult) -> str:
        current = engine.step(state)
        return sse(
            "workflow",
            {
                "ok": result.ok,
                "entered": result.entered,
                "node": {"id": current.id, "name": current.name} if current else None,
                "ended": result.ended,
                "variables": state.variables,
            },
        )

    async def _transition(
        self,
        workflow: tuple[WorkflowEngine, WorkflowState],
        call: ToolCall,
        messages: list[ChatMessage],
        metrics: dict[str, Any],
    ) -> AsyncIterator[str | None]:
        """Applies a step exit the model called. Yields SSE chunks; yields None when
        the conversation ended (after streaming the closing line, if any)."""
        engine, state = workflow
        result = await engine.transition(state, call.name, call.arguments)
        metrics.setdefault("workflow", []).extend(e["name"] for e in result.entered)
        yield self._workflow_event(engine, state, result)
        messages.append(ChatMessage("tool", result.message, tool_call_id=call.id, name=call.name))
        if result.ended:
            metrics["workflow_ended"] = True
            if result.closing:
                yield sse("delta", {"text": result.closing})
            yield None

    async def _record_usage(self, conversation: Conversation, metrics: dict[str, Any]) -> None:
        """Model tokens of one reply (including the workflow step check)."""
        llm = conversation.config_snapshot.get("llm") or {}
        await save_usage(
            self.sessionmaker,
            [
                usage_event(
                    workspace_id=conversation.workspace_id,
                    kind="llm",
                    source="chat",
                    provider=str(metrics.get("provider") or "unknown"),
                    credential_id=snapshot_credential(conversation.config_snapshot, "llm"),
                    agent_id=conversation.agent_id,
                    conversation_id=conversation.id,
                    model=llm.get("model"),
                    input_tokens=int(metrics.get("input_tokens") or 0),
                    output_tokens=int(metrics.get("output_tokens") or 0),
                )
            ],
        )

    async def _save_assistant(
        self, conversation_id: uuid.UUID, content: str, metrics: dict[str, Any]
    ) -> ConversationMessage:
        async with self.sessionmaker() as db:
            message = ConversationMessage(
                id=uuid.uuid4(),
                conversation_id=conversation_id,
                role="assistant",
                content=content,
                metrics=metrics,
            )
            db.add(message)
            await db.commit()
            await db.refresh(message)
            return message
