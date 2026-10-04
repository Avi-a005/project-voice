"""Outbound campaigns: the dialer loop and contact bookkeeping.

The dialer runs in every API process (like the knowledge worker). Each tick it
looks at running campaigns, and for each one inside its calling hours it
claims due contacts (FOR UPDATE SKIP LOCKED, so processes never dial the same
contact) up to the free capacity: the campaign's own concurrency limit and the
workspace's voice line limit. A contact's call result decides what happens
next: done, retry later (busy / no answer / failed) or give up.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from opentelemetry.instrumentation.utils import suppress_instrumentation
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, NotFoundError, UnprocessableError
from app.core.logging import get_logger
from app.models import Agent, Campaign, CampaignContact, PhoneCall, PhoneNumber, Workspace
from app.telephony.base import FINAL_STATUSES, CallStatus
from app.webhooks.events import emit

log = get_logger(__name__)
TICK_SECONDS = 2.0
ACTIVE = [s.value for s in CallStatus if s not in FINAL_STATUSES]
RETRYABLE = frozenset({CallStatus.BUSY, CallStatus.NO_ANSWER, CallStatus.FAILED})
# A call that never reports back (webhooks unreachable) must not block a campaign.
RING_TIMEOUT = timedelta(minutes=3)


def in_window(campaign: Campaign, now: datetime) -> bool:
    try:
        local = now.astimezone(ZoneInfo(campaign.timezone))
    except ZoneInfoNotFoundError:
        local = now
    minute = local.hour * 60 + local.minute
    start, end = campaign.window_start, campaign.window_end
    if start == end:
        return True  # all day
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end  # window crosses midnight


async def settle_contact(db: AsyncSession, call: PhoneCall) -> None:
    """Applies a finished call's result to its campaign contact."""
    contact = await db.get(CampaignContact, call.contact_id) if call.contact_id else None
    if contact is None or contact.status != "calling":
        return
    campaign = await db.get(Campaign, contact.campaign_id)
    if campaign is None:
        return
    status = CallStatus(call.status)
    contact.last_outcome = status.value
    contact.last_error = call.error
    voicemail = call.answered_by == "machine" and campaign.voicemail_action != "continue"
    if voicemail:
        contact.last_outcome = (
            "voicemail_left" if campaign.voicemail_action == "leave_message" else "voicemail"
        )
    if voicemail and campaign.voicemail_action == "hang_up":
        # A machine answered: try again later to reach a person.
        if campaign.status != "canceled" and contact.attempts < campaign.max_attempts:
            contact.status = "pending"
            contact.next_attempt_at = datetime.now(UTC) + timedelta(minutes=campaign.retry_minutes)
        else:
            contact.status = "failed"
    elif status is CallStatus.COMPLETED:
        contact.status = "done"
    elif campaign.status == "canceled":
        contact.status = "canceled"
    elif status in RETRYABLE and contact.attempts < campaign.max_attempts:
        contact.status = "pending"
        contact.next_attempt_at = datetime.now(UTC) + timedelta(minutes=campaign.retry_minutes)
    else:
        contact.status = "failed"
    await db.commit()


class CampaignDialer:
    def __init__(self, state: Any) -> None:
        self.state = state

    async def run_forever(self) -> None:
        while True:
            try:
                # Background polling would add a trace every two seconds.
                with suppress_instrumentation():
                    await self.tick()
            except Exception:  # keep dialing after unexpected errors
                log.exception("campaign_dialer_error")
            await asyncio.sleep(TICK_SECONDS)

    async def tick(self) -> int:
        """One pass over running campaigns; returns how many calls were placed."""
        placed = 0
        async with self.state.sessionmaker() as db:
            await self._sweep(db)
            ids = list(await db.scalars(select(Campaign.id).where(Campaign.status == "running")))
            for campaign_id in ids:
                campaign = await db.get(Campaign, campaign_id)
                if campaign is not None and campaign.status == "running":
                    placed += await self._dial_campaign(db, campaign)
        return placed

    async def _sweep(self, db: AsyncSession) -> None:
        from app.telephony.service import TelephonyService

        now = datetime.now(UTC)
        longest = timedelta(minutes=self.state.settings.voice_max_session_minutes + 5)
        stale = await db.scalars(
            select(PhoneCall).where(
                or_(
                    (PhoneCall.status.in_([CallStatus.QUEUED.value, CallStatus.RINGING.value]))
                    & (PhoneCall.created_at < now - RING_TIMEOUT),
                    (PhoneCall.status == CallStatus.IN_PROGRESS.value)
                    & (PhoneCall.answered_at < now - longest),
                )
            )
        )
        service = TelephonyService(db, self.state)
        for call in list(stale):
            if call.status == CallStatus.IN_PROGRESS.value:
                await service.finish(call, CallStatus.COMPLETED)
            else:
                await service.finish(
                    call,
                    CallStatus.FAILED,
                    error="No status from the phone provider (check the webhook URL)",
                )

    async def _free_lines(self, db: AsyncSession, campaign: Campaign) -> int:
        from app.services.voice_sessions import VoiceSessionStore

        settings = self.state.settings
        in_flight = await db.scalar(
            select(func.count())
            .select_from(PhoneCall)
            .where(PhoneCall.campaign_id == campaign.id, PhoneCall.status.in_(ACTIVE))
        )
        ringing = await db.scalar(
            select(func.count())
            .select_from(PhoneCall)
            .where(
                PhoneCall.workspace_id == campaign.workspace_id,
                PhoneCall.status.in_([CallStatus.QUEUED.value, CallStatus.RINGING.value]),
            )
        )
        slots = VoiceSessionStore(self.state.redis, settings.secret_key.get_secret_value())
        workspace_free: int = (
            int(settings.voice_sessions_per_workspace)
            - await slots.active(campaign.workspace_id)
            - int(ringing or 0)
        )
        return min(int(campaign.max_concurrent) - int(in_flight or 0), workspace_free)

    async def _dial_campaign(self, db: AsyncSession, campaign: Campaign) -> int:
        from app.telephony.service import TelephonyService

        now = datetime.now(UTC)
        if not in_window(campaign, now):
            return 0
        free = await self._free_lines(db, campaign)
        if free <= 0:
            return 0
        due = list(
            await db.scalars(
                select(CampaignContact)
                .where(
                    CampaignContact.campaign_id == campaign.id,
                    CampaignContact.status == "pending",
                    or_(
                        CampaignContact.next_attempt_at.is_(None),
                        CampaignContact.next_attempt_at <= now,
                    ),
                )
                .order_by(CampaignContact.created_at, CampaignContact.phone)
                .limit(free)
                .with_for_update(skip_locked=True)
            )
        )
        if not due:
            await self._maybe_complete(db, campaign)
            return 0
        for contact in due:
            contact.status = "calling"
            contact.attempts += 1
        await db.commit()
        agent = await db.get(Agent, campaign.agent_id)
        number = await db.get(PhoneNumber, campaign.phone_number_id)
        workspace = await db.get(Workspace, campaign.workspace_id)
        if agent is None or number is None or workspace is None:
            await self._pause(db, campaign, due, "The agent or phone number was deleted")
            return 0
        service = TelephonyService(db, self.state)
        placed = 0
        for index, contact in enumerate(due):
            try:
                await service.dial(
                    workspace,
                    agent=agent,
                    number=number,
                    to=contact.phone,
                    variables=dict(contact.variables),
                    version=campaign.agent_version,
                    campaign=campaign,
                    contact=contact,
                )
                placed += 1
            except NotFoundError as exc:  # the phone account was removed
                await self._pause(db, campaign, due[index:], exc.detail)
                break
            except UnprocessableError as exc:
                if exc.code == "voice_not_configured":
                    # The agent or account cannot call at all: stop instead of
                    # burning through every contact.
                    await self._pause(db, campaign, due[index:], exc.detail)
                    break
                log.info("campaign_contact_failed", contact_id=str(contact.id), code=exc.code)
                await self._fail_contact(db, contact, exc.detail)
            except AppError as exc:  # provider rejected the call; recorded on it
                log.info("campaign_call_failed", contact_id=str(contact.id), code=exc.code)
        return placed

    async def _fail_contact(self, db: AsyncSession, contact: CampaignContact, error: str) -> None:
        if contact.status == "calling":  # not settled through a call record
            contact.status = "failed"
            contact.last_outcome = CallStatus.FAILED.value
            contact.last_error = error[:500]
            await db.commit()

    async def _pause(
        self, db: AsyncSession, campaign: Campaign, contacts: list[CampaignContact], error: str
    ) -> None:
        for contact in contacts:
            if contact.status == "calling":
                contact.status = "pending"
                contact.attempts = max(0, contact.attempts - 1)
        campaign.status = "paused"
        campaign.last_error = error[:500]
        await emit(
            db,
            campaign.workspace_id,
            "campaign.paused",
            {"campaign_id": str(campaign.id), "name": campaign.name, "reason": campaign.last_error},
        )
        await db.commit()
        log.warning("campaign_paused", campaign_id=str(campaign.id), reason=error)

    async def _maybe_complete(self, db: AsyncSession, campaign: Campaign) -> None:
        open_contacts = await db.scalar(
            select(func.count())
            .select_from(CampaignContact)
            .where(
                CampaignContact.campaign_id == campaign.id,
                CampaignContact.status.in_(["pending", "calling"]),
            )
        )
        if not open_contacts:
            campaign.status = "completed"
            await emit(
                db,
                campaign.workspace_id,
                "campaign.completed",
                {"campaign_id": str(campaign.id), "name": campaign.name},
            )
            await db.commit()
            log.info("campaign_completed", campaign_id=str(campaign.id))
