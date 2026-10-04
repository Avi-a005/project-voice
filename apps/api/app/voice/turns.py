"""Per-turn timing and transcripts for a voice session.

Stage timings for every agent reply (all milliseconds):

* ``wait_ms``        silence the agent waits before deciding you finished (configured)
* ``stt_ms``         end of speech detected -> final transcript
* ``llm_ms``         model request started -> first word of the reply
* ``tts_ms``         first word of the reply -> first synthesized audio (includes
                     waiting for the first complete sentence)
* ``response_ms``    end of speech detected -> agent audio starts playing
* ``voice_to_voice_ms`` = wait_ms + response_ms: from the moment you stop
                     talking until you hear the agent (what a caller perceives)
* ``tool_ms``        time spent in tool calls answered by this reply, with each
                     call listed under ``tools``
* ``check_ms``       workflow step check before the reply (one short model call)
* ``retrieval_ms``   knowledge search before the reply, with the passages under ``sources``
* ``after_tool``     this reply answers from tool results after the agent already
                     spoke (e.g. "One moment"); its times still start when you
                     stopped talking, so they include the first reply and the tool
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    MetricsFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.metrics.metrics import (
    LLMUsageMetricsData,
    STTUsageMetricsData,
    TTSUsageMetricsData,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.processors.frame_processor import FrameDirection

from app.core.logging import get_logger
from app.core.telemetry import REPLY_LATENCY, span_between

log = get_logger(__name__)

EventSink = Callable[[str, dict[str, Any]], Awaitable[None]]
MessageSink = Callable[[str, str, dict[str, Any]], Awaitable[None]]


def _ms(start: float | None, end: float | None) -> int | None:
    if start is None or end is None:
        return None
    return max(0, round((end - start) * 1000))


@dataclass
class _Turn:
    # Captured when the reply starts, so later utterances cannot overwrite them.
    vad_stop: float | None = None
    transcript_at: float | None = None
    llm_start: float | None = None
    llm_first: float | None = None
    tts_first: float | None = None
    bot_start: float | None = None
    text: list[str] = field(default_factory=list)
    interrupted: bool = False
    metrics_sent: bool = False
    tools: list[dict[str, Any]] = field(default_factory=list)
    after_tool: bool = False
    check_ms: int | None = None
    retrieval_ms: int | None = None
    sources: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class SessionUsage:
    """Provider usage over a whole voice session (metered at the end)."""

    input_tokens: int = 0
    output_tokens: int = 0
    tts_characters: int = 0
    stt_seconds: float = 0.0  # reported by the speech-to-text service
    speech_seconds: float = 0.0  # caller speech measured by voice detection


class TurnTracker:
    """Consumes pipeline frames (each once) and produces client events,
    transcripts and per-turn metrics."""

    def __init__(
        self,
        *,
        wait_secs: float,
        send: EventSink,
        save: MessageSink,
        model: str | None,
        on_user_speech: Callable[[], None] | None = None,
    ) -> None:
        self.wait_ms = round(wait_secs * 1000)
        # Called for every transcribed user utterance (tool confirmations need it).
        self.on_user_speech = on_user_speech
        # Set each time the agent stops speaking (a transfer waits for its message).
        self.bot_stopped = asyncio.Event()
        self.send = send
        self.save = save
        self.model = model
        self.vad_stop: float | None = None
        self.transcript_at: float | None = None
        self.user_text: list[str] = []
        self.turn: _Turn | None = None
        self.turns = 0
        # Tool calls in flight, and finished ones not yet attached to a reply.
        self.tools_running = 0
        self.pending_tools: list[dict[str, Any]] = []
        # A spoken reply used tools and the user has not spoken since.
        self.tool_reply_spoken = False
        self.pending_check_ms: int | None = None
        self.pending_retrieval: tuple[int, list[dict[str, Any]]] | None = None
        self.usage = SessionUsage()
        self._speech_started: float | None = None

    def check_done(self, duration_ms: int) -> None:
        self.pending_check_ms = duration_ms

    def knowledge_done(self, duration_ms: int, sources: list[dict[str, Any]]) -> None:
        self.pending_retrieval = (duration_ms, sources)

    def tool_started(self) -> None:
        self.tools_running += 1

    def tool_finished(self, entry: dict[str, Any]) -> None:
        self.tools_running = max(0, self.tools_running - 1)
        if self.turn is not None and self.turn.bot_start is None:
            self.turn.tools.append(entry)
        else:
            self.pending_tools.append(entry)

    def _meter(self, frame: MetricsFrame) -> None:
        for data in frame.data:
            if isinstance(data, LLMUsageMetricsData):
                self.usage.input_tokens += data.value.prompt_tokens or 0
                self.usage.output_tokens += data.value.completion_tokens or 0
            elif isinstance(data, TTSUsageMetricsData):
                self.usage.tts_characters += data.value or 0
            elif isinstance(data, STTUsageMetricsData):
                self.usage.stt_seconds += data.value.audio_seconds or 0.0

    async def handle(self, frame: Frame, now: float) -> None:
        if isinstance(frame, MetricsFrame):
            self._meter(frame)
        elif isinstance(frame, VADUserStartedSpeakingFrame):
            self._speech_started = now
        if isinstance(frame, VADUserStoppedSpeakingFrame) and self._speech_started is not None:
            self.usage.speech_seconds += max(0.0, now - self._speech_started)
            self._speech_started = None
        if isinstance(frame, UserStartedSpeakingFrame):
            # A new utterance: forget timestamps of the previous one.
            self.vad_stop = None
            self.transcript_at = None
            self.tool_reply_spoken = False
            await self.send("user_started_speaking", {})
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self.vad_stop = now
        elif isinstance(frame, UserStoppedSpeakingFrame):
            await self.send("user_stopped_speaking", {})
        elif isinstance(frame, TranscriptionFrame) and frame.text.strip():
            self.transcript_at = now
            self.user_text.append(frame.text.strip())
            if self.on_user_speech is not None:
                self.on_user_speech()
            await self.send("transcript", {"role": "user", "text": frame.text.strip()})
        elif isinstance(frame, LLMFullResponseStartFrame):
            if (
                self.turn is not None
                and self.turn.bot_start is None
                and (self.turn.tools or self.tools_running)
            ):
                return  # the model continues the same reply after its tool calls
            await self._close_turn(
                interrupted=self.turn is not None and self.turn.bot_start is None
            )
            text = " ".join(self.user_text).strip()
            self.user_text = []
            if text:
                await self.save("user", text, {})
            self.turn = _Turn(
                vad_stop=self.vad_stop,
                transcript_at=self.transcript_at,
                llm_start=now,
                tools=self.pending_tools,
                after_tool=bool(self.pending_tools) or self.tool_reply_spoken,
                check_ms=self.pending_check_ms,
                retrieval_ms=self.pending_retrieval[0] if self.pending_retrieval else None,
                sources=self.pending_retrieval[1] if self.pending_retrieval else [],
            )
            self.pending_check_ms = None
            self.pending_retrieval = None
            self.pending_tools = []
        elif isinstance(frame, LLMTextFrame) and self.turn is not None:
            if self.turn.llm_first is None:
                self.turn.llm_first = now
            self.turn.text.append(frame.text)
            await self.send("bot_text", {"text": frame.text})
        elif isinstance(frame, TTSAudioRawFrame) and self.turn is not None:
            if self.turn.tts_first is None and self.turn.llm_start is not None:
                self.turn.tts_first = now
        elif isinstance(frame, BotStartedSpeakingFrame):
            await self.send("bot_started_speaking", {})
            if self.turn is not None and self.turn.bot_start is None:
                self.turn.bot_start = now
                await self.send("turn_metrics", self.metrics(self.turn))
                self.turn.metrics_sent = True
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self.bot_stopped.set()
            await self.send("bot_stopped_speaking", {})
            if self.turn is not None and self.turn.bot_start is not None:
                await self._close_turn(interrupted=False)
        elif isinstance(frame, InterruptionFrame) and self.turn is not None:
            await self._close_turn(interrupted=True)
        elif isinstance(frame, LLMFullResponseEndFrame):
            pass  # the turn closes when its audio finishes or is interrupted

    def metrics(self, turn: _Turn) -> dict[str, Any]:
        response_ms = _ms(turn.vad_stop, turn.bot_start)
        stt_ms = _ms(turn.vad_stop, turn.transcript_at)
        return (
            {
                "kind": "voice",
                "model": self.model,
                "wait_ms": self.wait_ms,
                "stt_ms": stt_ms,
                "llm_ms": _ms(turn.llm_start, turn.llm_first),
                "tts_ms": _ms(turn.llm_first, turn.tts_first),
                "response_ms": response_ms,
                "voice_to_voice_ms": None if response_ms is None else self.wait_ms + response_ms,
                # The client renders "first word" like the text playground.
                "ttft_ms": _ms(turn.llm_start, turn.llm_first),
            }
            | (
                {"tools": list(turn.tools), "tool_ms": sum(t["duration_ms"] for t in turn.tools)}
                if turn.tools
                else {}
            )
            | ({"after_tool": True} if turn.after_tool else {})
            | ({"check_ms": turn.check_ms} if turn.check_ms is not None else {})
            | (
                {"retrieval_ms": turn.retrieval_ms, "sources": list(turn.sources)}
                if turn.retrieval_ms is not None
                else {}
            )
        )

    async def _close_turn(self, *, interrupted: bool) -> None:
        turn, self.turn = self.turn, None
        if turn is None:
            return
        if turn.tools and turn.bot_start is not None:
            self.tool_reply_spoken = True
        text = "".join(turn.text).strip()
        if not text:
            return
        metrics = self.metrics(turn)
        if interrupted:
            metrics["interrupted"] = True
        self._observe(turn, metrics)
        self.turns += 1
        await self.save("assistant", text, metrics)

    def _observe(self, turn: _Turn, metrics: dict[str, Any]) -> None:
        """Exports the reply's stage timings as metrics and one trace span."""
        for stage, key in (
            ("stt", "stt_ms"),
            ("llm", "llm_ms"),
            ("tts", "tts_ms"),
            ("voice_to_voice", "voice_to_voice_ms"),
        ):
            value = metrics.get(key)
            if isinstance(value, int):
                REPLY_LATENCY.record(value, {"stage": stage, "model": self.model or ""})
        start = turn.vad_stop or turn.llm_start
        if start is None:
            return
        offset = time.time() - time.monotonic()  # monotonic -> wall clock
        span_between(
            "voice.reply",
            start + offset,
            (turn.bot_start or time.monotonic()) + offset,
            {
                "pv.model": self.model,
                "pv.interrupted": bool(metrics.get("interrupted")),
                **{"pv." + k: v for k, v in metrics.items() if k.endswith("_ms")},
            },
        )

    async def finish(self) -> None:
        await self._close_turn(interrupted=True)


class TurnObserver(BaseObserver):
    """Feeds each frame to the tracker once (frames are pushed between many processors)."""

    def __init__(self, tracker: TurnTracker) -> None:
        super().__init__()
        self.tracker = tracker
        self._seen: set[int] = set()

    async def on_push_frame(self, data: FramePushed) -> None:
        # Broadcast frames (speaking state, interruptions) exist once per direction;
        # counting only downstream copies keeps every event single.
        if data.direction != FrameDirection.DOWNSTREAM:
            return
        frame = data.frame
        if frame.id in self._seen:
            return
        self._seen.add(frame.id)
        if len(self._seen) > 50_000:  # bound memory on long calls
            self._seen.clear()
        try:
            await self.tracker.handle(frame, time.monotonic())
        except Exception:
            # Never let bookkeeping break the call; keep observing later frames.
            log.exception("turn_tracking_failed", frame=type(frame).__name__)
