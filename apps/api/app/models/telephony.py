from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPrimaryKey


class PhoneNumber(UUIDPrimaryKey, Timestamps, Base):
    """A phone number on a telephony account (a provider credential).

    Incoming calls to the number are answered by `inbound_agent_id`; outbound
    calls and campaigns use it as the caller ID.
    """

    __tablename__ = "phone_numbers"
    __table_args__ = (UniqueConstraint("workspace_id", "number"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False
    )
    credential_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("provider_credentials.id", ondelete="CASCADE"), index=True, nullable=False
    )
    number: Mapped[str] = mapped_column(String(16), nullable=False)  # E.164
    label: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    provider_ref: Mapped[str | None] = mapped_column(String(80))  # provider's id for the number
    inbound_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL"), index=True
    )
    inbound_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class PhoneCall(UUIDPrimaryKey, Base):
    """One phone call: inbound or outbound, with its provider status."""

    __tablename__ = "phone_calls"
    __table_args__ = (
        Index("ix_phone_calls_workspace_created", "workspace_id", "created_at"),
        Index("ix_phone_calls_provider_call", "provider", "provider_call_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    phone_number_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("phone_numbers.id", ondelete="SET NULL"), index=True
    )
    credential_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("provider_credentials.id", ondelete="SET NULL"), index=True
    )
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL"), index=True
    )
    agent_version: Mapped[int | None] = mapped_column(Integer)  # None = latest
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), index=True
    )
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), index=True
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaign_contacts.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_call_id: Mapped[str | None] = mapped_column(String(128))
    direction: Mapped[str] = mapped_column(String(8), nullable=False)  # inbound | outbound
    from_number: Mapped[str] = mapped_column(String(32), nullable=False)
    to_number: Mapped[str] = mapped_column(String(32), nullable=False)
    # queued | ringing | in_progress | completed | busy | no_answer | failed | canceled
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    variables: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    # Answering-machine detection: human | machine (None = not detected or not asked).
    answered_by: Mapped[str | None] = mapped_column(String(8))
    # The number the agent transferred the caller to.
    transferred_to: Mapped[str | None] = mapped_column(String(32))


class Campaign(UUIDPrimaryKey, Timestamps, Base):
    """An outbound calling campaign: one agent calls a list of contacts."""

    __tablename__ = "campaigns"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    agent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), index=True, nullable=False
    )
    agent_version: Mapped[int | None] = mapped_column(Integer)  # None = draft
    phone_number_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("phone_numbers.id", ondelete="CASCADE"), index=True, nullable=False
    )
    # draft | running | paused | completed | canceled
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)
    max_concurrent: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    retry_minutes: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    # Calling hours in the campaign time zone, minutes after midnight.
    window_start: Mapped[int] = mapped_column(Integer, default=9 * 60, nullable=False)
    window_end: Mapped[int] = mapped_column(Integer, default=20 * 60, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", nullable=False)
    # When an answering machine picks up: continue (the agent talks), hang_up (try
    # again later) or leave_message (the provider speaks `voicemail_message`).
    voicemail_action: Mapped[str] = mapped_column(
        String(16), default="continue", server_default="continue", nullable=False
    )
    voicemail_message: Mapped[str] = mapped_column(
        String(1000), default="", server_default="", nullable=False
    )
    last_error: Mapped[str | None] = mapped_column(String(500))  # why it was paused
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class CampaignContact(UUIDPrimaryKey, Base):
    """A person a campaign calls, with per-contact variables for the agent."""

    __tablename__ = "campaign_contacts"
    __table_args__ = (
        UniqueConstraint("campaign_id", "phone"),
        Index("ix_campaign_contacts_due", "campaign_id", "status", "next_attempt_at"),
    )

    campaign_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False
    )
    phone: Mapped[str] = mapped_column(String(16), nullable=False)  # E.164
    name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    variables: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    # pending | calling | done | failed | canceled
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_outcome: Mapped[str | None] = mapped_column(String(16))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
