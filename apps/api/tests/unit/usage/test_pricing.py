from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from opentelemetry.sdk.trace import TracerProvider

from app.core.telemetry import EXCLUDED_URLS, add_trace_ids, span_between
from app.providers.interfaces import ProviderKind
from app.usage.pricing import FIELD_NAMES, Quantities, cost, fields_for
from app.usage.recorder import estimate_tokens, snapshot_credential, usage_event
from app.usage.reports import Window


def test_costs_per_kind() -> None:
    q = Quantities(input_tokens=2_000_000, output_tokens=500_000, characters=250_000, seconds=90)
    llm = {"llm_input_per_mtok": 0.15, "llm_output_per_mtok": 0.6}
    assert cost("llm", q, llm) == pytest.approx(0.6)
    # An unpriced output side counts as free.
    assert cost("llm", q, {"llm_input_per_mtok": 1}) == pytest.approx(2.0)
    assert cost("llm", q, {}) is None
    assert cost("stt", q, {"stt_per_minute": 0.006}) == pytest.approx(0.009)
    assert cost("tts", q, {"tts_per_mchar": 15}) == pytest.approx(3.75)
    assert cost("embedding", q, {"embedding_per_mtok": 0.02}) == pytest.approx(0.04)
    assert cost("telephony", q, {"telephony_per_minute": 0.014}) == pytest.approx(0.021)
    assert cost("tts", q, {"stt_per_minute": 1}) is None
    assert cost("tts", q, {"tts_per_mchar": "free"}) is None  # type: ignore[dict-item]


def test_price_fields_follow_provider_kinds() -> None:
    names = [f.name for f in fields_for([ProviderKind.LLM, ProviderKind.EMBEDDING])]
    assert names == ["llm_input_per_mtok", "llm_output_per_mtok", "embedding_per_mtok"]
    assert "telephony_per_minute" in FIELD_NAMES


def test_usage_helpers() -> None:
    assert estimate_tokens(0) == 0
    assert estimate_tokens(3) == 1
    assert estimate_tokens(400) == 100
    assert snapshot_credential({"llm": {"credential_id": "not-a-uuid"}}, "llm") is None
    assert snapshot_credential({}, "voice") is None
    event = usage_event(
        workspace_id=uuid.uuid4(),
        kind="llm",
        source="chat",
        provider="x" * 50,
        input_tokens=-5,
        model="",
    )
    assert event.input_tokens == 0
    assert len(event.provider) == 32
    assert event.model is None


def test_report_window_days_in_time_zone() -> None:
    now = datetime(2026, 10, 4, 20, 0, tzinfo=UTC)  # already Oct 5 in Kolkata
    window = Window.last_days(3, "Asia/Kolkata", now)
    assert [d.isoformat() for d in window.days()] == ["2026-10-03", "2026-10-04", "2026-10-05"]
    assert window.start == datetime(2026, 10, 2, 18, 30, tzinfo=UTC)


def test_log_lines_carry_trace_ids() -> None:
    tracer = TracerProvider().get_tracer("test")
    assert add_trace_ids(None, "info", {}) == {}
    with tracer.start_as_current_span("work") as span:
        event = add_trace_ids(None, "info", {})
        assert event["trace_id"] == format(span.get_span_context().trace_id, "032x")
        assert len(event["span_id"]) == 16


def test_spans_and_exclusions() -> None:
    span_between("x", 1.0, 2.0, {"a": 1, "b": None})  # no exporter: a no-op that must not fail
    assert "v1/telephony/media" in EXCLUDED_URLS
    assert "v1/voice/ws" in EXCLUDED_URLS
