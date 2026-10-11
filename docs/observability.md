# Observability: analytics, usage, costs and telemetry

The platform measures itself in three ways (plus budgets and exports, below):

1. **Usage metering**: every conversation records the billable work it caused:
   model tokens, transcribed audio, spoken characters, embedding tokens and
   phone minutes.
2. **Analytics page** (and `GET /v1/analytics`): activity, response times,
   phone calls, tool use, usage and estimated cost, per day and per agent.
3. **OpenTelemetry**: traces and metrics exported to any OTLP backend, with a
   free self-hosted Grafana stack bundled as a Docker Compose profile.

## Usage metering

| Kind | Recorded | When | Source of the numbers |
|---|---|---|---|
| Language model | input and output tokens | each text reply (including the workflow step check); each voice or phone call | provider usage reports (text: the API response; voice: pipecat usage metrics) |
| Speech-to-text | seconds of audio | each voice or phone call | the speech service's report, else caller speech measured by voice detection (marked *estimated*); Deepgram (streaming) bills the whole call |
| Text-to-speech | characters | each voice or phone call | text sent to the voice service |
| Embeddings | tokens | each indexed document, each knowledge search | estimated from text length (about 4 characters per token), marked *estimated* |
| Phone | seconds | each finished phone call | the call's duration |

Usage rows live in `usage_events` (workspace, agent, conversation,
credential, provider, kind, model, quantities). Metering never breaks a
conversation: a failed write is logged and the conversation continues.

## Prices and costs

Costs are estimates. The platform does not ship price lists (prices change and
differ per contract). Set your own prices on the **Providers** page, using the
dollar button on each provider:

| Price | Unit |
|---|---|
| Input tokens / Output tokens | USD per 1M tokens |
| Speech-to-text | USD per audio minute |
| Text-to-speech | USD per 1M characters |
| Embeddings | USD per 1M tokens |
| Phone calls | USD per call minute |

Enter `0` for free or self-hosted services (local Ollama, Whisper, Kokoro).
Usage without a price is never guessed: reports show it as **No price**, and the
total says which providers are missing. Costs are computed when a report is
read, so changing a price also updates past periods.

## Analytics page

Filters: last 7, 30 or 90 days, and one agent or all. Days follow the viewer's
time zone.

* **Tiles**: conversations by channel, typical (median) voice response time
  with the 95th percentile, phone calls with minutes and answer rate, and the
  estimated cost.
* **Charts**: conversations per day by channel (text chat, browser voice,
  phone) and estimated cost per day. Both have hover details and a table view.
* **Response times**: median voice-to-voice, speech-to-text, model first word
  and voice first audio; text chat first word; interrupted and failed replies.
* **Tools**: calls, failures and typical/slowest-5% duration per function
  (test runs from the Tools page are excluded).
* **Usage and cost by provider**, and **Agents**: conversations, voice
  response time and cost per agent (`+` marks a cost with unpriced usage).

Everything is computed from the platform's own records (conversations,
messages, calls, tool traces, usage), so reports need no separate data
pipeline and match the transcripts exactly.

## Monthly budgets and alerts

Admins set limits per calendar month (UTC) on the Analytics page (**Monthly limits** card):

| Limit | Counts |
|---|---|
| Cost (USD) | Estimated cost of priced usage, from the prices above |
| Conversations | Conversations started (text, browser voice and phone) |
| Phone minutes | Minutes of phone calls |

* **Alerts**: at the chosen percentages (default 80 and 100, up to 10 between 1 and 200) the
  owners and admins get an email (when email is set up) and a `usage.threshold_reached`
  webhook is sent ([webhooks.md](webhooks.md)). Each percentage alerts once a month.
* **Hard limit** (optional): once a limit is reached, new text conversations, browser voice
  calls and phone calls are refused ("This workspace reached its monthly limit"); incoming
  calls are declined and campaigns stop placing calls. Conversations already running finish.
  The check is cached for up to a minute, so usage can pass a limit by about a minute of
  activity. Raising the limit takes effect at once.
* Usage is checked for alerts by a worker in each API process every 5 minutes (`BUDGET_WORKER`).

## Usage export (CSV)

**Export CSV** on the Analytics page (or `GET /v1/usage/export?days=30&timezone=Europe/Berlin`,
1 to 366 days) downloads one row per day, agent, provider and kind of usage: tokens, characters,
seconds, requests and the estimated cost at current prices. Text cells that start with `=`,
`+`, `-` or `@` are prefixed with `'` so spreadsheet programs never run them as formulas.

## OpenTelemetry

Set `OTEL_EXPORTER_OTLP_ENDPOINT` (OTLP over HTTP, for example
`http://otel-lgtm:4318`) and restart the API. Unset, telemetry is off and
costs nothing.

**Traces**

* every HTTP request (FastAPI), database query (SQLAlchemy) and outgoing HTTP
  request (provider, tool, MCP and phone APIs);
* `voice.reply`: one span per voice reply, from the end of the caller's speech
  to the first agent audio, with `pv.stt_ms`, `pv.llm_ms`, `pv.tts_ms`,
  `pv.voice_to_voice_ms`, the model and whether it was interrupted;
* `tool.call` (function, source, status) and `phone.call` (direction, status,
  provider, duration).

Log lines carry `trace_id` and `span_id`, so a log line leads to its trace.

**Metrics** (Prometheus names after OTLP conversion)

| Metric | Labels |
|---|---|
| `pv_conversations_total` | channel |
| `pv_voice_reply_latency_milliseconds` (histogram) | stage (stt, llm, tts, voice_to_voice), model |
| `pv_tool_calls_total`, `pv_tool_duration_milliseconds` | status, source |
| `pv_phone_calls_total` | direction, status |
| `pv_llm_tokens_total` | direction (input, output), provider, model, source |
| `pv_stt_audio_seconds_total`, `pv_tts_characters_total`, `pv_embedding_tokens_total`, `pv_phone_duration_seconds_total` | provider, model, source |
| `http_server_duration_milliseconds` and friends | method, route, status |

**Privacy**: URLs that carry secrets (the voice and phone media WebSockets,
whose path or query holds a session token) are not traced, health probes are
skipped, and the background workers' polling is not traced. Request and
response bodies, headers and SQL parameters are never recorded.

### Free self-hosted stack (Grafana, Tempo, Prometheus, Loki)

```bash
# .env
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-lgtm:4318

docker compose --profile observability up -d
```

Open Grafana at http://127.0.0.1:3001 (bound to this machine only). Explore
**Tempo** for traces (search `service.name = project-voice-api`) and
**Prometheus** for metrics, for example:

```promql
histogram_quantile(0.95, sum by (le) (rate(pv_voice_reply_latency_milliseconds_bucket{stage="voice_to_voice"}[15m])))
sum by (provider, direction) (increase(pv_llm_tokens_total[1d]))
```

The bundle (`grafana/otel-lgtm`) is meant for a single server. For larger
deployments point `OTEL_EXPORTER_OTLP_ENDPOINT` at your own collector.

Spans and metrics are batched and exported in the background, off the reply
path. Measured with the simulated phone call (`tests/live/twilio_call.py`, warm
local models, phone-line time from the end of the caller's speech to the first
agent audio):

| Setup on the same PC | Reply time |
|---|---|
| Telemetry off | 2.1-4.8 s |
| Telemetry on, exporter running | 2.1-2.5 s |
| Telemetry on, Grafana bundle running on the same PC | 5.8-7.4 s |

The exporter makes no measurable difference. The Grafana bundle does: it
needs about 1 GB of memory and a lot of CPU, which competes with CPU-based
voice models (Kokoro). Run it on another machine, or only while you need it,
if voice models share the CPU.

### Settings

| Variable | Default | Meaning |
|---|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | empty (off) | OTLP/HTTP base URL; `/v1/traces` and `/v1/metrics` are appended |
| `OTEL_SERVICE_NAME` | `project-voice-api` | `service.name` of traces and metrics |
| `OTEL_METRIC_INTERVAL_SECONDS` | 15 | How often metrics are exported |

## Not built yet

Browser (dashboard) telemetry.
