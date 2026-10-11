# Real-time voice

Talk to any agent in the browser: open an agent, switch the playground to **Voice**, and press
**Start voice call**. Use headphones so the agent does not hear itself.

## How a call works

```
Browser mic --(16 kHz PCM, WebSocket)--> voice session (pipecat 1.12, inside the API)
   Silero VAD + Smart Turn -> speech-to-text -> agent LLM -> text-to-speech
Browser speaker <--(24 kHz PCM + JSON events)--
```

* **Turn-taking:** Silero detects speech; after a short pause (default 0.2 s, configurable) the
  Smart Turn model decides whether the caller has finished or is only pausing.
* **Barge-in:** speaking over the agent stops it immediately (can be switched off per agent).
* **Transcripts:** both sides are saved to the conversation as the call happens, with the
  timings of every agent reply.
* **Recording:** off by default. When enabled per agent, the call is saved as stereo WAV
  (caller left, agent right) and can be played from the playground or downloaded via the API.
  Recordings are kept in the `recordings` volume, or in any S3-compatible object store
  (AWS S3, Cloudflare R2, Backblaze B2, MinIO, RustFS) with `RECORDINGS_STORAGE=s3`; see
  [deployment.md](deployment.md#call-recordings-in-object-storage). Deleting a workspace deletes
  its recordings too.

## Latency for every reply

| Metric | Meaning |
|---|---|
| `stt_ms` | End of speech detected to final transcript |
| `llm_ms` | Model request to first word of the reply |
| `tts_ms` | First word to first synthesized audio (includes waiting for the first sentence) |
| `response_ms` | End of speech detected to agent audio playing |
| `voice_to_voice_ms` | `wait_ms + response_ms`: from when you stop talking until you hear the agent |

Measured on a laptop (RTX 5050 8 GB, GPU otherwise idle), free local stack, 0.2 s pause:

| Stage | Time |
|---|---|
| Whisper base.en on GPU (speaches) | 0.23-0.53 s |
| qwen3:4b-instruct first word (Ollama) | 0.08-0.13 s |
| Kokoro on CPU, first sentence | 0.70-0.84 s (first replies), up to 2 s for long sentences |
| **Voice-to-voice** | **1.4-1.7 s** for typical replies |

Kokoro on CPU is the largest remaining cost. The built-in voice rules ask the model to start
every reply with a short sentence, which is spoken while the rest is generated; this cut first
audio from about 1.0-1.4 s to 0.7-0.8 s.

**Pause trade-off:** with the default 0.2 s pause, the agent may start answering when a caller
pauses after a complete sentence ("My name is Ravi." ... "and my number is ..."). It stops as soon
as the caller continues, and the partial reply is saved as interrupted. Raise "Pause before
replying" to 0.5-0.8 s for callers who pause a lot.

Programs that use the GPU heavily (games, video encoding) slow every stage dramatically: during
testing with a game running, one transcription took 70 s instead of 0.3 s.

## Setting up an agent for voice

In the agent editor, tab **Model and voice**:

1. **Language model**: any OpenAI, OpenAI-compatible (Ollama, vLLM) or Anthropic credential.
2. **Voice**: OpenAI-compatible TTS (Kokoro), OpenAI, ElevenLabs or Cartesia, and a voice.
3. **Speech recognition**: Whisper-compatible (speaches), OpenAI or Deepgram.
4. **Call behavior**: pause before replying, interruptions, recording.

Starting a call checks the whole setup first and explains what is missing.

| Provider | Voice support | Verified live |
|---|---|---|
| Ollama / OpenAI-compatible LLM | yes | yes (qwen3:4b-instruct, llama3.1:8b) |
| speaches (Whisper) | yes | yes (GPU and CPU) |
| Kokoro-FastAPI | yes | yes (CPU) |
| OpenAI, Anthropic, Groq, Mistral, Azure OpenAI, Deepgram, ElevenLabs, Cartesia | wired through pipecat services | not tested live: needs your API keys |
| Google Gemini | not built for voice yet (text conversations only) | |

## Self-hosted speech services

See [local-ai.md](local-ai.md). On machines with an NVIDIA GPU, run speaches on the GPU:

```bash
docker compose -f compose.yaml -f compose.gpu.yaml --profile local-ai up -d
```

Kokoro stays on CPU: its current GPU image ships a PyTorch build that does not support RTX 50-series
(Blackwell, compute capability 12.0) cards. The platform warms self-hosted speech models when a
call starts, and speaches is configured to never unload Whisper (`WHISPER__TTL=-1`).

## Security

* Calls start over authenticated HTTP (`POST /v1/agents/{id}/voice-sessions`), which returns a
  single-use token valid for 60 seconds. Only a keyed digest of the token is stored in Redis.
* The WebSocket rejects foreign browser origins (cross-site WebSocket hijacking), expired or reused
  tokens, and calls beyond `VOICE_SESSIONS_PER_WORKSPACE` (default 3).
* Calls end after `VOICE_MAX_SESSION_MINUTES` (default 30) or 5 idle minutes.
* Provider base URLs pass the egress policy before the call starts, because pipecat services make
  their own HTTP requests. Speech synthesis for self-hosted servers uses the guarded client.
* Tokens in URLs (`?token=`) are redacted from all logs.

## Protocol (for custom clients)

Connect to `wss://<host>/api/v1/voice/ws?token=<token>`. Binary messages are 16-bit mono PCM:
16 kHz from client to server, 24 kHz from server to client. Text messages are JSON events with a
`type`: `ready`, `user_started_speaking`, `user_stopped_speaking`, `transcript`, `bot_text`,
`bot_started_speaking`, `bot_stopped_speaking`, `interrupt` (stop playback now), `turn_metrics`,
`tool_call` (`name`, `arguments`), `tool_result` (`name`, `status`, `duration_ms`), `workflow`
(`entered`, `node`, `ended`), `error`, `ended` (`reason`: `time_limit` or `workflow_end`).
`ready` lists the agent's `tools`; `turn_metrics` include `tool_ms` and `tools` when the reply
used tools (see [tools.md](tools.md)). Close codes: 4401 invalid or used token, 4403 origin not allowed, 4422 setup
incomplete, 4429 too many calls.

## Limits

* Browser calls use a WebSocket, which works on localhost, LANs and through the HTTPS proxy.
  Not built yet: WebRTC with a TURN relay, which would help calls over poor mobile networks.
* Browsers allow the microphone only on `localhost` or HTTPS pages.
* Phone calls reuse the same voice engine with the phone provider's media stream as the
  transport (Twilio, Telnyx, Vonage); see [telephony.md](telephony.md).
