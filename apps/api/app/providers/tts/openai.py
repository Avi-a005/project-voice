"""OpenAI text-to-speech (also OpenAI-compatible /audio/speech servers)."""

from __future__ import annotations

from collections.abc import AsyncIterator

from app.providers.http import ProviderHttp
from app.providers.interfaces import SpeechRequest, TTSProvider, VoiceInfo
from app.providers.llm.openai import OPENAI_BASE_URL, bearer

DEFAULT_MODEL = "gpt-4o-mini-tts"
# OpenAI has no endpoint for listing voices; this is the documented built-in set.
OPENAI_VOICES = [
    "alloy", "ash", "ballad", "cedar", "coral", "echo", "fable",
    "marin", "nova", "onyx", "sage", "shimmer", "verse",
]  # fmt: skip


class OpenAITTS(TTSProvider):
    content_type = "audio/mpeg"

    def __init__(self, http: ProviderHttp, api_key: str | None, base_url: str = OPENAI_BASE_URL):
        self.http = http
        self.base_url = base_url.rstrip("/")
        self.headers = bearer(api_key)
        self.default_model = DEFAULT_MODEL

    async def synthesize(self, request: SpeechRequest) -> AsyncIterator[bytes]:
        body = {
            "model": request.model or self.default_model,
            "voice": request.voice,
            "input": request.text,
            "response_format": "mp3",
        }
        async with self.http.stream(
            "POST", f"{self.base_url}/audio/speech", json=body, headers=self.headers
        ) as response:
            async for chunk in response.aiter_bytes():
                if chunk:
                    yield chunk

    async def list_voices(self) -> list[VoiceInfo]:
        return [VoiceInfo(id=v, name=v.capitalize()) for v in OPENAI_VOICES]

    async def verify(self) -> None:
        # The static voice list proves nothing about the key; call the API instead.
        await self.http.json("GET", f"{self.base_url}/models", headers=self.headers)
