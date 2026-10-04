"""Streaming TTS for OpenAI-style /audio/speech servers (Kokoro-FastAPI, speaches,
OpenAI), requesting raw 24 kHz PCM.

Unlike pipecat's OpenAI TTS service it accepts any voice id (Kokoro voices such
as ``af_heart``) and sends every request through the platform's guarded HTTP
client, so the egress policy applies to user-configured base URLs.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

from pipecat.frames.frames import ErrorFrame, Frame, TTSAudioRawFrame
from pipecat.services.settings import TTSSettings
from pipecat.services.tts_service import TTSService

from app.providers.errors import ProviderError
from app.providers.http import ProviderHttp
from app.providers.llm.openai import bearer

PCM_SAMPLE_RATE = 24_000


class HttpPcmTTSService(TTSService):
    def __init__(
        self,
        *,
        http: ProviderHttp,
        base_url: str,
        api_key: str | None,
        model: str,
        voice: str,
        **kwargs: object,
    ) -> None:
        super().__init__(
            sample_rate=PCM_SAMPLE_RATE,
            push_start_frame=True,
            push_stop_frames=True,
            settings=TTSSettings(model=model, voice=voice, language=None),
            **kwargs,  # type: ignore[arg-type]
        )
        self._http = http
        self._url = base_url.rstrip("/") + "/audio/speech"
        self._headers = bearer(api_key)
        self._model = model
        self._voice = voice

    def can_generate_metrics(self) -> bool:
        return True

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        body = {
            "model": self._model,
            "voice": self._voice,
            "input": text,
            "response_format": "pcm",
        }
        try:
            await self.start_tts_usage_metrics(text)
            async with self._http.stream(
                "POST", self._url, json=body, headers=self._headers
            ) as response:
                pending = b""
                async for chunk in response.aiter_bytes(self.chunk_size):
                    if not chunk:
                        continue
                    await self.stop_ttfb_metrics()
                    data = pending + chunk
                    usable = len(data) - (len(data) % 2)  # keep whole 16-bit samples
                    pending = data[usable:]
                    if usable:
                        yield TTSAudioRawFrame(
                            data[:usable], self.sample_rate, 1, context_id=context_id
                        )
        except ProviderError as exc:
            yield ErrorFrame(error="Speech synthesis failed: " + exc.message)
