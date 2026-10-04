"""Prices for cost reports.

Each provider credential can carry prices (USD) for the kinds it serves. Costs
are computed when a report is read: quantity x price. A kind without a price
has an unknown cost (shown as such), never a guessed one.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.providers.interfaces import ProviderKind

CURRENCY = "USD"


@dataclass(frozen=True, slots=True)
class PriceField:
    name: str
    kind: ProviderKind
    label: str
    unit: str


PRICE_FIELDS: tuple[PriceField, ...] = (
    PriceField("llm_input_per_mtok", ProviderKind.LLM, "Input tokens", "per 1M tokens"),
    PriceField("llm_output_per_mtok", ProviderKind.LLM, "Output tokens", "per 1M tokens"),
    PriceField("stt_per_minute", ProviderKind.STT, "Speech-to-text", "per audio minute"),
    PriceField("tts_per_mchar", ProviderKind.TTS, "Text-to-speech", "per 1M characters"),
    PriceField("embedding_per_mtok", ProviderKind.EMBEDDING, "Embeddings", "per 1M tokens"),
    PriceField("telephony_per_minute", ProviderKind.TELEPHONY, "Phone calls", "per call minute"),
)
FIELD_NAMES = frozenset(f.name for f in PRICE_FIELDS)


def fields_for(kinds: list[ProviderKind]) -> list[PriceField]:
    return [f for f in PRICE_FIELDS if f.kind in kinds]


@dataclass(slots=True)
class Quantities:
    input_tokens: int = 0
    output_tokens: int = 0
    characters: int = 0
    seconds: float = 0.0

    def add(self, other: Quantities) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.characters += other.characters
        self.seconds += other.seconds


def cost(kind: str, q: Quantities, prices: dict[str, float]) -> float | None:
    """Cost of the quantities for one kind, or None when no price is set."""

    def price(name: str) -> float | None:
        value = prices.get(name)
        return float(value) if isinstance(value, int | float) else None

    if kind == ProviderKind.LLM:
        p_in, p_out = price("llm_input_per_mtok"), price("llm_output_per_mtok")
        if p_in is None and p_out is None:
            return None
        return (q.input_tokens * (p_in or 0) + q.output_tokens * (p_out or 0)) / 1_000_000
    per_unit = {
        ProviderKind.STT: ("stt_per_minute", q.seconds / 60),
        ProviderKind.TTS: ("tts_per_mchar", q.characters / 1_000_000),
        ProviderKind.EMBEDDING: ("embedding_per_mtok", q.input_tokens / 1_000_000),
        ProviderKind.TELEPHONY: ("telephony_per_minute", q.seconds / 60),
    }.get(ProviderKind(kind))
    if per_unit is None:
        return None
    value = price(per_unit[0])
    return None if value is None else value * per_unit[1]
