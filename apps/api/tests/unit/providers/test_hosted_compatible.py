"""Groq, Mistral and Azure OpenAI: OpenAI-compatible APIs at their own addresses."""

import httpx

from app.agents.config import AgentConfig, LLMSettings, STTSettings
from app.providers.catalog import CATALOG, CredentialValues
from app.providers.embeddings.openai import OpenAIEmbeddings
from app.providers.interfaces import EmbeddingRequest, ProviderKind
from app.voice.services import VOICE_SUPPORT, build_llm, build_stt
from tests.unit.providers.helpers import collect, make_http, sse
from tests.unit.providers.test_llm_adapters import REQUEST


def _values(**config: str) -> CredentialValues:
    return CredentialValues({"api_key": "key-1"}, dict(config))


async def test_groq_llm_and_stt_addresses() -> None:
    http, rec = make_http(lambda r: sse((None, "[DONE]")))
    spec = CATALOG["groq"]
    assert spec.llm is not None
    assert spec.stt is not None
    await collect(spec.llm(http, _values()).stream_chat(REQUEST))
    assert str(rec.last.url) == "https://api.groq.com/openai/v1/chat/completions"
    assert rec.last.headers["authorization"] == "Bearer key-1"
    assert rec.last_json()["max_completion_tokens"] == 50
    assert set(spec.kinds) == {ProviderKind.LLM, ProviderKind.STT}


async def test_mistral_uses_max_tokens_and_embeddings() -> None:
    http, rec = make_http(lambda r: sse((None, "[DONE]")))
    spec = CATALOG["mistral"]
    assert spec.llm is not None
    assert spec.embedding is not None
    await collect(spec.llm(http, _values()).stream_chat(REQUEST))
    assert str(rec.last.url) == "https://api.mistral.ai/v1/chat/completions"
    assert rec.last_json()["max_tokens"] == 50
    assert spec.kinds[ProviderKind.EMBEDDING].default_model == "mistral-embed"


async def test_azure_endpoint_and_api_key_header() -> None:
    http, rec = make_http(lambda r: sse((None, "[DONE]")))
    spec = CATALOG["azure_openai"]
    assert spec.llm is not None
    assert spec.embedding is not None
    values = _values(endpoint="https://acme.openai.azure.com/")
    await collect(spec.llm(http, values).stream_chat(REQUEST))
    assert str(rec.last.url) == "https://acme.openai.azure.com/openai/v1/chat/completions"
    assert rec.last.headers["api-key"] == "key-1"
    assert [f.name for f in spec.fields] == ["endpoint", "api_key"]

    http, rec = make_http(
        lambda r: httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1, 0.2]}]})
    )
    embedder = spec.embedding(http, values)
    assert isinstance(embedder, OpenAIEmbeddings)
    vectors = await embedder.embed(EmbeddingRequest(model="my-embedding", texts=["hi"]))
    assert vectors == [[0.1, 0.2]]
    assert str(rec.last.url) == "https://acme.openai.azure.com/openai/v1/embeddings"


def test_voice_pipeline_supports_hosted_providers() -> None:
    assert {"groq", "mistral", "azure_openai"} <= VOICE_SUPPORT[ProviderKind.LLM]
    assert "groq" in VOICE_SUPPORT[ProviderKind.STT]
    config = AgentConfig(
        llm=LLMSettings(model="llama-3.3-70b-versatile", max_tokens=80),
        stt=STTSettings(model=None),
    )
    groq = build_llm("groq", _values(), config)
    assert str(groq._client.base_url).rstrip("/") == "https://api.groq.com/openai/v1"
    azure = build_llm("azure_openai", _values(endpoint="https://acme.openai.azure.com"), config)
    assert str(azure._client.base_url).rstrip("/") == "https://acme.openai.azure.com/openai/v1"
    stt = build_stt("groq", _values(), config)
    assert stt is not None
