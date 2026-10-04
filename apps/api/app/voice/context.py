"""Pipeline step that tidies the model context before every inference."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from pipecat.frames.frames import Frame, LLMContextFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from app.agents.messages import merge_consecutive


class MergeUserTurns(FrameProcessor):
    """Merges back-to-back caller turns (a pause mid sentence ends a turn early and
    the reply to the first part is cut off) into one, as the text runtime does."""

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame):
            messages = list(frame.context.messages)
            merged = merge_consecutive(messages)  # type: ignore[arg-type]
            if len(merged) != len(messages):
                frame.context.set_messages(merged)  # type: ignore[arg-type]
        await self.push_frame(frame, direction)


class TurnGate(FrameProcessor):
    """Runs the session work due before each model turn (workflow step check,
    knowledge lookup). `on_context` returns False to skip the model turn (the
    workflow ended; the session speaks the closing line itself)."""

    def __init__(self, on_context: Callable[[LLMContext], Awaitable[bool]]) -> None:
        super().__init__()
        self._on_context = on_context

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame) and not await self._on_context(frame.context):
            return
        await self.push_frame(frame, direction)
