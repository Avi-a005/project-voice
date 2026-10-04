"""Self-hosted TTS servers exposing OpenAI's /audio/speech API
(Kokoro-FastAPI, speaches, LocalAI, ...)."""

from __future__ import annotations

from typing import Any

from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.http import ProviderHttp
from app.providers.interfaces import VoiceInfo
from app.providers.tts.openai import OpenAITTS


class OpenAICompatibleTTS(OpenAITTS):
    def __init__(
        self, http: ProviderHttp, api_key: str | None, base_url: str, *, default_model: str
    ) -> None:
        super().__init__(http, api_key, base_url)
        self.default_model = default_model

    async def list_voices(self) -> list[VoiceInfo]:
        """Kokoro-FastAPI and compatible servers list voices at /audio/voices."""
        body: Any = await self.http.json(
            "GET", f"{self.base_url}/audio/voices", headers=self.headers
        )
        raw = body.get("voices") if isinstance(body, dict) else body
        if not isinstance(raw, list):
            raise ProviderError(ProviderErrorKind.PROTOCOL, "Unexpected voices response")
        voices: list[VoiceInfo] = []
        for item in raw:
            if isinstance(item, str):
                voices.append(VoiceInfo(id=item, name=item))
            elif isinstance(item, dict) and (item.get("id") or item.get("voice_id")):
                voice_id = str(item.get("id") or item.get("voice_id"))
                voices.append(
                    VoiceInfo(
                        id=voice_id,
                        name=str(item.get("name") or voice_id),
                        language=item.get("language"),
                    )
                )
        return voices

    async def verify(self) -> None:
        await self.list_voices()
