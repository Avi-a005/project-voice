"""Vendor-neutral provider interfaces and data types.

Callers depend on these types only. Each adapter declares its capabilities in
the catalog, so the platform can check support before calling (e.g. a voice
list is only requested from TTS providers that can list voices).
"""

from __future__ import annotations

import abc
import enum
import json
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal


class ProviderKind(enum.StrEnum):
    LLM = "llm"
    STT = "stt"
    TTS = "tts"
    EMBEDDING = "embedding"
    TELEPHONY = "telephony"


class Capability(enum.StrEnum):
    STREAMING = "streaming"  # incremental output
    MODEL_LISTING = "model_listing"  # models can be listed from the provider API
    VOICE_LISTING = "voice_listing"
    TOOL_CALLING = "tool_calling"
    WORD_TIMESTAMPS = "word_timestamps"
    LANGUAGE_DETECTION = "language_detection"
    CUSTOM_BASE_URL = "custom_base_url"


@dataclass(frozen=True, slots=True)
class ModelInfo:
    id: str
    name: str | None = None


@dataclass(frozen=True, slots=True)
class VoiceInfo:
    id: str
    name: str
    language: str | None = None
    description: str | None = None


# --- LLM ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ToolCall:
    """The model asked to call a tool. `arguments` is the parsed JSON object;
    `raw_arguments` keeps the original text when it was not valid JSON.
    `provider_data` carries opaque values a provider needs echoed back with
    the call in later requests (for example Gemini thought signatures)."""

    id: str
    name: str
    arguments: Mapping[str, Any]
    raw_arguments: str | None = None
    provider_data: Mapping[str, Any] | None = None
    type: Literal["tool_call"] = "tool_call"


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """A function the model may call; `parameters` is a JSON Schema object."""

    name: str
    description: str
    parameters: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """`tool_calls` is set on assistant messages that requested tools; a `tool`
    message carries one result and names the call it answers."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    name: str | None = None


@dataclass(frozen=True, slots=True)
class ChatRequest:
    model: str
    messages: list[ChatMessage]
    temperature: float | None = None
    max_tokens: int = 1024
    tools: tuple[ToolSpec, ...] = ()


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str
    type: Literal["text"] = "text"


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    type: Literal["usage"] = "usage"


@dataclass(frozen=True, slots=True)
class Finish:
    reason: str | None = None
    type: Literal["finish"] = "finish"


@dataclass(frozen=True, slots=True)
class Reasoning:
    """The model reasoned before answering (hidden from output); `chars` is its length."""

    chars: int
    type: Literal["reasoning"] = "reasoning"


ChatEvent = TextDelta | Usage | Finish | Reasoning | ToolCall


def parse_arguments(raw: str) -> tuple[dict[str, Any], str | None]:
    """Parses tool-call arguments; returns ({}, raw) when they are not a JSON object."""
    text = raw.strip() or "{}"
    try:
        value = json.loads(text)
    except ValueError:
        return {}, raw
    if not isinstance(value, dict):
        return {}, raw
    return value, None


class LLMProvider(abc.ABC):
    @abc.abstractmethod
    def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        """Streams the assistant reply as events."""

    @abc.abstractmethod
    async def list_models(self) -> list[ModelInfo]: ...

    async def verify(self) -> None:
        """Raises ProviderError if the credential cannot be used. Default: list models."""
        await self.list_models()


# --- STT ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TranscriptionRequest:
    audio: bytes
    content_type: str  # e.g. audio/wav, audio/webm
    model: str | None = None
    language: str | None = None  # BCP-47; None lets the provider detect


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    start: float
    end: float


@dataclass(frozen=True, slots=True)
class Transcript:
    text: str
    language: str | None = None
    duration_seconds: float | None = None
    confidence: float | None = None
    words: list[Word] = field(default_factory=list)


class STTProvider(abc.ABC):
    @abc.abstractmethod
    async def transcribe(self, request: TranscriptionRequest) -> Transcript: ...

    @abc.abstractmethod
    async def verify(self) -> None: ...

    async def list_models(self) -> list[ModelInfo]:
        return []


# --- TTS ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SpeechRequest:
    text: str
    voice: str
    model: str | None = None


class TTSProvider(abc.ABC):
    #: MIME type of the audio produced by `synthesize`.
    content_type: str = "audio/mpeg"

    @abc.abstractmethod
    def synthesize(self, request: SpeechRequest) -> AsyncIterator[bytes]:
        """Streams encoded audio bytes."""

    @abc.abstractmethod
    async def list_voices(self) -> list[VoiceInfo]: ...

    async def verify(self) -> None:
        await self.list_voices()


# --- Embeddings -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EmbeddingRequest:
    texts: list[str]
    model: str
    # "query" for search text, "document" for indexed passages (providers that
    # distinguish them, such as Gemini, embed each for its role).
    purpose: Literal["query", "document"] = "document"


class EmbeddingProvider(abc.ABC):
    #: Most texts sent in one request (larger batches are split by the caller).
    max_batch: int = 32

    @abc.abstractmethod
    async def embed(self, request: EmbeddingRequest) -> list[list[float]]:
        """One vector per input text, in order."""

    async def verify(self, model: str) -> None:
        await self.embed(EmbeddingRequest(["connection test"], model, "query"))
