from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import Field, field_validator

from app.schemas.common import ApiModel, RequestModel


class WindowOut(ApiModel):
    start: datetime
    end: datetime
    timezone: str


class ConversationTotals(ApiModel):
    total: int
    by_channel: dict[str, int]


class DayOut(ApiModel):
    date: str
    conversations: dict[str, int]
    cost: float


class VoiceStats(ApiModel):
    replies: int
    voice_to_voice_p50_ms: int | None
    voice_to_voice_p95_ms: int | None
    llm_p50_ms: int | None
    stt_p50_ms: int | None
    tts_p50_ms: int | None
    interrupted_rate: float | None


class ChatStats(ApiModel):
    replies: int
    first_word_p50_ms: int | None
    first_word_p95_ms: int | None
    errors: int


class CallStats(ApiModel):
    total: int
    inbound: int
    outbound: int
    answered: int
    answer_rate: float | None
    minutes: float
    average_seconds: int | None
    by_status: dict[str, int]


class ToolFunctionStats(ApiModel):
    name: str
    calls: int
    errors: int
    p50_ms: int | None
    p95_ms: int | None


class ToolStats(ApiModel):
    calls: int
    errors: int
    error_rate: float | None
    functions: list[ToolFunctionStats]


class UsageLine(ApiModel):
    kind: str
    provider: str
    model: str | None
    credential_id: uuid.UUID | None
    credential_label: str | None
    input_tokens: int
    output_tokens: int
    characters: int
    seconds: float
    requests: int
    cost: float | None  # None: no price set for this provider and kind
    estimated: bool


class CostOut(ApiModel):
    total: float
    unpriced: list[str]  # "provider kind" pairs without a price (cost unknown)


class AgentStats(ApiModel):
    agent_id: uuid.UUID
    name: str
    conversations: int
    voice_to_voice_p50_ms: int | None
    cost: float
    cost_complete: bool


class AnalyticsOut(ApiModel):
    window: WindowOut
    currency: str
    conversations: ConversationTotals
    daily: list[DayOut]
    voice: VoiceStats
    chat: ChatStats
    calls: CallStats
    tools: ToolStats
    usage: list[UsageLine]
    cost: CostOut
    agents: list[AgentStats]


class BudgetUpdate(RequestModel):
    monthly_cost_limit: float | None = Field(default=None, gt=0, le=1_000_000)
    monthly_conversation_limit: int | None = Field(default=None, ge=1, le=10_000_000)
    monthly_call_minutes_limit: int | None = Field(default=None, ge=1, le=10_000_000)
    alert_percents: list[int] = Field(default_factory=lambda: [80, 100], max_length=10)
    hard_limit: bool = Field(
        default=False, description="Refuse new conversations and calls once a limit is reached"
    )

    @field_validator("alert_percents")
    @classmethod
    def _percents(cls, value: list[int]) -> list[int]:
        if any(p < 1 or p > 200 for p in value):
            raise ValueError("Alert percentages must be between 1 and 200")
        return value


class BudgetLimitOut(ApiModel):
    limit: str = Field(description="cost | conversations | call_minutes")
    used: float
    max: float
    percent: float


class BudgetOut(ApiModel):
    monthly_cost_limit: float | None
    monthly_conversation_limit: int | None
    monthly_call_minutes_limit: int | None
    alert_percents: list[int]
    hard_limit: bool
    period: str = Field(description="Calendar month (UTC), e.g. 2026-10")
    period_start: datetime
    cost: float = Field(description="Cost so far this month (USD, priced usage only)")
    unpriced: list[str] = Field(description="Usage without a price (not in the cost)")
    conversations: int
    call_minutes: float
    limits: list[BudgetLimitOut]
    blocked: bool = Field(description="New conversations and calls are being refused")
