"""Provider catalog: the single registry of supported providers.

Each entry declares the credential fields it needs, which kinds (LLM/STT/TTS)
it supports, each kind's capabilities and defaults, and the factory that builds
the adapter. Adding a provider means adding an adapter module plus one entry.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from app.providers.embeddings.google import GoogleEmbeddings
from app.providers.embeddings.openai import OpenAIEmbeddings
from app.providers.http import ProviderHttp
from app.providers.interfaces import (
    Capability,
    EmbeddingProvider,
    LLMProvider,
    ProviderKind,
    STTProvider,
    TTSProvider,
)
from app.providers.llm.anthropic import AnthropicLLM
from app.providers.llm.google import GoogleLLM
from app.providers.llm.openai import OpenAIChatLLM
from app.providers.stt.deepgram import DeepgramSTT
from app.providers.stt.openai_compatible import OpenAICompatibleSTT
from app.providers.tts.cartesia import CartesiaTTS
from app.providers.tts.elevenlabs import ElevenLabsTTS
from app.providers.tts.openai import OpenAITTS
from app.providers.tts.openai_compatible import OpenAICompatibleTTS
from app.telephony.base import TelephonyProvider
from app.telephony.telnyx import TelnyxTelephony
from app.telephony.twilio import TwilioTelephony
from app.telephony.vonage import VonageTelephony

C = Capability


@dataclass(frozen=True, slots=True)
class FieldSpec:
    name: str
    label: str
    secret: bool
    required: bool = True
    input: Literal["password", "url", "text", "multiline"] = "password"
    placeholder: str | None = None
    help: str | None = None


@dataclass(frozen=True, slots=True)
class CredentialValues:
    """Decrypted secrets plus non-secret config, as handed to factories."""

    secrets: dict[str, str]
    config: dict[str, str]

    def secret(self, name: str) -> str | None:
        return self.secrets.get(name) or None

    def require_secret(self, name: str) -> str:
        value = self.secret(name)
        if value is None:
            raise ValueError("missing secret: " + name)
        return value


LLMFactory = Callable[[ProviderHttp, CredentialValues], LLMProvider]
STTFactory = Callable[[ProviderHttp, CredentialValues], STTProvider]
TTSFactory = Callable[[ProviderHttp, CredentialValues], TTSProvider]
EmbeddingFactory = Callable[[ProviderHttp, CredentialValues], EmbeddingProvider]
TelephonyFactory = Callable[[ProviderHttp, CredentialValues], TelephonyProvider]


@dataclass(frozen=True, slots=True)
class KindSupport:
    capabilities: frozenset[Capability]
    default_model: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    slug: str
    name: str
    description: str
    docs_url: str
    fields: tuple[FieldSpec, ...]
    kinds: dict[ProviderKind, KindSupport]
    llm: LLMFactory | None = None
    stt: STTFactory | None = None
    tts: TTSFactory | None = None
    embedding: EmbeddingFactory | None = None
    telephony: TelephonyFactory | None = None
    secret_fields: frozenset[str] = field(init=False)

    def __post_init__(self) -> None:
        secret = frozenset(f.name for f in self.fields if f.secret)
        object.__setattr__(self, "secret_fields", secret)


API_KEY = FieldSpec("api_key", "API key", secret=True)
OPTIONAL_API_KEY = FieldSpec(
    "api_key",
    "API key",
    secret=True,
    required=False,
    help="Leave empty if the server does not require authentication.",
)
BASE_URL = FieldSpec(
    "base_url",
    "Base URL",
    secret=False,
    input="url",
    placeholder="http://ollama:11434/v1",
    help="Root of the OpenAI-compatible API, usually ending in /v1.",
)

AZURE_ENDPOINT = FieldSpec(
    "endpoint",
    "Resource endpoint",
    secret=False,
    input="url",
    placeholder="https://my-resource.openai.azure.com",
    help="Endpoint of the Azure OpenAI (or AI Foundry) resource. Models are your deployment names.",
)

# Hosted OpenAI-compatible APIs: fixed base URLs.
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
MISTRAL_BASE_URL = "https://api.mistral.ai/v1"


def azure_base_url(endpoint: str) -> str:
    """Azure OpenAI's v1 API (OpenAI-compatible paths, model = deployment name)."""
    return endpoint.rstrip("/") + "/openai/v1"


def openai_base_url(provider: str, values: CredentialValues) -> str | None:
    """Base URL of an OpenAI-compatible provider (None = OpenAI itself)."""
    if provider == "groq":
        return GROQ_BASE_URL
    if provider == "mistral":
        return MISTRAL_BASE_URL
    if provider == "azure_openai":
        return azure_base_url(values.config["endpoint"])
    return values.config.get("base_url")


LLM_CAPS = frozenset({C.STREAMING, C.MODEL_LISTING, C.TOOL_CALLING})
TTS_CAPS = frozenset({C.STREAMING, C.VOICE_LISTING})
EMBED_CAPS = frozenset({C.MODEL_LISTING})

_SPECS: list[ProviderSpec] = [
    ProviderSpec(
        slug="openai",
        name="OpenAI",
        description="GPT models, speech-to-text and text-to-speech.",
        docs_url="https://platform.openai.com/docs/api-reference",
        fields=(API_KEY,),
        kinds={
            ProviderKind.LLM: KindSupport(LLM_CAPS),
            ProviderKind.STT: KindSupport(
                frozenset({C.MODEL_LISTING, C.WORD_TIMESTAMPS, C.LANGUAGE_DETECTION}),
                "gpt-4o-mini-transcribe",
            ),
            ProviderKind.TTS: KindSupport(TTS_CAPS, "gpt-4o-mini-tts"),
            ProviderKind.EMBEDDING: KindSupport(EMBED_CAPS, "text-embedding-3-small"),
        },
        llm=lambda http, c: OpenAIChatLLM(http, c.require_secret("api_key")),
        stt=lambda http, c: OpenAICompatibleSTT(http, c.require_secret("api_key")),
        tts=lambda http, c: OpenAITTS(http, c.require_secret("api_key")),
        embedding=lambda http, c: OpenAIEmbeddings(http, c.require_secret("api_key")),
    ),
    ProviderSpec(
        slug="anthropic",
        name="Anthropic",
        description="Claude models.",
        docs_url="https://platform.claude.com/docs/en/api/overview",
        fields=(API_KEY,),
        kinds={ProviderKind.LLM: KindSupport(LLM_CAPS)},
        llm=lambda http, c: AnthropicLLM(http, c.require_secret("api_key")),
    ),
    ProviderSpec(
        slug="google",
        name="Google Gemini",
        description="Gemini models through the Gemini API.",
        docs_url="https://ai.google.dev/api",
        fields=(API_KEY,),
        kinds={
            ProviderKind.LLM: KindSupport(LLM_CAPS),
            ProviderKind.EMBEDDING: KindSupport(EMBED_CAPS, "gemini-embedding-001"),
        },
        llm=lambda http, c: GoogleLLM(http, c.require_secret("api_key")),
        embedding=lambda http, c: GoogleEmbeddings(http, c.require_secret("api_key")),
    ),
    ProviderSpec(
        slug="openai_compatible",
        name="OpenAI-compatible LLM",
        description="vLLM, Ollama, LM Studio, llama.cpp, OpenRouter and similar servers.",
        docs_url="https://platform.openai.com/docs/api-reference/chat",
        fields=(BASE_URL, OPTIONAL_API_KEY),
        kinds={
            ProviderKind.LLM: KindSupport(
                frozenset({C.STREAMING, C.MODEL_LISTING, C.CUSTOM_BASE_URL})
            ),
            ProviderKind.EMBEDDING: KindSupport(
                frozenset({C.MODEL_LISTING, C.CUSTOM_BASE_URL}), "qwen3-embedding:0.6b"
            ),
        },
        llm=lambda http, c: OpenAIChatLLM(
            http, c.secret("api_key"), c.config["base_url"], official=False
        ),
        embedding=lambda http, c: OpenAIEmbeddings(http, c.secret("api_key"), c.config["base_url"]),
    ),
    ProviderSpec(
        slug="groq",
        name="Groq",
        description="Very fast open models (Llama, Qwen, GPT-OSS) and Whisper speech-to-text.",
        docs_url="https://console.groq.com/docs/api-reference",
        fields=(API_KEY,),
        kinds={
            ProviderKind.LLM: KindSupport(LLM_CAPS),
            ProviderKind.STT: KindSupport(
                frozenset({C.MODEL_LISTING, C.WORD_TIMESTAMPS, C.LANGUAGE_DETECTION}),
                "whisper-large-v3-turbo",
            ),
        },
        llm=lambda http, c: OpenAIChatLLM(http, c.require_secret("api_key"), GROQ_BASE_URL),
        stt=lambda http, c: OpenAICompatibleSTT(
            http,
            c.require_secret("api_key"),
            GROQ_BASE_URL,
            default_model="whisper-large-v3-turbo",
            official=False,
        ),
    ),
    ProviderSpec(
        slug="mistral",
        name="Mistral AI",
        description="Mistral models and embeddings.",
        docs_url="https://docs.mistral.ai/api/",
        fields=(API_KEY,),
        kinds={
            ProviderKind.LLM: KindSupport(LLM_CAPS),
            ProviderKind.EMBEDDING: KindSupport(EMBED_CAPS, "mistral-embed"),
        },
        llm=lambda http, c: OpenAIChatLLM(
            http, c.require_secret("api_key"), MISTRAL_BASE_URL, official=False
        ),
        embedding=lambda http, c: OpenAIEmbeddings(
            http, c.require_secret("api_key"), MISTRAL_BASE_URL
        ),
    ),
    ProviderSpec(
        slug="azure_openai",
        name="Azure OpenAI",
        description="OpenAI models deployed in your Azure subscription.",
        docs_url="https://learn.microsoft.com/azure/ai-foundry/openai/reference",
        fields=(AZURE_ENDPOINT, API_KEY),
        kinds={
            ProviderKind.LLM: KindSupport(LLM_CAPS | {C.CUSTOM_BASE_URL}),
            ProviderKind.EMBEDDING: KindSupport(EMBED_CAPS | {C.CUSTOM_BASE_URL}),
        },
        llm=lambda http, c: OpenAIChatLLM(
            http,
            c.require_secret("api_key"),
            azure_base_url(c.config["endpoint"]),
            extra_headers={"api-key": c.require_secret("api_key")},
        ),
        embedding=lambda http, c: OpenAIEmbeddings(
            http,
            c.require_secret("api_key"),
            azure_base_url(c.config["endpoint"]),
            extra_headers={"api-key": c.require_secret("api_key")},
        ),
    ),
    ProviderSpec(
        slug="deepgram",
        name="Deepgram",
        description="Fast, accurate speech-to-text.",
        docs_url="https://developers.deepgram.com/reference",
        fields=(API_KEY,),
        kinds={
            ProviderKind.STT: KindSupport(
                frozenset({C.MODEL_LISTING, C.WORD_TIMESTAMPS, C.LANGUAGE_DETECTION}), "nova-3"
            )
        },
        stt=lambda http, c: DeepgramSTT(http, c.require_secret("api_key")),
    ),
    ProviderSpec(
        slug="whisper_compatible",
        name="Whisper-compatible STT",
        description="Self-hosted Whisper servers exposing /audio/transcriptions.",
        docs_url="https://platform.openai.com/docs/api-reference/audio/createTranscription",
        fields=(
            BASE_URL,
            OPTIONAL_API_KEY,
            FieldSpec(
                "model",
                "Model",
                secret=False,
                input="text",
                placeholder="Systran/faster-whisper-small",
                help="Model name as the server expects it.",
            ),
        ),
        kinds={
            ProviderKind.STT: KindSupport(
                frozenset({C.MODEL_LISTING, C.WORD_TIMESTAMPS, C.CUSTOM_BASE_URL})
            )
        },
        stt=lambda http, c: OpenAICompatibleSTT(
            http,
            c.secret("api_key"),
            c.config["base_url"],
            default_model=c.config["model"],
            official=False,
        ),
    ),
    ProviderSpec(
        slug="elevenlabs",
        name="ElevenLabs",
        description="Expressive, multilingual text-to-speech.",
        docs_url="https://elevenlabs.io/docs/api-reference",
        fields=(API_KEY,),
        kinds={ProviderKind.TTS: KindSupport(TTS_CAPS, "eleven_multilingual_v2")},
        tts=lambda http, c: ElevenLabsTTS(http, c.require_secret("api_key")),
    ),
    ProviderSpec(
        slug="openai_compatible_tts",
        name="OpenAI-compatible TTS",
        description="Self-hosted voices: Kokoro-FastAPI, speaches, LocalAI. Free and private.",
        docs_url="https://github.com/remsky/Kokoro-FastAPI",
        fields=(
            FieldSpec(
                "base_url",
                "Base URL",
                secret=False,
                input="url",
                placeholder="http://127.0.0.1:8880/v1",
                help="Root of the OpenAI-compatible API, usually ending in /v1.",
            ),
            OPTIONAL_API_KEY,
            FieldSpec(
                "model",
                "Model",
                secret=False,
                input="text",
                placeholder="kokoro",
                help="Model name as the server expects it (Kokoro-FastAPI uses kokoro).",
            ),
        ),
        kinds={
            ProviderKind.TTS: KindSupport(
                frozenset({C.STREAMING, C.VOICE_LISTING, C.CUSTOM_BASE_URL})
            )
        },
        tts=lambda http, c: OpenAICompatibleTTS(
            http, c.secret("api_key"), c.config["base_url"], default_model=c.config["model"]
        ),
    ),
    ProviderSpec(
        slug="cartesia",
        name="Cartesia",
        description="Low-latency text-to-speech.",
        docs_url="https://docs.cartesia.ai/api-reference",
        fields=(API_KEY,),
        kinds={ProviderKind.TTS: KindSupport(TTS_CAPS, "sonic-3.6")},
        tts=lambda http, c: CartesiaTTS(http, c.require_secret("api_key")),
    ),
    ProviderSpec(
        slug="twilio",
        name="Twilio",
        description="Phone numbers and calls over Twilio Programmable Voice.",
        docs_url="https://www.twilio.com/docs/voice/media-streams",
        fields=(
            FieldSpec(
                "account_sid", "Account SID", secret=False, input="text", placeholder="AC..."
            ),
            FieldSpec("auth_token", "Auth token", secret=True),
        ),
        kinds={ProviderKind.TELEPHONY: KindSupport(frozenset())},
        telephony=lambda http, c: TwilioTelephony(
            http, c.config["account_sid"], c.require_secret("auth_token")
        ),
    ),
    ProviderSpec(
        slug="telnyx",
        name="Telnyx",
        description="Phone numbers and calls over Telnyx Call Control.",
        docs_url="https://developers.telnyx.com/docs/voice/programmable-voice/media-streaming",
        fields=(
            API_KEY,
            FieldSpec(
                "connection_id",
                "Call Control application ID",
                secret=False,
                input="text",
                help="Voice > Programmable Voice > Call Control applications.",
            ),
            FieldSpec(
                "public_key",
                "Webhook public key",
                secret=False,
                input="text",
                help="Account > Keys & Credentials > Public key. Used to verify webhooks.",
            ),
        ),
        kinds={ProviderKind.TELEPHONY: KindSupport(frozenset())},
        telephony=lambda http, c: TelnyxTelephony(
            http,
            c.require_secret("api_key"),
            c.config["connection_id"],
            c.config.get("public_key"),
        ),
    ),
    ProviderSpec(
        slug="vonage",
        name="Vonage",
        description="Phone numbers and calls over the Vonage Voice API.",
        docs_url="https://developer.vonage.com/en/voice/voice-api/concepts/websockets",
        fields=(
            FieldSpec("application_id", "Application ID", secret=False, input="text"),
            FieldSpec(
                "private_key",
                "Private key (PEM)",
                secret=True,
                input="multiline",
                placeholder="-----BEGIN PRIVATE KEY-----",
                help="The private.key file downloaded when the application was created.",
            ),
            FieldSpec(
                "signature_secret",
                "Signature secret",
                secret=True,
                help="Settings > Signature secret. Used to verify signed webhooks.",
            ),
        ),
        kinds={ProviderKind.TELEPHONY: KindSupport(frozenset())},
        telephony=lambda http, c: VonageTelephony(
            http,
            c.config["application_id"],
            c.require_secret("private_key"),
            c.require_secret("signature_secret"),
        ),
    ),
]

CATALOG: dict[str, ProviderSpec] = {spec.slug: spec for spec in _SPECS}


def get_spec(slug: str) -> ProviderSpec | None:
    return CATALOG.get(slug)
