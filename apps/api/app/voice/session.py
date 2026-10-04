"""Runs one real-time voice conversation over a WebSocket.

Pipeline:  mic -> STT -> user turn (Silero VAD) -> LLM -> TTS -> speaker
                                                     (-> recorder) -> assistant context
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import uuid
import wave
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from functools import partial
from typing import Any

from fastapi import WebSocket
from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import EndFrame, Frame, FunctionCallResultProperties, TTSSpeakFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.dtmf_aggregator import DTMFAggregator
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.services.llm_service import FunctionCallParams
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)
from pipecat.turns.user_mute.always_user_mute_strategy import AlwaysUserMuteStrategy
from pipecat.workers.runner import WorkerRunner
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.config import AgentConfig
from app.agents.messages import OPENING_CALL
from app.core.logging import get_logger
from app.knowledge.runtime import FUNCTION as KNOWLEDGE_FUNCTION
from app.knowledge.runtime import (
    KnowledgeRuntime,
    last_user_text,
    strip_reference,
    with_reference,
)
from app.models import Conversation, ConversationMessage
from app.providers.interfaces import LLMProvider, ToolSpec
from app.storage import RecordingStore, S3Error
from app.tools.runtime import ToolRuntime
from app.usage.recorder import save_usage, snapshot_credential, usage_event
from app.voice.context import MergeUserTurns, TurnGate
from app.voice.protocol import INPUT_SAMPLE_RATE, OUTPUT_SAMPLE_RATE, VoiceSerializer, event
from app.voice.services import VoiceServices
from app.voice.turns import TurnObserver, TurnTracker
from app.webhooks.events import emit
from app.workflows.checker import check_step
from app.workflows.engine import StepResult, WorkflowEngine, WorkflowState

log = get_logger(__name__)

TRANSFER_FUNCTION = "transfer_call"
TRANSFER_SPEC = ToolSpec(
    TRANSFER_FUNCTION,
    "Transfer the caller to a person. Use it when the caller asks for a human, or when you "
    "cannot help and a person could. Do not use it for questions you can answer.",
    {
        "type": "object",
        "properties": {"reason": {"type": "string", "description": "Why, in a few words"}},
        "required": ["reason"],
    },
)
TRANSFER_NOTE = (
    "\n\n## Transfer to a person\nIf the caller asks for a person (a human, an agent, "
    "staff, a manager) or you cannot help them, call transfer_call right away. Do not "
    "refuse and do not ask them to stay with you."
)
# Longest wait for the transfer message to be spoken before moving the call.
TRANSFER_SPEECH_SECONDS = 12.0
KEYPAD_SECONDS = 2.0
KEYPAD_PREFIX = "Keypad: "
PHONE_NOTE = (
    "\n\n## Phone keypad\nThis is a phone call. When the caller presses keys you receive "
    '"Keypad: " followed by the digits (for example a menu choice or an account number).'
)


def wav_bytes(pcm: bytes, sample_rate: int, channels: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buffer.getvalue()


class VoiceSession:
    def __init__(
        self,
        *,
        websocket: WebSocket,
        conversation: Conversation,
        greeting: str | None,
        services: VoiceServices,
        sessionmaker: async_sessionmaker[AsyncSession],
        recordings: RecordingStore,
        max_seconds: int,
        tools: ToolRuntime | None = None,
        check_llm: LLMProvider | None = None,
        knowledge: KnowledgeRuntime | None = None,
        serializer: FrameSerializer | None = None,
        audio_packet_bytes: int | None = None,
        on_hangup: Callable[[], Awaitable[None]] | None = None,
        on_transfer: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        """`serializer` selects the wire protocol: the dashboard's (default) or a
        phone provider's media stream. Phone calls get no dashboard events, and
        `on_hangup` ends the phone call when the agent (not the caller) ends it."""
        self.websocket = websocket
        self.conversation = conversation
        self.config = AgentConfig.model_validate(conversation.config_snapshot)
        self.greeting = greeting
        self.services = services
        self.sessionmaker = sessionmaker
        self.recordings = recordings
        self.max_seconds = max_seconds
        self.worker: PipelineWorker | None = None
        self.started = datetime.now(UTC)
        self.tools = tools
        self.tracker: TurnTracker | None = None
        self.workflow: tuple[WorkflowEngine, WorkflowState] | None = None
        self.check_llm = check_llm
        self.knowledge = knowledge
        self._workflow_lock = asyncio.Lock()
        self.serializer = serializer
        self.send_events = serializer is None
        self.audio_packet_bytes = audio_packet_bytes
        self.on_hangup = on_hangup
        # Phone calls: hands the caller to a person (the provider moves the call).
        self.on_transfer = on_transfer if self.config.phone.transfer_number else None
        self.transferred_to: str | None = None
        self.caller_left = False
        self.agent_ended = False  # workflow end or time limit: hang up the phone call
        if self.config.workflow.enabled:
            engine = WorkflowEngine(
                self.config.workflow,
                base_prompt=conversation.system_prompt,
                runtime=tools,
                variables=conversation.variables,
                knowledge=knowledge.passages if knowledge else None,
            )
            raw = conversation.workflow_state
            self.workflow = (engine, WorkflowState.load(raw) if raw else engine.new_state())

    async def _send(self, kind: str, data: dict[str, Any]) -> None:
        if self.worker is not None and self.send_events:
            await self.worker.queue_frame(event(kind, data))

    async def _save(self, role: str, content: str, metrics: dict[str, Any]) -> None:
        async with self.sessionmaker() as db:
            db.add(
                ConversationMessage(
                    id=uuid.uuid4(),
                    conversation_id=self.conversation.id,
                    role=role,
                    content=content,
                    metrics=metrics,
                )
            )
            await db.commit()

    def _user_spoke(self) -> None:
        if self.tools is not None:
            self.tools.next_turn()

    async def _transfer(self, params: FunctionCallParams) -> None:
        """Says the transfer message, waits until it has been heard, then asks the
        phone provider to connect the caller to the transfer number."""
        number = self.config.phone.transfer_number
        if self.on_transfer is None or number is None or self.worker is None:
            await params.result_callback("Transferring is not available on this call.")
            return
        message = self.config.phone.transfer_message
        await params.result_callback(
            "Transferring the caller now.", properties=FunctionCallResultProperties(run_llm=False)
        )
        await self._save("assistant", message, {"kind": "transfer"})
        if self.tracker is not None:
            self.tracker.bot_stopped.clear()
        await self.worker.queue_frames([TTSSpeakFrame(message, append_to_context=True)])
        if self.tracker is not None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.tracker.bot_stopped.wait(), TRANSFER_SPEECH_SECONDS)
        try:
            await self.on_transfer(number)
        except Exception as exc:
            log.warning(
                "transfer_failed", conversation_id=str(self.conversation.id), error=str(exc)
            )
            sorry = "I am sorry, I could not transfer the call. How else can I help?"
            await self._save("assistant", sorry, {"kind": "transfer_failed"})
            await self.worker.queue_frames([TTSSpeakFrame(sorry, append_to_context=True)])
            return
        self.transferred_to = number
        log.info("call_transferred", conversation_id=str(self.conversation.id))
        await self.worker.queue_frames([EndFrame()])

    async def _call_tool(self, params: FunctionCallParams) -> None:
        """Runs one model tool call: a workflow step exit, or a tool through the
        sandboxed executor."""
        if params.function_name == TRANSFER_FUNCTION:
            await self._transfer(params)
            return
        if params.function_name == KNOWLEDGE_FUNCTION and self.knowledge is not None:
            await self._search_tool(params)
            return
        if self.workflow is not None and self.workflow[0].is_transition(
            self.workflow[1], params.function_name
        ):
            await self._transition(params)
            return
        runtime, tracker = self.tools, self.tracker
        if (
            runtime is None
            or tracker is None
            or (
                self.workflow is not None
                and not self.workflow[0].allows_tool(self.workflow[1], params.function_name)
            )
        ):
            await params.result_callback("That tool is not available now.")
            return
        arguments = dict(params.arguments)
        tracker.tool_started()
        await self._send("tool_call", {"name": params.function_name, "arguments": arguments})
        result = await runtime.execute(params.function_name, arguments)
        entry = {
            "name": result.function,
            "status": result.outcome.status.value,
            "duration_ms": result.duration_ms,
            "execution_id": str(result.execution_id) if result.execution_id else None,
        }
        tracker.tool_finished(entry)
        await self._send("tool_result", entry)
        await params.result_callback(result.outcome.content)

    async def _transition(self, params: FunctionCallParams) -> None:
        """A step exit the model called: move the workflow on, then swap the prompt
        and functions in the live context (the next model turn already uses
        them). At an End node the closing line is spoken and the call ends."""
        if self.workflow is None:
            return
        engine, state = self.workflow
        async with self._workflow_lock:
            result = await engine.transition(state, params.function_name, dict(params.arguments))
        await self._after_transition(result)
        if result.ended:
            await params.result_callback(
                result.message, properties=FunctionCallResultProperties(run_llm=False)
            )
            await self._end_with(result.closing)
            return
        if result.ok:
            self._apply_step(params.context)
        await params.result_callback(result.message)

    async def _save_workflow_state(self) -> None:
        if self.workflow is None:
            return
        async with self.sessionmaker() as db:
            await db.execute(
                update(Conversation)
                .where(Conversation.id == self.conversation.id)
                .values(workflow_state=self.workflow[1].dump())
            )
            await db.commit()

    async def _before_model(self, context: LLMContext) -> bool:
        """Before each model turn: the workflow step check, then the knowledge
        lookup with the latest words of the caller (prompt updated in place)."""
        if not await self._gate(context):
            return False
        if self.knowledge is None or not self.knowledge.always or self.tracker is None:
            return True
        question = last_user_text(
            (str(m.get("role")), str(m.get("content")))
            for m in context.messages
            if isinstance(m, dict) and isinstance(m.get("content"), str)
        )
        if not question:
            return True
        lookup = await self.knowledge.lookup(question)
        self.tracker.knowledge_done(lookup.duration_ms, lookup.sources)
        await self._send("sources", {"sources": lookup.sources, "duration_ms": lookup.duration_ms})
        # Passages go on the latest caller message (earlier ones are removed), so the
        # rest of the context stays unchanged and the model can reuse its prompt cache.
        block = self.knowledge.reference_block(lookup)
        messages: list[Any] = [
            {**m, "content": strip_reference(str(m["content"]))}
            if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("content"), str)
            else m
            for m in context.messages
        ]
        users = [
            i
            for i, m in enumerate(messages)
            if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("content"), str)
        ]
        if block and users:
            last = messages[users[-1]]
            messages[users[-1]] = {**last, "content": with_reference(str(last["content"]), block)}
        context.set_messages(messages)
        return True

    async def _search_tool(self, params: FunctionCallParams) -> None:
        """The model called search_knowledge (knowledge "tool" mode)."""
        if self.knowledge is None:
            await params.result_callback("The knowledge base is not available.")
            return
        query = str(dict(params.arguments).get("query") or "")
        await self._send("tool_call", {"name": KNOWLEDGE_FUNCTION, "arguments": {"query": query}})
        found = await self.knowledge.lookup(query)
        entry = {
            "name": KNOWLEDGE_FUNCTION,
            "status": "ok" if found.error is None else "unavailable",
            "duration_ms": found.duration_ms,
            "execution_id": None,
        }
        if self.tracker is not None:
            self.tracker.tool_started()
            self.tracker.tool_finished(entry)
        await self._send("tool_result", entry)
        await self._send("sources", {"sources": found.sources, "duration_ms": found.duration_ms})
        await params.result_callback(self.knowledge.tool_text(found))

    async def _gate(self, context: LLMContext) -> bool:
        """Workflow step check before a model turn: may move to another step (the
        new prompt and functions are applied to the context) or end the call."""
        if self.workflow is None or self.check_llm is None or self.tracker is None:
            return True
        engine, state = self.workflow
        if not engine.workflow.check_steps or engine.step(state) is None:
            return True
        turns = [
            (str(m.get("role")), str(m.get("content")))
            for m in context.messages
            if isinstance(m, dict)
            and m.get("role") in ("user", "assistant")
            and isinstance(m.get("content"), str)
            and m.get("content") != OPENING_CALL
        ]
        check = await check_step(self.check_llm, self.config.llm.model or "", engine, state, turns)
        self.tracker.check_done(check.duration_ms)
        log.info(
            "workflow_step_check",
            conversation_id=str(self.conversation.id),
            duration_ms=check.duration_ms,
            exit=check.function,
            error=check.error,
        )
        if check.function is None:
            return True
        async with self._workflow_lock:
            result = await engine.transition(state, check.function, check.details)
        if not result.ok:
            return True
        await self._after_transition(result)
        if result.ended:
            await self._end_with(result.closing)
            return False
        self._apply_step(context)
        return True

    async def _after_transition(self, result: StepResult) -> None:
        if self.workflow is None:
            return
        engine, state = self.workflow
        current = engine.step(state)
        await self._send(
            "workflow",
            {
                "ok": result.ok,
                "entered": result.entered,
                "node": {"id": current.id, "name": current.name} if current else None,
                "ended": result.ended,
            },
        )
        if result.ok:
            await self._save_workflow_state()

    def _apply_step(self, context: LLMContext) -> None:
        """Swaps the system prompt and functions for the current step."""
        messages = list(context.messages)
        if messages and isinstance(messages[0], dict) and messages[0].get("role") == "system":
            messages[0] = {"role": "system", "content": self._system_prompt()}
            context.set_messages(messages)
        context.set_tools(self._tool_schemas() or [])

    async def _end_with(self, closing: str | None) -> None:
        self.agent_ended = True
        await self._send("ended", {"reason": "workflow_end"})
        frames: list[Frame] = []
        if closing:
            # Spoken as-is (no model turn), so show and store it here.
            await self._send("bot_text", {"text": closing})
            await self._save("assistant", closing, {"kind": "workflow_end"})
            frames.append(TTSSpeakFrame(closing, append_to_context=True))
        frames.append(EndFrame())
        if self.worker is not None:
            await self.worker.queue_frames(frames)

    def _system_prompt(self) -> str:
        if self.workflow is not None:
            prompt = self.workflow[0].system_prompt(self.workflow[1])
        else:
            prompt = self.conversation.system_prompt
        if self.serializer is not None and self.config.phone.keypad:
            prompt += PHONE_NOTE
        if self.on_transfer is not None:
            prompt += TRANSFER_NOTE
        return prompt

    def _initial_messages(self) -> list[Any]:
        """The greeting is a real assistant turn (see app.agents.messages), added
        here because the spoken greeting can be cut short by the caller."""
        messages: list[Any] = [{"role": "system", "content": self._system_prompt()}]
        if self.greeting:
            messages.append({"role": "user", "content": OPENING_CALL})
            messages.append({"role": "assistant", "content": self.greeting})
        return messages

    def _tool_schemas(self) -> ToolsSchema | None:
        if self.workflow is not None:
            specs = self.workflow[0].tool_specs(self.workflow[1])
        else:
            specs = self.tools.specs if self.tools else ()
        if self.knowledge is not None and not self.knowledge.always:
            specs = (*specs, self.knowledge.spec)
        if self.on_transfer is not None:
            specs = (*specs, TRANSFER_SPEC)
        if not specs:
            return None
        schemas = []
        for spec in specs:
            parameters = dict(spec.parameters)
            schemas.append(
                FunctionSchema(
                    name=spec.name,
                    description=spec.description,
                    properties=dict(parameters.get("properties") or {}),
                    required=list(parameters.get("required") or []),
                    handler=self._call_tool,
                )
            )
        return ToolsSchema(standard_tools=schemas)

    def _pipeline(
        self, transport: FastAPIWebsocketTransport, recorder: AudioBufferProcessor | None
    ) -> Pipeline:
        tools = self._tool_schemas()
        messages = self._initial_messages()
        context = LLMContext(messages=messages, tools=tools) if tools else LLMContext(messages)
        user_params = LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=self.config.turn.stop_secs))
        )
        if not self.config.turn.allow_interruptions:
            user_params.user_mute_strategies = [AlwaysUserMuteStrategy()]
        aggregators = LLMContextAggregatorPair(context, user_params=user_params)
        processors: list[Any] = [transport.input(), self.services.stt]
        if self.serializer is not None and self.config.phone.keypad:
            # Phone keypad presses become "Keypad: 123" user messages (# sends at once).
            processors.append(DTMFAggregator(timeout=KEYPAD_SECONDS, prefix=KEYPAD_PREFIX))
        processors += [
            aggregators.user(),
            MergeUserTurns(),
            TurnGate(self._before_model),
            self.services.llm,
            self.services.tts,
            transport.output(),
        ]
        if recorder is not None:
            processors.append(recorder)
        processors.append(aggregators.assistant())
        return Pipeline(processors)

    async def run(self) -> None:
        transport = FastAPIWebsocketTransport(
            websocket=self.websocket,
            params=FastAPIWebsocketParams(
                audio_in_enabled=True,
                audio_out_enabled=True,
                audio_in_sample_rate=INPUT_SAMPLE_RATE,
                audio_out_sample_rate=OUTPUT_SAMPLE_RATE,
                add_wav_header=False,
                serializer=self.serializer or VoiceSerializer(),
                fixed_audio_packet_size=self.audio_packet_bytes,
                allowed_origins=[],  # the route already verified the Origin header
                session_timeout=self.max_seconds,
            ),
        )
        recorder = (
            AudioBufferProcessor(sample_rate=OUTPUT_SAMPLE_RATE, num_channels=2)
            if self.config.recording
            else None
        )
        tracker = TurnTracker(
            wait_secs=self.config.turn.stop_secs,
            send=self._send,
            save=self._save,
            model=self.config.llm.model,
            on_user_speech=self._user_spoke,
        )
        self.tracker = tracker
        self.worker = PipelineWorker(
            self._pipeline(transport, recorder),
            params=PipelineParams(
                audio_in_sample_rate=INPUT_SAMPLE_RATE,
                audio_out_sample_rate=OUTPUT_SAMPLE_RATE,
                enable_metrics=True,
                enable_usage_metrics=True,
            ),
            observers=[TurnObserver(tracker)],
            idle_timeout_secs=300,
        )
        worker = self.worker
        recording: list[bytes] = []

        @transport.event_handler("on_client_connected")
        async def on_connected(_transport: Any, _ws: Any) -> None:
            await self._send(
                "ready",
                {
                    "conversation_id": str(self.conversation.id),
                    "input_sample_rate": INPUT_SAMPLE_RATE,
                    "output_sample_rate": OUTPUT_SAMPLE_RATE,
                    "services": self.services.summary,
                    "recording": recorder is not None,
                    "tools": [spec.name for spec in self.tools.specs] if self.tools else [],
                },
            )
            if recorder is not None:
                await recorder.start_recording()
            if self.greeting:
                frames: list[Frame] = [TTSSpeakFrame(self.greeting, append_to_context=False)]
                await worker.queue_frames(frames)

        @transport.event_handler("on_client_disconnected")
        async def on_disconnected(_transport: Any, _ws: Any) -> None:
            self.caller_left = True
            await worker.cancel(reason="client disconnected")

        @transport.event_handler("on_session_timeout")
        async def on_timeout(_transport: Any, _ws: Any) -> None:
            self.agent_ended = True
            await self._send("ended", {"reason": "time_limit"})
            await worker.cancel(reason="session time limit")

        if recorder is not None:

            @recorder.event_handler("on_audio_data")
            async def on_audio(
                _processor: Any, audio: bytes, sample_rate: int, channels: int
            ) -> None:
                if audio:
                    recording.append(wav_bytes(audio, sample_rate, channels))

        try:
            runner = WorkerRunner(handle_sigint=False)
            await runner.add_workers(worker)
            await runner.run()
        finally:
            if recorder is not None:
                try:
                    await recorder.stop_recording()
                except Exception:  # best effort; the pipeline may already be gone
                    log.debug("recorder_stop_failed")
            await tracker.finish()
            await self._meter(tracker)
            if (
                self.on_hangup is not None
                and self.transferred_to is None
                and (self.agent_ended or not self.caller_left)
            ):
                try:
                    await self.on_hangup()
                except Exception:  # the call may already be gone
                    log.warning("hangup_failed", conversation_id=str(self.conversation.id))
            if self.tools is not None:
                await self.tools.aclose()  # MCP sessions live for one call
            await self._finalize(recording[-1] if recording else None)

    async def _meter(self, tracker: TurnTracker) -> None:
        """Usage of the whole session: model tokens, transcribed audio and
        spoken characters, charged to the agent's credentials."""
        usage = tracker.usage
        services = self.services
        snapshot = self.conversation.config_snapshot
        source = "voice" if self.send_events else "phone"
        session_seconds = (datetime.now(UTC) - self.started).total_seconds()
        stt_provider = services.providers.get("stt", "unknown")
        # Streaming recognizers bill the whole stream; others the speech sent.
        if stt_provider == "deepgram":
            stt_seconds = session_seconds
        else:
            stt_seconds = usage.stt_seconds or usage.speech_seconds
        event = partial(
            usage_event,
            workspace_id=self.conversation.workspace_id,
            source=source,
            agent_id=self.conversation.agent_id,
            conversation_id=self.conversation.id,
        )
        await save_usage(
            self.sessionmaker,
            [
                event(
                    kind="llm",
                    provider=services.providers.get("llm", "unknown"),
                    credential_id=snapshot_credential(snapshot, "llm"),
                    model=services.models.get("llm"),
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    requests=tracker.turns,
                ),
                event(
                    kind="stt",
                    provider=stt_provider,
                    credential_id=snapshot_credential(snapshot, "stt"),
                    model=services.models.get("stt"),
                    seconds=stt_seconds,
                    estimated=not usage.stt_seconds and stt_provider != "deepgram",
                ),
                event(
                    kind="tts",
                    provider=services.providers.get("tts", "unknown"),
                    credential_id=snapshot_credential(snapshot, "voice"),
                    model=services.models.get("tts"),
                    characters=usage.tts_characters,
                ),
            ],
        )

    async def _finalize(self, wav: bytes | None) -> None:
        path: str | None = None
        if wav:
            try:
                path = await self.recordings.save(
                    self.conversation.workspace_id, self.conversation.id, wav
                )
            except S3Error as exc:
                log.error(
                    "recording_not_saved", conversation_id=str(self.conversation.id), error=str(exc)
                )
        async with self.sessionmaker() as db:
            await db.execute(
                update(Conversation)
                .where(Conversation.id == self.conversation.id)
                .values(ended_at=datetime.now(UTC), recording_path=path)
            )
            messages = await db.scalar(
                select(func.count())
                .select_from(ConversationMessage)
                .where(ConversationMessage.conversation_id == self.conversation.id)
            )
            await emit(
                db,
                self.conversation.workspace_id,
                "conversation.ended",
                {
                    "conversation_id": str(self.conversation.id),
                    "agent_id": str(self.conversation.agent_id),
                    "channel": self.conversation.channel,
                    "duration_seconds": round((datetime.now(UTC) - self.started).total_seconds()),
                    "messages": int(messages or 0),
                    "recording": path is not None,
                    "ended_by": "agent" if self.agent_ended else "caller",
                },
            )
            await db.commit()
        log.info(
            "voice_session_ended",
            conversation_id=str(self.conversation.id),
            seconds=round((datetime.now(UTC) - self.started).total_seconds()),
            recorded=path is not None,
        )
