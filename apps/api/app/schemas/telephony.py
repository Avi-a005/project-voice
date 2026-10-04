from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator

from app.schemas.common import ApiModel, RequestModel

MAX_CONTACTS_PER_REQUEST = 5000


# --- Phone numbers -------------------------------------------------------------


class PhoneNumberCreate(RequestModel):
    credential_id: uuid.UUID
    number: str = Field(min_length=7, max_length=24)
    label: str = Field(default="", max_length=80)
    provider_ref: str | None = Field(default=None, max_length=80)
    inbound_agent_id: uuid.UUID | None = None
    inbound_enabled: bool = True


class PhoneNumberUpdate(RequestModel):
    label: str | None = Field(default=None, max_length=80)
    inbound_agent_id: uuid.UUID | None = None  # send null to stop answering calls
    inbound_enabled: bool | None = None


class PhoneNumberOut(ApiModel):
    id: uuid.UUID
    credential_id: uuid.UUID
    provider: str
    number: str
    label: str
    provider_ref: str | None
    inbound_agent_id: uuid.UUID | None
    inbound_enabled: bool
    inbound_url: str
    events_url: str
    created_at: datetime


class OwnedNumberOut(ApiModel):
    number: str
    provider_ref: str | None
    label: str
    added: bool


class ConnectNumberOut(ApiModel):
    configured: bool
    inbound_url: str
    events_url: str
    message: str


class TelephonySetupOut(ApiModel):
    """Where phone providers must reach the platform."""

    public_url: str
    reachable: bool  # https and not a local address
    message: str


# --- Calls -----------------------------------------------------------------------


class CallCreate(RequestModel):
    agent_id: uuid.UUID
    phone_number_id: uuid.UUID
    to: str = Field(min_length=7, max_length=24)
    version: int | None = Field(default=None, ge=1)
    variables: dict[str, str] = Field(default_factory=dict, max_length=50)


class CallOut(ApiModel):
    id: uuid.UUID
    direction: str
    status: str
    provider: str
    from_number: str
    to_number: str
    agent_id: uuid.UUID | None
    agent_version: int | None
    phone_number_id: uuid.UUID | None
    conversation_id: uuid.UUID | None
    campaign_id: uuid.UUID | None
    variables: dict[str, str]
    error: str | None
    created_at: datetime
    answered_at: datetime | None
    ended_at: datetime | None
    duration_seconds: int | None
    answered_by: str | None = None
    transferred_to: str | None = None
    cost: float | None = Field(
        default=None, description="Cost of the call's usage (USD, priced usage only)"
    )


# --- Campaigns -------------------------------------------------------------------


def _check_timezone(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("Unknown time zone: " + value) from exc
    return value


class CampaignSettings(RequestModel):
    max_concurrent: int = Field(default=1, ge=1, le=20)
    max_attempts: int = Field(default=2, ge=1, le=5)
    retry_minutes: int = Field(default=30, ge=1, le=24 * 60)
    window_start: int = Field(default=9 * 60, ge=0, le=24 * 60 - 1)
    window_end: int = Field(default=20 * 60, ge=0, le=24 * 60)
    timezone: str = Field(default="UTC", max_length=64)
    voicemail_action: Literal["continue", "hang_up", "leave_message"] = "continue"
    voicemail_message: str = Field(default="", max_length=1000)

    _tz = field_validator("timezone")(_check_timezone)

    @model_validator(mode="after")
    def _message_needed(self) -> CampaignSettings:
        if self.voicemail_action == "leave_message" and not self.voicemail_message.strip():
            raise ValueError("Write the voicemail message to leave")
        return self


class CampaignCreate(CampaignSettings):
    name: str = Field(min_length=1, max_length=80)
    agent_id: uuid.UUID
    agent_version: int | None = Field(default=None, ge=1)
    phone_number_id: uuid.UUID


class CampaignUpdate(RequestModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    agent_version: int | None = Field(default=None, ge=1)
    phone_number_id: uuid.UUID | None = None
    max_concurrent: int | None = Field(default=None, ge=1, le=20)
    max_attempts: int | None = Field(default=None, ge=1, le=5)
    retry_minutes: int | None = Field(default=None, ge=1, le=24 * 60)
    window_start: int | None = Field(default=None, ge=0, le=24 * 60 - 1)
    window_end: int | None = Field(default=None, ge=0, le=24 * 60)
    timezone: str | None = Field(default=None, max_length=64)
    voicemail_action: Literal["continue", "hang_up", "leave_message"] | None = None
    voicemail_message: str | None = Field(default=None, max_length=1000)

    _tz = field_validator("timezone")(_check_timezone)


class ContactCounts(ApiModel):
    pending: int = 0
    calling: int = 0
    done: int = 0
    failed: int = 0
    canceled: int = 0


class CampaignOut(ApiModel):
    id: uuid.UUID
    name: str
    agent_id: uuid.UUID
    agent_version: int | None
    phone_number_id: uuid.UUID
    status: str
    max_concurrent: int
    max_attempts: int
    retry_minutes: int
    window_start: int
    window_end: int
    timezone: str
    voicemail_action: str = "continue"
    voicemail_message: str = ""
    last_error: str | None
    contacts: ContactCounts
    created_at: datetime
    updated_at: datetime


class ContactIn(RequestModel):
    phone: str = Field(min_length=7, max_length=24)
    name: str = Field(default="", max_length=120)
    variables: dict[str, str] = Field(default_factory=dict, max_length=50)


class ContactsAdd(RequestModel):
    """Either a list of contacts or CSV text with a `phone` column (other columns:
    `name`, and any agent variables)."""

    contacts: list[ContactIn] = Field(default_factory=list, max_length=MAX_CONTACTS_PER_REQUEST)
    csv: str | None = Field(default=None, max_length=900_000)

    @model_validator(mode="after")
    def _one_source(self) -> ContactsAdd:
        if not self.contacts and not self.csv:
            raise ValueError("Send contacts or csv")
        return self


class ContactsAddOut(ApiModel):
    added: int
    skipped: int  # already in the campaign
    errors: list[str]


class ContactOut(ApiModel):
    id: uuid.UUID
    phone: str
    name: str
    variables: dict[str, str]
    status: str
    attempts: int
    next_attempt_at: datetime | None
    last_outcome: str | None
    last_error: str | None
    created_at: datetime


CampaignAction = Literal["start", "pause", "cancel"]
