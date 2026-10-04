from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, field_validator

from app.providers.interfaces import Capability, ProviderKind
from app.schemas.common import ApiModel, RequestModel

MAX_VALUE_LENGTH = 4096


class ProviderFieldOut(ApiModel):
    name: str
    label: str
    secret: bool
    required: bool
    input: Literal["password", "url", "text", "multiline"]
    placeholder: str | None
    help: str | None


class ProviderKindOut(ApiModel):
    kind: ProviderKind
    capabilities: list[Capability]
    default_model: str | None


class PriceFieldOut(ApiModel):
    name: str
    kind: ProviderKind
    label: str
    unit: str


class ProviderOut(ApiModel):
    slug: str
    name: str
    description: str
    docs_url: str
    fields: list[ProviderFieldOut]
    kinds: list[ProviderKindOut]
    price_fields: list[PriceFieldOut]


def _check_values(values: dict[str, str]) -> dict[str, str]:
    for key, value in values.items():
        if len(key) > 64 or len(value) > MAX_VALUE_LENGTH:
            raise ValueError("field names or values are too long")
    return {k: v.strip() for k, v in values.items()}


class CredentialCreate(RequestModel):
    provider: str = Field(min_length=1, max_length=40)
    label: str = Field(min_length=1, max_length=80)
    values: dict[str, str] = Field(
        description="Field values keyed by the provider's field names (secrets included)."
    )

    _values = field_validator("values")(_check_values)


class CredentialUpdate(RequestModel):
    label: str | None = Field(default=None, min_length=1, max_length=80)
    values: dict[str, str] | None = Field(
        default=None,
        description=(
            "Fields to change. Secret fields are replaced (key rotation); omitted ones are kept."
        ),
    )

    _values = field_validator("values")(lambda v: _check_values(v) if v is not None else v)


class CredentialOut(ApiModel):
    id: uuid.UUID
    provider: str
    label: str
    kinds: list[ProviderKind]
    config: dict[str, Any]
    secret_hint: str | None
    created_by_user_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    last_tested_at: datetime | None
    last_test_ok: bool | None
    last_test_message: str | None
    prices: dict[str, float]


class PricesUpdate(RequestModel):
    """Prices in USD; null removes a price. Unknown names are rejected."""

    prices: dict[str, float | None] = Field(max_length=10)

    @field_validator("prices")
    @classmethod
    def _valid(cls, value: dict[str, float | None]) -> dict[str, float | None]:
        from app.usage.pricing import FIELD_NAMES

        unknown = sorted(set(value) - FIELD_NAMES)
        if unknown:
            raise ValueError("Unknown price fields: " + ", ".join(unknown))
        for price in value.values():
            if price is not None and not 0 <= price <= 1_000_000:
                raise ValueError("Prices must be between 0 and 1,000,000")
        return value


class CredentialTestResult(ApiModel):
    ok: bool
    kind: ProviderKind
    latency_ms: int
    error_code: str | None = None
    message: str


class ModelOut(ApiModel):
    id: str
    name: str | None


class VoiceOut(ApiModel):
    id: str
    name: str
    language: str | None
    description: str | None


class SpeechPreviewRequest(RequestModel):
    text: str = Field(min_length=1, max_length=300)
    voice: str = Field(min_length=1, max_length=200)
    model: str | None = Field(default=None, max_length=120)
