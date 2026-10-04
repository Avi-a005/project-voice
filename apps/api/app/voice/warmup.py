"""Warms self-hosted speech services before a voice call.

Self-hosted servers (speaches, Kokoro) load models lazily and may unload them
when idle; a cold Whisper load can take many seconds, which would make the
first turn of a call time out. A tiny request at session start loads them.
Hosted providers are skipped (always warm, and the request would cost money).
"""

from __future__ import annotations

import asyncio
import io
import uuid
import wave
from collections.abc import Coroutine
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import AgentConfig
from app.core.crypto import Keyring
from app.core.logging import get_logger
from app.providers.catalog import get_spec
from app.providers.errors import ProviderError
from app.providers.http import ProviderHttp
from app.providers.interfaces import Capability, ProviderKind, SpeechRequest, TranscriptionRequest
from app.repositories.credentials import CredentialRepository
from app.services.credentials import CredentialService

log = get_logger(__name__)
_TASKS: set[asyncio.Task[None]] = set()


def _silence_wav(seconds: float = 0.5, rate: int = 16_000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(bytes(int(seconds * rate) * 2))
    return buffer.getvalue()


def _self_hosted(provider: str, kind: ProviderKind) -> bool:
    spec = get_spec(provider)
    support = spec.kinds.get(kind) if spec else None
    return support is not None and Capability.CUSTOM_BASE_URL in support.capabilities


async def schedule_voice_warmup(
    db: AsyncSession,
    keyring: Keyring,
    http: ProviderHttp,
    workspace_id: uuid.UUID,
    config: AgentConfig,
) -> None:
    repo = CredentialRepository(db)
    service = CredentialService(db, keyring, http)
    jobs: list[Coroutine[Any, Any, object]] = []
    if config.stt.credential_id:
        cred = await repo.get_in_workspace(workspace_id, config.stt.credential_id)
        if cred and _self_hosted(cred.provider, ProviderKind.STT):
            spec = get_spec(cred.provider)
            stt = spec.stt(http, service.values_for(cred)) if spec and spec.stt else None
            if stt is not None:
                request = TranscriptionRequest(_silence_wav(), "audio/wav", model=config.stt.model)
                jobs.append(stt.transcribe(request))
    if config.voice.credential_id and config.voice.voice_id:
        cred = await repo.get_in_workspace(workspace_id, config.voice.credential_id)
        if cred and _self_hosted(cred.provider, ProviderKind.TTS):
            spec = get_spec(cred.provider)
            tts = spec.tts(http, service.values_for(cred)) if spec and spec.tts else None
            if tts is not None:
                speech = SpeechRequest("Hello.", config.voice.voice_id, config.voice.model)

                async def drain(stream=tts.synthesize(speech)) -> None:  # type: ignore[no-untyped-def]
                    async for _ in stream:
                        pass

                jobs.append(drain())
    if not jobs:
        return

    async def run() -> None:
        for result in await asyncio.gather(*jobs, return_exceptions=True):
            if isinstance(result, ProviderError):
                log.info("voice_warmup_failed", error=result.kind.value)

    task = asyncio.create_task(run())
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
