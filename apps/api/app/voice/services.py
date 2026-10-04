"""Builds the speech-to-text, LLM and text-to-speech services for a voice session
from an agent configuration and the workspace credentials it references.

Only this module knows how platform providers map to pipecat services; the
session code works with whatever it returns.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from pipecat.services.anthropic.llm import AnthropicLLMService
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.elevenlabs.tts import ElevenLabsTTSService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.openai.stt import OpenAISTTService
from pipecat.transcriptions.language import Language
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import AgentConfig
from app.core.crypto import Keyring
from app.core.egress import EgressError, EgressPolicy, check_url
from app.models import ProviderCredential
from app.providers.catalog import CATALOG, GROQ_BASE_URL, CredentialValues, openai_base_url
from app.providers.http import ProviderHttp
from app.providers.interfaces import ProviderKind
from app.providers.llm.anthropic import accepts_temperature
from app.providers.llm.openai import OPENAI_BASE_URL
from app.repositories.credentials import CredentialRepository
from app.services.credentials import CredentialService
from app.voice.tts import HttpPcmTTSService

# Providers wired for real-time voice, per kind.
VOICE_SUPPORT: dict[ProviderKind, frozenset[str]] = {
    ProviderKind.LLM: frozenset(
        {"openai", "openai_compatible", "anthropic", "groq", "mistral", "azure_openai"}
    ),
    ProviderKind.STT: frozenset({"whisper_compatible", "openai", "deepgram", "groq"}),
    ProviderKind.TTS: frozenset({"openai_compatible_tts", "openai", "elevenlabs", "cartesia"}),
}
NO_KEY = "not-needed"  # OpenAI SDK requires a non-empty key; self-hosted servers ignore it


class VoiceConfigError(Exception):
    """The agent cannot run as a voice agent with its current settings."""


@dataclass(frozen=True, slots=True)
class VoiceServices:
    stt: Any
    llm: Any
    tts: Any
    summary: dict[str, str]
    # Provider slug and model per kind (llm, stt, tts), for usage metering.
    providers: dict[str, str] = field(default_factory=dict)
    models: dict[str, str] = field(default_factory=dict)


def stt_language(code: str) -> Language | None:
    try:
        return Language(code.split("-")[0].lower())
    except ValueError:
        return None  # let the service detect it


async def _load(
    repo: CredentialRepository,
    workspace_id: uuid.UUID,
    kind: ProviderKind,
    credential_id: uuid.UUID | None,
) -> ProviderCredential:
    label = {"llm": "language model", "stt": "speech-to-text", "tts": "voice"}[kind.value]
    if credential_id is None:
        raise VoiceConfigError("Choose a " + label + " provider for this agent.")
    credential = await repo.get_in_workspace(workspace_id, credential_id)
    if credential is None:
        raise VoiceConfigError("The selected " + label + " provider no longer exists.")
    if credential.provider not in VOICE_SUPPORT[kind]:
        name = (
            CATALOG[credential.provider].name
            if credential.provider in CATALOG
            else credential.provider
        )
        raise VoiceConfigError(name + " is not yet supported for real-time " + label + ".")
    return credential


async def _guard(values: CredentialValues, policy: EgressPolicy) -> None:
    """pipecat services make their own HTTP calls, so user-configured URLs are
    vetted against the egress policy before the session starts."""
    base_url = values.config.get("base_url")
    if base_url:
        try:
            await check_url(base_url, policy)
        except EgressError as exc:
            raise VoiceConfigError("Provider URL rejected: " + str(exc)) from exc


def build_llm(provider: str, values: CredentialValues, config: AgentConfig) -> Any:
    llm = config.llm
    if not llm.model:
        raise VoiceConfigError("Choose a language model for this agent.")
    if provider == "anthropic":
        anthropic = AnthropicLLMService.Settings(model=llm.model, max_tokens=llm.max_tokens)
        if llm.temperature is not None and accepts_temperature(llm.model):
            anthropic.temperature = llm.temperature
        return AnthropicLLMService(api_key=values.require_secret("api_key"), settings=anthropic)
    settings = OpenAILLMService.Settings(model=llm.model)
    if llm.temperature is not None:
        settings.temperature = llm.temperature
    if provider == "openai":
        settings.max_completion_tokens = llm.max_tokens
        return OpenAILLMService(api_key=values.require_secret("api_key"), settings=settings)
    if provider in ("groq", "azure_openai"):
        settings.max_completion_tokens = llm.max_tokens
    else:
        # Self-hosted servers and Mistral expect the classic max_tokens field.
        settings.max_tokens = llm.max_tokens
    return OpenAILLMService(
        api_key=values.secret("api_key") or NO_KEY,
        base_url=openai_base_url(provider, values),
        settings=settings,
    )


def build_stt(provider: str, values: CredentialValues, config: AgentConfig) -> Any:
    language = stt_language(config.language)
    if provider == "deepgram":
        return DeepgramSTTService(
            api_key=values.require_secret("api_key"),
            settings=DeepgramSTTService.Settings(
                model=config.stt.model or "nova-3",
                language=language.value if language else None,
                smart_format=True,
                interim_results=True,
            ),
        )
    if provider == "openai":
        return OpenAISTTService(
            api_key=values.require_secret("api_key"),
            settings=OpenAISTTService.Settings(
                model=config.stt.model or "gpt-4o-mini-transcribe", language=language
            ),
        )
    if provider == "groq":
        return OpenAISTTService(
            api_key=values.require_secret("api_key"),
            base_url=GROQ_BASE_URL,
            settings=OpenAISTTService.Settings(
                model=config.stt.model or "whisper-large-v3-turbo", language=language
            ),
        )
    return OpenAISTTService(
        api_key=values.secret("api_key") or NO_KEY,
        base_url=values.config["base_url"],
        settings=OpenAISTTService.Settings(
            model=config.stt.model or values.config["model"], language=language
        ),
    )


def build_tts(
    provider: str, values: CredentialValues, config: AgentConfig, http: ProviderHttp
) -> Any:
    voice = config.voice
    if not voice.voice_id:
        raise VoiceConfigError("Choose a voice for this agent.")
    if provider == "elevenlabs":
        return ElevenLabsTTSService(
            api_key=values.require_secret("api_key"),
            settings=ElevenLabsTTSService.Settings(
                voice=voice.voice_id, model=voice.model or "eleven_flash_v2_5"
            ),
        )
    if provider == "cartesia":
        return CartesiaTTSService(
            api_key=values.require_secret("api_key"),
            settings=CartesiaTTSService.Settings(
                voice=voice.voice_id, model=voice.model or "sonic-3.6"
            ),
        )
    if provider == "openai":
        return HttpPcmTTSService(
            http=http,
            base_url=OPENAI_BASE_URL,
            api_key=values.require_secret("api_key"),
            model=voice.model or "gpt-4o-mini-tts",
            voice=voice.voice_id,
        )
    return HttpPcmTTSService(
        http=http,
        base_url=values.config["base_url"],
        api_key=values.secret("api_key"),
        model=voice.model or values.config["model"],
        voice=voice.voice_id,
    )


async def build_services(
    db: AsyncSession,
    keyring: Keyring,
    http: ProviderHttp,
    policy: EgressPolicy,
    workspace_id: uuid.UUID,
    config: AgentConfig,
) -> VoiceServices:
    repo = CredentialRepository(db)
    credentials = CredentialService(db, keyring, http)
    llm_cred = await _load(repo, workspace_id, ProviderKind.LLM, config.llm.credential_id)
    stt_cred = await _load(repo, workspace_id, ProviderKind.STT, config.stt.credential_id)
    tts_cred = await _load(repo, workspace_id, ProviderKind.TTS, config.voice.credential_id)
    llm_values = credentials.values_for(llm_cred)
    stt_values = credentials.values_for(stt_cred)
    tts_values = credentials.values_for(tts_cred)
    for values in (llm_values, stt_values, tts_values):
        await _guard(values, policy)
    return VoiceServices(
        stt=build_stt(stt_cred.provider, stt_values, config),
        llm=build_llm(llm_cred.provider, llm_values, config),
        tts=build_tts(tts_cred.provider, tts_values, config, http),
        summary={
            "llm": llm_cred.provider + ":" + str(config.llm.model),
            "stt": stt_cred.provider
            + ":"
            + str(config.stt.model or stt_values.config.get("model", "")),
            "tts": tts_cred.provider + ":" + str(config.voice.voice_id),
        },
        providers={"llm": llm_cred.provider, "stt": stt_cred.provider, "tts": tts_cred.provider},
        models={
            "llm": str(config.llm.model or ""),
            "stt": str(config.stt.model or stt_values.config.get("model", "")),
            "tts": str(config.voice.model or tts_values.config.get("model", "")),
        },
    )
