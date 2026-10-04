"""OpenTelemetry traces and metrics.

Off unless OTEL_EXPORTER_OTLP_ENDPOINT is set. Then the API exports, over OTLP
(HTTP/protobuf):

* traces: every HTTP request, database query and outgoing provider/tool request,
  plus one span per voice reply (with its stage timings), tool call and phone call;
* metrics: request rates and latencies (from the instrumentation), and the
  platform metrics below (conversations, reply latency, tool calls, phone
  calls, tokens, speech seconds, voice characters, phone minutes).

Log lines carry `trace_id` and `span_id` when they happen inside a trace.

Instruments are created on the global (proxy) meter, so code can record
metrics whether or not telemetry is configured; without an exporter they are
no-ops. Paths that carry secrets in the URL (the voice and call media
WebSockets) are excluded from tracing.
"""

from __future__ import annotations

from collections.abc import Callable, MutableMapping
from datetime import datetime
from typing import TYPE_CHECKING, Any

from opentelemetry import metrics, trace

if TYPE_CHECKING:
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncEngine

    from app.core.config import Settings
    from app.models import UsageEvent

SCOPE = "project-voice"
# Requests not traced: health probes, and WebSockets whose URL holds a token.
EXCLUDED_URLS = "healthz,readyz,v1/voice/ws,v1/telephony/media"

_meter = metrics.get_meter(SCOPE)
tracer = trace.get_tracer(SCOPE)

CONVERSATIONS = _meter.create_counter(
    "pv.conversations", unit="{conversation}", description="Conversations started, by channel"
)
REPLY_LATENCY = _meter.create_histogram(
    "pv.voice.reply.latency",
    unit="ms",
    description="Voice reply stage timings (stage=stt|llm|tts|voice_to_voice)",
)
TOOL_CALLS = _meter.create_counter(
    "pv.tool.calls", unit="{call}", description="Tool calls by status"
)
TOOL_DURATION = _meter.create_histogram("pv.tool.duration", unit="ms", description="Tool call time")
PHONE_CALLS = _meter.create_counter(
    "pv.phone.calls", unit="{call}", description="Finished phone calls by direction and status"
)
LLM_TOKENS = _meter.create_counter("pv.llm.tokens", unit="{token}", description="Model tokens")
STT_SECONDS = _meter.create_counter("pv.stt.audio", unit="s", description="Transcribed audio")
TTS_CHARACTERS = _meter.create_counter(
    "pv.tts.characters", unit="{char}", description="Spoken text"
)
EMBEDDING_TOKENS = _meter.create_counter(
    "pv.embedding.tokens", unit="{token}", description="Embedded tokens (may be estimated)"
)
PHONE_SECONDS = _meter.create_counter("pv.phone.duration", unit="s", description="Phone call time")

_configured = False


def record_usage_metric(event: UsageEvent) -> None:
    attrs = {"provider": event.provider, "source": event.source, "model": event.model or ""}
    if event.kind == "llm":
        LLM_TOKENS.add(event.input_tokens, {**attrs, "direction": "input"})
        LLM_TOKENS.add(event.output_tokens, {**attrs, "direction": "output"})
    elif event.kind == "stt":
        STT_SECONDS.add(event.seconds, attrs)
    elif event.kind == "tts":
        TTS_CHARACTERS.add(event.characters, attrs)
    elif event.kind == "embedding":
        EMBEDDING_TOKENS.add(event.input_tokens, attrs)
    elif event.kind == "telephony":
        PHONE_SECONDS.add(event.seconds, attrs)


def span_between(
    name: str, start: datetime | float, end: datetime | float, attributes: dict[str, Any]
) -> None:
    """Records a finished span with explicit start and end (seconds since the
    epoch, or datetimes)."""

    def ns(value: datetime | float) -> int:
        seconds = value.timestamp() if isinstance(value, datetime) else value
        return int(seconds * 1_000_000_000)

    clean = {k: v for k, v in attributes.items() if v is not None}
    span = tracer.start_span(name, start_time=ns(start), attributes=clean)
    span.end(end_time=ns(end))


def add_trace_ids(
    logger: Any, method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """structlog processor: trace and span ids of the current span, if any."""
    context = trace.get_current_span().get_span_context()
    if context.is_valid:
        event_dict["trace_id"] = format(context.trace_id, "032x")
        event_dict["span_id"] = format(context.span_id, "016x")
    return event_dict


def setup_telemetry(app: FastAPI, settings: Settings) -> Callable[[AsyncEngine], None] | None:
    """Installs exporters and instruments the app. Returns a hook that also
    instruments the database engine (created later, in the lifespan), or None
    when telemetry is off."""
    global _configured
    endpoint = settings.otel_exporter_otlp_endpoint
    if not endpoint:
        return None
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    base = endpoint.rstrip("/")
    if not _configured:  # providers are process-wide and can be set once
        resource = Resource.create(
            {
                "service.name": settings.otel_service_name,
                "deployment.environment.name": settings.env,
            }
        )
        tracer_provider = TracerProvider(resource=resource)
        tracer_provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=base + "/v1/traces"))
        )
        trace.set_tracer_provider(tracer_provider)
        reader = PeriodicExportingMetricReader(
            OTLPMetricExporter(endpoint=base + "/v1/metrics"),
            export_interval_millis=settings.otel_metric_interval_seconds * 1000,
        )
        metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[reader]))
        HTTPXClientInstrumentor().instrument()
        _configured = True
    FastAPIInstrumentor.instrument_app(app, excluded_urls=EXCLUDED_URLS)

    def instrument_engine(engine: AsyncEngine) -> None:
        # The instrumentation declares support up to SQLAlchemy 2.0; it only uses
        # the stable engine event API, which 2.1 keeps (checked by our tests).
        SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine, skip_dep_check=True)

    return instrument_engine
