from typing import Any

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)

from app.voice.turns import TurnTracker


class Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.saved: list[tuple[str, str, dict[str, Any]]] = []

    async def send(self, kind: str, data: dict[str, Any]) -> None:
        self.events.append((kind, data))

    async def save(self, role: str, text: str, metrics: dict[str, Any]) -> None:
        self.saved.append((role, text, metrics))


def tracker() -> tuple[TurnTracker, Recorder]:
    rec = Recorder()
    return TurnTracker(wait_secs=0.6, send=rec.send, save=rec.save, model="m"), rec


def transcript(text: str) -> TranscriptionFrame:
    return TranscriptionFrame(text=text, user_id="", timestamp="")


async def test_full_turn_timings_and_persistence() -> None:
    t, rec = tracker()
    await t.handle(UserStartedSpeakingFrame(), 0.0)
    await t.handle(VADUserStoppedSpeakingFrame(), 10.0)
    await t.handle(transcript("Book a haircut"), 10.3)
    await t.handle(UserStoppedSpeakingFrame(), 10.31)
    await t.handle(LLMFullResponseStartFrame(), 10.32)
    await t.handle(LLMTextFrame(text="Sure, "), 10.5)
    await t.handle(LLMTextFrame(text="which day?"), 10.6)
    await t.handle(TTSAudioRawFrame(b"\x00\x00", 24000, 1), 10.9)
    await t.handle(BotStartedSpeakingFrame(), 10.95)
    await t.handle(LLMFullResponseEndFrame(), 11.0)
    await t.handle(BotStoppedSpeakingFrame(), 12.5)

    kinds = [k for k, _ in rec.events]
    assert kinds == [
        "user_started_speaking", "transcript", "user_stopped_speaking",
        "bot_text", "bot_text", "bot_started_speaking", "turn_metrics", "bot_stopped_speaking",
    ]  # fmt: skip
    metrics = dict(rec.events[6][1])
    assert metrics["stt_ms"] == 300
    assert metrics["llm_ms"] == 180
    assert metrics["tts_ms"] == 400
    assert metrics["response_ms"] == 950
    assert metrics["voice_to_voice_ms"] == 1550  # includes the 600 ms silence wait
    assert rec.saved[0][:2] == ("user", "Book a haircut")
    assert rec.saved[1][:2] == ("assistant", "Sure, which day?")
    assert "interrupted" not in rec.saved[1][2]


async def test_interruption_marks_turn_and_keeps_partial_text() -> None:
    t, rec = tracker()
    await t.handle(transcript("Tell me everything"), 1.0)
    await t.handle(LLMFullResponseStartFrame(), 1.1)
    await t.handle(LLMTextFrame(text="Well, first"), 1.3)
    await t.handle(BotStartedSpeakingFrame(), 1.6)
    await t.handle(InterruptionFrame(), 2.0)
    assert rec.saved[-1][0] == "assistant"
    assert rec.saved[-1][1] == "Well, first"
    assert rec.saved[-1][2]["interrupted"] is True


async def test_metrics_payload_may_contain_kind_without_breaking_events() -> None:
    # Regression: the metrics dict has a "kind" key; sending it must not fail.
    from app.voice.protocol import event

    frame = event("turn_metrics", {"kind": "voice", "llm_ms": 5})
    assert frame.message == {"kind": "voice", "llm_ms": 5, "type": "turn_metrics"}


async def test_greeting_speech_is_not_a_turn() -> None:
    t, rec = tracker()
    await t.handle(BotStartedSpeakingFrame(), 0.0)  # greeting, no LLM request
    await t.handle(BotStoppedSpeakingFrame(), 3.0)
    assert rec.saved == []
    assert [k for k, _ in rec.events] == ["bot_started_speaking", "bot_stopped_speaking"]


async def test_closing_a_stale_turn_keeps_the_new_utterance_timings() -> None:
    # Regression: a reply still open when the next reply starts used to wipe
    # the new utterance timestamps (metrics showed no STT or voice-to-voice).
    t, rec = tracker()
    await t.handle(LLMFullResponseStartFrame(), 1.0)  # older reply, never spoken
    await t.handle(LLMTextFrame(text="Older reply"), 1.2)
    await t.handle(UserStartedSpeakingFrame(), 2.0)
    await t.handle(VADUserStoppedSpeakingFrame(), 4.0)
    await t.handle(transcript("My name is Ravi"), 4.4)
    await t.handle(LLMFullResponseStartFrame(), 4.5)  # closes the older reply
    await t.handle(LLMTextFrame(text="Thanks, Ravi."), 4.7)
    await t.handle(TTSAudioRawFrame(b"\x00\x00", 24000, 1), 5.0)
    await t.handle(BotStartedSpeakingFrame(), 5.1)
    metrics = [d for k, d in rec.events if k == "turn_metrics"][-1]
    assert metrics["stt_ms"] == 400
    assert metrics["response_ms"] == 1100
    assert metrics["voice_to_voice_ms"] == 1700


async def test_reply_continues_after_a_silent_tool_call() -> None:
    """The model calls a tool before saying anything: the follow-up response is
    the same reply, and its metrics include the tool time."""
    t, rec = tracker()
    await t.handle(UserStartedSpeakingFrame(), 0.0)
    await t.handle(VADUserStoppedSpeakingFrame(), 1.0)
    await t.handle(transcript("Where is order A1"), 1.2)
    await t.handle(LLMFullResponseStartFrame(), 1.3)
    await t.handle(LLMFullResponseEndFrame(), 1.4)
    t.tool_started()
    t.tool_finished({"name": "lookup_order", "status": "ok", "duration_ms": 400})
    await t.handle(LLMFullResponseStartFrame(), 1.85)
    await t.handle(LLMTextFrame(text="It shipped today."), 2.0)
    await t.handle(BotStartedSpeakingFrame(), 2.4)
    await t.handle(BotStoppedSpeakingFrame(), 3.0)

    assert [(r, txt) for r, txt, _ in rec.saved] == [
        ("user", "Where is order A1"),
        ("assistant", "It shipped today."),
    ]
    metrics = rec.saved[1][2]
    assert "interrupted" not in metrics
    assert metrics["tool_ms"] == 400
    assert metrics["tools"][0]["name"] == "lookup_order"
    assert metrics["llm_ms"] == 700  # first word measured from the first model request
    assert metrics["response_ms"] == 1400


async def test_tool_finishing_after_spoken_filler_goes_to_next_reply() -> None:
    t, rec = tracker()
    await t.handle(VADUserStoppedSpeakingFrame(), 1.0)
    await t.handle(transcript("Check my order"), 1.2)
    await t.handle(LLMFullResponseStartFrame(), 1.3)
    await t.handle(LLMTextFrame(text="One moment."), 1.4)
    t.tool_started()
    await t.handle(BotStartedSpeakingFrame(), 1.6)
    await t.handle(BotStoppedSpeakingFrame(), 2.2)
    t.tool_finished({"name": "lookup_order", "status": "ok", "duration_ms": 900})
    await t.handle(LLMFullResponseStartFrame(), 2.5)
    await t.handle(LLMTextFrame(text="It shipped."), 2.6)
    await t.handle(BotStartedSpeakingFrame(), 2.9)
    await t.handle(BotStoppedSpeakingFrame(), 3.5)

    replies = [(txt, m) for role, txt, m in rec.saved if role == "assistant"]
    assert [txt for txt, _ in replies] == ["One moment.", "It shipped."]
    assert "tools" not in replies[0][1]
    assert "after_tool" not in replies[0][1]
    assert replies[1][1]["tools"][0]["duration_ms"] == 900
    assert replies[1][1]["after_tool"] is True


async def test_answer_after_a_spoken_tool_reply_is_marked() -> None:
    """Tool finished before the filler was heard: the tool belongs to the filler,
    and the answer that follows is marked as coming after a tool."""
    t, rec = tracker()
    await t.handle(VADUserStoppedSpeakingFrame(), 1.0)
    await t.handle(transcript("Check my order"), 1.2)
    await t.handle(LLMFullResponseStartFrame(), 1.3)
    await t.handle(LLMTextFrame(text="One moment."), 1.4)
    t.tool_started()
    t.tool_finished({"name": "lookup_order", "status": "ok", "duration_ms": 90})
    await t.handle(BotStartedSpeakingFrame(), 2.0)
    await t.handle(BotStoppedSpeakingFrame(), 3.0)
    await t.handle(LLMFullResponseStartFrame(), 3.1)
    await t.handle(LLMTextFrame(text="It shipped."), 3.3)
    await t.handle(BotStartedSpeakingFrame(), 3.9)
    await t.handle(BotStoppedSpeakingFrame(), 4.5)
    await t.handle(UserStartedSpeakingFrame(), 5.0)
    await t.handle(VADUserStoppedSpeakingFrame(), 6.0)
    await t.handle(transcript("Thanks"), 6.2)
    await t.handle(LLMFullResponseStartFrame(), 6.3)
    await t.handle(LLMTextFrame(text="You are welcome."), 6.5)
    await t.handle(BotStartedSpeakingFrame(), 6.9)
    await t.handle(BotStoppedSpeakingFrame(), 7.5)

    replies = [m for role, _, m in rec.saved if role == "assistant"]
    assert replies[0]["tools"][0]["name"] == "lookup_order"
    assert "after_tool" not in replies[0]
    assert replies[1]["after_tool"] is True
    assert "after_tool" not in replies[2]
