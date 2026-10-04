"""Phone numbers, calls and campaigns (the authenticated management API)."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.models import (
    Agent,
    Campaign,
    CampaignContact,
    PhoneCall,
    PhoneNumber,
    Workspace,
)
from app.providers.errors import ProviderError
from app.schemas.telephony import (
    CallCreate,
    CampaignCreate,
    CampaignUpdate,
    ContactCounts,
    ContactsAdd,
    PhoneNumberCreate,
    PhoneNumberUpdate,
)
from app.services import audit
from app.services.agents import AgentService
from app.services.audit import Actor
from app.services.credentials import to_app_error
from app.telephony.base import OwnedNumber
from app.telephony.service import TelephonyService, valid_number

EDITABLE_CAMPAIGN = ("draft", "paused")
MAX_CONTACTS_PER_CAMPAIGN = 50_000


class PhoneService:
    def __init__(self, db: AsyncSession, state: Any) -> None:
        self.db = db
        self.telephony = TelephonyService(db, state)

    # --- Numbers -------------------------------------------------------------

    async def list_numbers(self, workspace: Workspace) -> list[PhoneNumber]:
        rows = await self.db.scalars(
            select(PhoneNumber)
            .where(PhoneNumber.workspace_id == workspace.id)
            .order_by(PhoneNumber.created_at)
        )
        return list(rows)

    async def get_number(self, workspace: Workspace, number_id: uuid.UUID) -> PhoneNumber:
        number = await self.db.get(PhoneNumber, number_id)
        if number is None or number.workspace_id != workspace.id:
            raise NotFoundError("Phone number not found")
        return number

    async def _agent(self, workspace: Workspace, agent_id: uuid.UUID | None) -> Agent | None:
        if agent_id is None:
            return None
        return await AgentService(self.db).get(workspace, agent_id)

    async def create_number(
        self, workspace: Workspace, body: PhoneNumberCreate, actor: Actor
    ) -> PhoneNumber:
        await self.telephony.phone_credential(workspace.id, body.credential_id)
        await self._agent(workspace, body.inbound_agent_id)
        number = PhoneNumber(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            credential_id=body.credential_id,
            number=valid_number(body.number),
            label=body.label,
            provider_ref=body.provider_ref,
            inbound_agent_id=body.inbound_agent_id,
            inbound_enabled=body.inbound_enabled,
        )
        self.db.add(number)
        audit.record(
            self.db,
            actor,
            "phone_number.created",
            workspace_id=workspace.id,
            target_type="phone_number",
            target_id=number.id,
            details={"number": number.number},
        )
        try:
            await self.db.commit()
        except IntegrityError as exc:
            await self.db.rollback()
            raise ConflictError(
                "This number is already in the workspace", code="number_taken"
            ) from exc
        await self.db.refresh(number)
        return number

    async def update_number(
        self, workspace: Workspace, number_id: uuid.UUID, body: PhoneNumberUpdate, actor: Actor
    ) -> PhoneNumber:
        number = await self.get_number(workspace, number_id)
        changes = body.model_dump(exclude_unset=True)
        if "inbound_agent_id" in changes:
            await self._agent(workspace, body.inbound_agent_id)
            number.inbound_agent_id = body.inbound_agent_id
        if body.label is not None:
            number.label = body.label
        if body.inbound_enabled is not None:
            number.inbound_enabled = body.inbound_enabled
        audit.record(
            self.db,
            actor,
            "phone_number.updated",
            workspace_id=workspace.id,
            target_type="phone_number",
            target_id=number.id,
            details={"changes": sorted(changes)},
        )
        await self.db.commit()
        await self.db.refresh(number)
        return number

    async def delete_number(self, workspace: Workspace, number_id: uuid.UUID, actor: Actor) -> None:
        number = await self.get_number(workspace, number_id)
        audit.record(
            self.db,
            actor,
            "phone_number.deleted",
            workspace_id=workspace.id,
            target_type="phone_number",
            target_id=number.id,
            details={"number": number.number},
        )
        await self.db.delete(number)
        await self.db.commit()

    async def owned_numbers(
        self, workspace: Workspace, credential_id: uuid.UUID
    ) -> list[tuple[OwnedNumber, bool]]:
        credential = await self.telephony.phone_credential(workspace.id, credential_id)
        try:
            owned = await self.telephony.provider_for(credential).list_numbers()
        except ProviderError as exc:
            raise to_app_error(exc) from exc
        added = {n.number for n in await self.list_numbers(workspace)}
        return [(n, n.number in added) for n in owned]

    async def connect_number(
        self, workspace: Workspace, number_id: uuid.UUID, actor: Actor
    ) -> tuple[bool, str, str]:
        """Points the provider's incoming-call webhook for the number at us."""
        number = await self.get_number(workspace, number_id)
        credential = await self.telephony.phone_credential(workspace.id, number.credential_id)
        inbound, events = self.telephony.account_urls(credential.id)
        try:
            configured = await self.telephony.provider_for(credential).configure_number(
                OwnedNumber(number.number, number.provider_ref), inbound, events
            )
        except ProviderError as exc:
            raise to_app_error(exc) from exc
        if configured:
            audit.record(
                self.db,
                actor,
                "phone_number.connected",
                workspace_id=workspace.id,
                target_type="phone_number",
                target_id=number.id,
            )
            await self.db.commit()
        return configured, inbound, events

    def urls_for(self, number: PhoneNumber) -> tuple[str, str]:
        return self.telephony.account_urls(number.credential_id)

    async def provider_of(self, number: PhoneNumber) -> str:
        credential = await self.telephony.phone_credential(
            number.workspace_id, number.credential_id
        )
        return credential.provider

    # --- Calls ---------------------------------------------------------------

    async def list_calls(
        self,
        workspace: Workspace,
        *,
        agent_id: uuid.UUID | None,
        campaign_id: uuid.UUID | None,
        before: datetime | None,
        limit: int,
    ) -> list[PhoneCall]:
        query = select(PhoneCall).where(PhoneCall.workspace_id == workspace.id)
        if agent_id is not None:
            query = query.where(PhoneCall.agent_id == agent_id)
        if campaign_id is not None:
            query = query.where(PhoneCall.campaign_id == campaign_id)
        if before is not None:
            query = query.where(PhoneCall.created_at < before)
        rows = await self.db.scalars(query.order_by(PhoneCall.created_at.desc()).limit(limit))
        return list(rows)

    async def get_call(self, workspace: Workspace, call_id: uuid.UUID) -> PhoneCall:
        call = await self.db.get(PhoneCall, call_id)
        if call is None or call.workspace_id != workspace.id:
            raise NotFoundError("Call not found")
        return call

    async def place_call(self, workspace: Workspace, body: CallCreate, actor: Actor) -> PhoneCall:
        agent = await AgentService(self.db).get(workspace, body.agent_id)
        number = await self.get_number(workspace, body.phone_number_id)
        version = body.version or agent.latest_version
        call = await self.telephony.dial(
            workspace,
            agent=agent,
            number=number,
            to=body.to,
            variables=body.variables,
            version=version,
        )
        audit.record(
            self.db,
            actor,
            "phone_call.placed",
            workspace_id=workspace.id,
            target_type="phone_call",
            target_id=call.id,
            details={"to": call.to_number, "agent_id": str(agent.id)},
        )
        await self.db.commit()
        return call

    async def hang_up(self, workspace: Workspace, call_id: uuid.UUID) -> PhoneCall:
        return await self.telephony.hang_up(await self.get_call(workspace, call_id))

    # --- Campaigns -----------------------------------------------------------

    async def list_campaigns(self, workspace: Workspace) -> list[Campaign]:
        rows = await self.db.scalars(
            select(Campaign)
            .where(Campaign.workspace_id == workspace.id)
            .order_by(Campaign.created_at.desc())
        )
        return list(rows)

    async def get_campaign(self, workspace: Workspace, campaign_id: uuid.UUID) -> Campaign:
        campaign = await self.db.get(Campaign, campaign_id)
        if campaign is None or campaign.workspace_id != workspace.id:
            raise NotFoundError("Campaign not found")
        return campaign

    async def counts(self, campaign_ids: list[uuid.UUID]) -> dict[uuid.UUID, ContactCounts]:
        result: dict[uuid.UUID, ContactCounts] = {cid: ContactCounts() for cid in campaign_ids}
        if not campaign_ids:
            return result
        rows = await self.db.execute(
            select(CampaignContact.campaign_id, CampaignContact.status, func.count())
            .where(CampaignContact.campaign_id.in_(campaign_ids))
            .group_by(CampaignContact.campaign_id, CampaignContact.status)
        )
        for campaign_id, status, count in rows:
            setattr(result[campaign_id], status, int(count))
        return result

    async def create_campaign(
        self, workspace: Workspace, body: CampaignCreate, user_id: uuid.UUID | None, actor: Actor
    ) -> Campaign:
        agent = await AgentService(self.db).get(workspace, body.agent_id)
        if body.agent_version is not None:
            await AgentService(self.db).get_version(agent, body.agent_version)
        await self.get_number(workspace, body.phone_number_id)
        campaign = Campaign(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            created_by_user_id=user_id,
            status="draft",
            **body.model_dump(),
        )
        self.db.add(campaign)
        audit.record(
            self.db,
            actor,
            "campaign.created",
            workspace_id=workspace.id,
            target_type="campaign",
            target_id=campaign.id,
            details={"name": campaign.name},
        )
        await self.db.commit()
        await self.db.refresh(campaign)
        return campaign

    async def update_campaign(
        self, workspace: Workspace, campaign_id: uuid.UUID, body: CampaignUpdate, actor: Actor
    ) -> Campaign:
        campaign = await self.get_campaign(workspace, campaign_id)
        if campaign.status not in EDITABLE_CAMPAIGN:
            raise ConflictError("Pause the campaign to change it", code="campaign_running")
        changes = body.model_dump(exclude_unset=True)
        if changes.get("phone_number_id"):
            await self.get_number(workspace, body.phone_number_id)  # type: ignore[arg-type]
        if changes.get("agent_version"):
            agent = await AgentService(self.db).get(workspace, campaign.agent_id)
            await AgentService(self.db).get_version(agent, int(changes["agent_version"]))
        for name, value in changes.items():
            if value is not None or name == "agent_version":
                setattr(campaign, name, value)
        if campaign.voicemail_action == "leave_message" and not campaign.voicemail_message.strip():
            raise UnprocessableError(
                "Write the voicemail message to leave", code="voicemail_message_required"
            )
        audit.record(
            self.db,
            actor,
            "campaign.updated",
            workspace_id=workspace.id,
            target_type="campaign",
            target_id=campaign.id,
            details={"changes": sorted(changes)},
        )
        await self.db.commit()
        await self.db.refresh(campaign)
        return campaign

    async def delete_campaign(
        self, workspace: Workspace, campaign_id: uuid.UUID, actor: Actor
    ) -> None:
        campaign = await self.get_campaign(workspace, campaign_id)
        if campaign.status == "running":
            raise ConflictError("Pause or cancel the campaign first", code="campaign_running")
        audit.record(
            self.db,
            actor,
            "campaign.deleted",
            workspace_id=workspace.id,
            target_type="campaign",
            target_id=campaign.id,
            details={"name": campaign.name},
        )
        await self.db.delete(campaign)
        await self.db.commit()

    async def act(
        self, workspace: Workspace, campaign_id: uuid.UUID, action: str, actor: Actor
    ) -> Campaign:
        campaign = await self.get_campaign(workspace, campaign_id)
        if action == "start":
            if campaign.status not in EDITABLE_CAMPAIGN:
                raise ConflictError(
                    "Only draft or paused campaigns can start", code="campaign_state"
                )
            counts = (await self.counts([campaign.id]))[campaign.id]
            if counts.pending == 0:
                raise UnprocessableError("Add contacts to call first", code="no_contacts")
            agent = await AgentService(self.db).get(workspace, campaign.agent_id)
            await self.telephony.check_agent(workspace, agent, campaign.agent_version)
            number = await self.get_number(workspace, campaign.phone_number_id)
            await self.telephony.phone_credential(workspace.id, number.credential_id)
            campaign.status = "running"
            campaign.last_error = None
        elif action == "pause":
            if campaign.status != "running":
                raise ConflictError("The campaign is not running", code="campaign_state")
            campaign.status = "paused"
        else:
            if campaign.status in ("completed", "canceled"):
                raise ConflictError("The campaign has already finished", code="campaign_state")
            campaign.status = "canceled"
            pending = await self.db.scalars(
                select(CampaignContact).where(
                    CampaignContact.campaign_id == campaign.id,
                    CampaignContact.status == "pending",
                )
            )
            for contact in pending:
                contact.status = "canceled"
        audit.record(
            self.db,
            actor,
            "campaign." + {"start": "started", "pause": "paused"}.get(action, "canceled"),
            workspace_id=workspace.id,
            target_type="campaign",
            target_id=campaign.id,
        )
        await self.db.commit()
        await self.db.refresh(campaign)
        return campaign

    async def add_contacts(
        self, workspace: Workspace, campaign_id: uuid.UUID, body: ContactsAdd
    ) -> tuple[int, int, list[str]]:
        campaign = await self.get_campaign(workspace, campaign_id)
        if campaign.status in ("completed", "canceled"):
            raise ConflictError("The campaign has finished", code="campaign_state")
        rows: list[tuple[str, str, dict[str, str]]] = [
            (c.phone, c.name, dict(c.variables)) for c in body.contacts
        ]
        errors: list[str] = []
        if body.csv:
            rows.extend(parse_contacts_csv(body.csv, errors))
        existing = set(
            await self.db.scalars(
                select(CampaignContact.phone).where(CampaignContact.campaign_id == campaign.id)
            )
        )
        if len(existing) + len(rows) > MAX_CONTACTS_PER_CAMPAIGN:
            raise UnprocessableError(
                f"A campaign can have at most {MAX_CONTACTS_PER_CAMPAIGN} contacts",
                code="too_many_contacts",
            )
        added = skipped = 0
        for index, (phone, name, variables) in enumerate(rows, start=1):
            try:
                number = valid_number(phone)
            except UnprocessableError:
                errors.append(f"Row {index}: '{phone[:24]}' is not an international number")
                continue
            if number in existing:
                skipped += 1
                continue
            existing.add(number)
            self.db.add(
                CampaignContact(
                    id=uuid.uuid4(),
                    campaign_id=campaign.id,
                    phone=number,
                    name=name[:120],
                    variables={k[:40]: v[:500] for k, v in variables.items()},
                )
            )
            added += 1
        await self.db.commit()
        return added, skipped, errors[:20]

    async def list_contacts(
        self,
        workspace: Workspace,
        campaign_id: uuid.UUID,
        *,
        status: str | None,
        limit: int,
        offset: int,
    ) -> list[CampaignContact]:
        campaign = await self.get_campaign(workspace, campaign_id)
        query = select(CampaignContact).where(CampaignContact.campaign_id == campaign.id)
        if status:
            query = query.where(CampaignContact.status == status)
        rows = await self.db.scalars(
            query.order_by(CampaignContact.created_at, CampaignContact.phone)
            .limit(limit)
            .offset(offset)
        )
        return list(rows)


def parse_contacts_csv(text: str, errors: list[str]) -> list[tuple[str, str, dict[str, str]]]:
    """CSV with a header row: `phone` (required), `name`, and agent variables."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    fields = [(f or "").strip() for f in reader.fieldnames or []]
    if "phone" not in [f.lower() for f in fields]:
        errors.append("The CSV needs a header row with a 'phone' column")
        return []
    rows: list[tuple[str, str, dict[str, str]]] = []
    for record in reader:
        clean = {(k or "").strip(): v.strip() for k, v in record.items() if isinstance(v, str)}
        phone = next((clean.pop(k) for k in list(clean) if k.lower() == "phone"), "")
        name = next((clean.pop(k) for k in list(clean) if k.lower() == "name"), "")
        rows.append((phone, name, {k: v for k, v in clean.items() if k and v}))
    return rows
