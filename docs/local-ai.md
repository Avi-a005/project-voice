# Free, self-hosted models

Project Voice runs entirely on free, open models on your own hardware. Nothing leaves your
machine, and there are no usage limits.

| Part | Recommended | How it connects |
|---|---|---|
| Language model | [Ollama](https://ollama.com) with `llama3.1:8b` or `qwen3:4b-instruct` | Provider "OpenAI-compatible LLM" |
| Speech-to-text | [speaches](https://speaches.ai) (faster-whisper) | Provider "Whisper-compatible STT" |
| Text-to-speech | [Kokoro-FastAPI](https://github.com/remsky/Kokoro-FastAPI) | Provider "OpenAI-compatible TTS" |

## Measured on a laptop (RTX 5050 8 GB, 16 GB RAM)

Time to the first word of a reply, through the platform, October 2026:

| Model | Size | First reply on a cold model | Later replies |
|---|---|---|---|
| `qwen3:4b-instruct` | 2.5 GB | 277 ms | 225-240 ms |
| `llama3.1:8b` | 4.9 GB | 383 ms | 300-320 ms |

Both follow agent instructions well. `qwen3:4b-instruct` is smaller, which leaves more GPU
memory for speech-to-text and text-to-speech when real-time voice arrives.

**Avoid "thinking" models for voice.** Plain `qwen3:4b` and `qwen3:8b` are reasoning models:
in testing they spent their whole token budget thinking silently and replied with nothing, and
their thinking could not be switched off. The platform hides any reasoning text it receives and
warns in the playground ("reasoned silently before answering"), but such models are too slow for
conversation. Use instruct (non-thinking) variants.

**Cold starts.** Ollama unloads idle models after 5 minutes. When a conversation starts with a
self-hosted model, the platform sends a one-token warm-up request so the model is loaded and
the system prompt is pre-processed before the first reply. In testing this reduced the first
reply from 12.4 s to 0.38 s.

## 1. Language model (Ollama)

```bash
ollama pull qwen3:4b-instruct      # or: ollama pull llama3.1:8b
```

Add the provider on **Providers -> Add provider -> OpenAI-compatible LLM**:

| Where the API runs | Base URL |
|---|---|
| Development (`pnpm dev`) | `http://127.0.0.1:11434/v1` |
| Docker deployment | `http://host.docker.internal:11434/v1` |

Leave the API key empty. In the agent, pick the provider and type or select the model name.

## 2. Speech services (Docker)

```bash
docker compose --profile local-ai up -d        # starts kokoro and speaches (CPU images)
```

Download a Whisper model into speaches once:

```bash
uvx speaches-cli model download Systran/faster-distil-whisper-small.en
# set SPEACHES_BASE_URL=http://127.0.0.1:8001 if the CLI cannot find the server
```

| Service | Provider type | Base URL from the Docker API | Base URL from `pnpm dev` | Model field |
|---|---|---|---|---|
| Kokoro | OpenAI-compatible TTS | `http://kokoro:8880/v1` | `http://127.0.0.1:8880/v1` | `kokoro` |
| speaches | Whisper-compatible STT | `http://speaches:8000/v1` | `http://127.0.0.1:8001/v1` | `Systran/faster-distil-whisper-small.en` |

**GPU acceleration** (NVIDIA) for Whisper, about 10 times faster (base.en: 0.31 s instead of 1.3 s):

```bash
docker compose -f compose.yaml -f compose.gpu.yaml --profile local-ai up -d
```

Kokoro stays on CPU: the current `kokoro-fastapi-gpu` image does not support RTX 50-series cards
(its PyTorch build stops before compute capability 12.0), and on CPU it synthesizes a short
sentence in about 0.4-1.2 s. Whisper is kept loaded permanently (`WHISPER__TTL=-1`).

Whisper models on CPU for comparison (one 4 s utterance, warm): tiny.en 0.75 s, base.en 1.3 s,
distil-small.en 3.5 s; all transcribed it correctly.

## Security

Self-hosted servers live on private networks, which the platform blocks by default in
production. Set `PROVIDER_ALLOW_PRIVATE_NETWORKS=true` in `.env` to allow them. Cloud metadata
addresses stay blocked regardless. The local-ai ports are bound to `127.0.0.1` only.

## Free cloud alternatives

Gemini (free tier), Groq and OpenRouter free models work through the existing providers
("Google Gemini" and "OpenAI-compatible LLM"). They are rate limited, their terms change, and
free tiers may use your data for training. Prefer local models for anything private.
