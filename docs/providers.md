# Providers

Providers are the external services agents use: language models (LLM), speech-to-text (STT)
and text-to-speech (TTS), plus embeddings for knowledge bases and phone providers. A workspace
stores one or more **credentials** per provider; agents reference credentials, never raw keys.

## Supported providers

| Provider | Slug | Kinds | Default models | Notes |
|---|---|---|---|---|
| OpenAI | `openai` | LLM, STT, TTS, embeddings | STT `gpt-4o-mini-transcribe`, TTS `gpt-4o-mini-tts` | One key covers every kind |
| Anthropic | `anthropic` | LLM | (choose from list) | `anthropic-version: 2023-06-01` |
| Google Gemini | `google` | LLM | (choose from list) | Key sent in `x-goog-api-key` header, never in URLs |
| OpenAI-compatible LLM | `openai_compatible` | LLM, embeddings | (choose from list) | vLLM, Ollama, LM Studio, llama.cpp, OpenRouter; requires base URL, key optional |
| Groq | `groq` | LLM, STT | STT `whisper-large-v3-turbo` | Very fast hosted open models (Llama, Qwen, GPT-OSS); also usable for voice |
| Mistral AI | `mistral` | LLM, embeddings | embeddings `mistral-embed` | Mistral's own models |
| Azure OpenAI | `azure_openai` | LLM, embeddings | (your deployment names) | Resource endpoint (`https://NAME.openai.azure.com`) + key; uses Azure's OpenAI-compatible v1 API; the model field is the **deployment name** |
| Deepgram | `deepgram` | STT | `nova-3` | Pre-recorded transcription for previews; streaming in voice calls |
| Whisper-compatible STT | `whisper_compatible` | STT | (configured) | speaches, LocalAI, whisper.cpp server; requires base URL and model |
| ElevenLabs | `elevenlabs` | TTS | `eleven_multilingual_v2` | MP3 44.1 kHz |
| Cartesia | `cartesia` | TTS | `sonic-3.6` | API version `2026-08-14` |
| OpenAI-compatible TTS | `openai_compatible_tts` | TTS | (configured, e.g. `kokoro`) | Kokoro-FastAPI, speaches, LocalAI; voices from `/audio/voices` |
| Twilio | `twilio` | Telephony | | Account SID + auth token; numbers, calls, Media Streams |
| Telnyx | `telnyx` | Telephony | | API key, Call Control application ID, webhook public key |
| Vonage | `vonage` | Telephony | | Application ID, private key (PEM), signature secret |

API details were checked against each provider's published reference in October 2026.

## What you can do today

* **Add / rename / delete credentials** (admin). Keys are encrypted before storage.
* **Rotate** a key by entering a new one; the old one is discarded and the credential is re-tested.
* **Test** a credential (member): a lightweight authenticated call (model or voice listing,
  or Deepgram's projects endpoint). The result, latency and provider message are stored.
* **Explore**: list the models (LLM/STT) or voices (TTS) available to the key.
* **Preview a voice**: synthesize up to 300 characters and play it in the browser.

Provider operations are limited to `PROVIDER_OPS_PER_MINUTE` (default 30) per workspace so
a misbehaving client cannot drain your provider quota.

## Architecture

```
app/providers/
  interfaces.py      LLMProvider / STTProvider / TTSProvider, request & event types, Capability
  catalog.py         The registry: fields, kinds, capabilities, defaults, factories per provider
  http.py            Shared HTTP client: egress check, no redirects, timeouts, error mapping, SSE parser
  errors.py          ProviderError taxonomy: auth, rate_limited, invalid_request, unavailable,
                     timeout, blocked, protocol
  llm/  stt/  tts/   One module per vendor protocol
  smoke.py           Live verification tool (below)
```

Callers depend only on the interfaces and the catalog. Each kind declares **capabilities**
(`streaming`, `model_listing`, `voice_listing`, `tool_calling`, `word_timestamps`,
`language_detection`, `custom_base_url`). The API rejects unsupported operations with
`422 capability_unsupported` instead of failing mid-call.

Adapters use plain HTTP (httpx) rather than vendor SDKs: one timeout and retry policy, one
error model, guaranteed egress checks, and full testability. LLM streaming yields
`TextDelta`, `Usage` and `Finish` events uniformly across vendors.

Adapter interfaces and where they are used:

| Method | Used by |
|---|---|
| `LLMProvider.stream_chat()` | Text conversations and the agent runtime |
| `STTProvider.transcribe()` | Batch transcription (tests and previews); voice calls use pipecat's streaming services |
| `TTSProvider.synthesize()` | Voice previews; voice calls use pipecat's streaming services |

## Reasoning models

Some open models emit hidden reasoning, either in separate fields (`reasoning`,
`reasoning_content`) or inline as `<think>...</think>`. The OpenAI-compatible adapter removes both
from the reply, also when tags are split across stream chunks, and reports the amount as a
`Reasoning` event so the playground can warn about the added delay. Anthropic models that reject
sampling parameters (`claude-opus-5*`, `claude-sonnet-5*`, `claude-fable*`, `claude-opus-4-7/4-8`)
are sent without `temperature`.

## Adding a provider

1. Implement the interface in `app/providers/<kind>/<vendor>.py` using `ProviderHttp`.
2. Add one `ProviderSpec` to `catalog.py` (fields, kinds, capabilities, factory).
3. Add adapter tests in `tests/unit/providers` asserting the exact request (URL, headers,
   body) and parsing of the documented response, including an error case.
4. Run the live smoke test with a real key (below) and record the date in this file.

## Verifying a provider with your own key

The automated tests use recorded protocol shapes. To check an adapter against the live API:

```bash
cd apps/api
PV_SMOKE_API_KEY=sk-... uv run python -m app.providers.smoke openai
uv run python -m app.providers.smoke openai_compatible --base-url http://127.0.0.1:11434/v1
PV_SMOKE_API_KEY=... uv run python -m app.providers.smoke deepgram --audio sample.wav
```

It runs verify, listing, a short completion (reporting time to first token), TTS synthesis
(saved as `smoke-<provider>.mp3`) and transcription. Without `PV_SMOKE_API_KEY` it prompts
for the key in an interactive terminal; the key is never accepted as an argument.

| Provider | Live-verified |
|---|---|
| Anthropic | Auth and error handling verified against the live API (invalid key) on 2026-10-03 |
| Others | Pending a real key: run the smoke test above |

## Tool calling

Tool calling is implemented in all LLM adapters: OpenAI and compatible servers
(`tools` / streamed `tool_calls`), Anthropic (`tool_use` / `tool_result` blocks) and Gemini
(`functionDeclarations` with `parametersJsonSchema`; thought signatures are sent back with the
call history). Whether a given model actually calls tools well depends on the model.

## Embeddings

OpenAI (`text-embedding-3-small`), Google Gemini (`gemini-embedding-001`, query/document task
types), Mistral (`mistral-embed`), Azure OpenAI (an embedding deployment) and OpenAI-compatible
servers (Ollama: `qwen3-embedding:0.6b`) provide embeddings for knowledge bases
([knowledge.md](knowledge.md)).

## Not built yet

AWS Bedrock and Piper (self-hosted text-to-speech). Kokoro, the recommended free voice, works
today as an OpenAI-compatible TTS server ([local-ai.md](local-ai.md)).
