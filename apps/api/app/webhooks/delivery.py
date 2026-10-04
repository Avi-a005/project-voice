"""Delivers queued webhook events.

The worker runs in every API process. It claims due deliveries with
FOR UPDATE SKIP LOCKED (so processes never send the same delivery at once),
posts them through the egress-checked, DNS-pinned HTTP client, and retries
failures with growing delays. A claimed delivery is leased for two minutes: if
the process dies mid-send, another process picks it up after the lease.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
from opentelemetry.instrumentation.utils import suppress_instrumentation
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.crypto import Keyring, SealedSecret
from app.core.egress import EgressPolicy
from app.core.logging import get_logger
from app.core.pinned import EgressBlockedError, PinnedTransport
from app.mail import Mailer, MailError, templates
from app.models import Role, User, WebhookDelivery, WebhookEndpoint, Workspace, WorkspaceMember
from app.services import audit
from app.services.audit import Actor
from app.webhooks.events import set_wake_event
from app.webhooks.signing import signature

log = get_logger(__name__)

# Delay before attempt n+1 (after n failures): about a day in total.
RETRY_DELAYS = (10, 60, 300, 1800, 7200, 21600, 43200)
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1
LEASE = timedelta(minutes=2)
TIMEOUT = httpx.Timeout(connect=5.0, read=10.0, write=10.0, pool=5.0)
BATCH = 20
POLL_SECONDS = 2.0
USER_AGENT = "project-voice-webhooks/1.0"
# Never turn an endpoint off over a handful of failures, however old the first one is.
MIN_FAILURES_BEFORE_DISABLE = 10


def secret_aad(endpoint: WebhookEndpoint) -> bytes:
    return ("pv:webhook-secret:" + str(endpoint.workspace_id) + ":" + str(endpoint.id)).encode()


def seal_secret(keyring: Keyring, endpoint: WebhookEndpoint, secret: str) -> None:
    sealed = keyring.seal(secret.encode(), secret_aad(endpoint))
    endpoint.key_id = sealed.key_id
    endpoint.wrapped_key = sealed.wrapped_key
    endpoint.ciphertext = sealed.ciphertext
    endpoint.secret_hint = secret[-4:]


def open_secret(keyring: Keyring, endpoint: WebhookEndpoint) -> str:
    sealed = SealedSecret(endpoint.key_id, endpoint.wrapped_key, endpoint.ciphertext)
    return keyring.open(sealed, secret_aad(endpoint)).decode()


@dataclass(frozen=True, slots=True)
class Outcome:
    ok: bool
    status: int | None
    ms: int
    error: str | None


@dataclass
class WebhookServices:
    sessionmaker: async_sessionmaker[AsyncSession]
    keyring: Keyring
    client: httpx.AsyncClient
    # Turn an endpoint off when every attempt has failed for this long (None = never).
    auto_disable_after: timedelta | None = None
    mailer: Mailer | None = None
    base_url: str = ""

    @classmethod
    def create(
        cls,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        keyring: Keyring,
        inner: httpx.AsyncBaseTransport | None = None,
        mailer: Mailer | None = None,
    ) -> WebhookServices:
        policy = EgressPolicy(
            allow_private=settings.allow_private_webhook_urls,
            private_setting="WEBHOOK_ALLOW_PRIVATE_NETWORKS",
        )
        client = httpx.AsyncClient(
            transport=PinnedTransport(policy, inner),
            follow_redirects=False,
            timeout=TIMEOUT,
            headers={"user-agent": USER_AGENT},
        )
        days = settings.webhook_auto_disable_days
        return cls(
            sessionmaker,
            keyring,
            client,
            auto_disable_after=timedelta(days=days) if days else None,
            mailer=mailer,
            base_url=settings.base_url,
        )

    async def aclose(self) -> None:
        await self.client.aclose()

    async def send(self, endpoint: WebhookEndpoint, delivery: WebhookDelivery) -> Outcome:
        body = json.dumps(delivery.payload, separators=(",", ":"), default=str).encode()
        timestamp = int(time.time())
        secret = open_secret(self.keyring, endpoint)
        headers = {
            "content-type": "application/json",
            "pv-webhook-id": str(delivery.event_id),
            "pv-webhook-timestamp": str(timestamp),
            "pv-webhook-signature": signature(secret, str(delivery.event_id), timestamp, body),
            "pv-webhook-event": delivery.event_type,
            "pv-webhook-attempt": str(delivery.attempts + 1),
        }
        started = time.perf_counter()
        try:
            response = await self.client.post(endpoint.url, content=body, headers=headers)
        except EgressBlockedError as exc:
            return Outcome(False, None, _ms(started), "Blocked: " + str(exc))
        except httpx.TimeoutException:
            return Outcome(False, None, _ms(started), "Timed out after 10 seconds")
        except httpx.HTTPError as exc:
            return Outcome(
                False, None, _ms(started), "Could not connect (" + type(exc).__name__ + ")"
            )
        ms = _ms(started)
        if response.is_success:
            return Outcome(True, response.status_code, ms, None)
        if response.is_redirect:
            return Outcome(False, response.status_code, ms, "Redirects are not followed")
        return Outcome(False, response.status_code, ms, "HTTP " + str(response.status_code))


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


class WebhookWorker:
    def __init__(self, services: WebhookServices) -> None:
        self.services = services
        self._wake = asyncio.Event()

    async def run_forever(self) -> None:
        set_wake_event(self._wake)
        try:
            while True:
                try:
                    with suppress_instrumentation():  # polling would flood traces
                        busy = await self.process_batch()
                except Exception:
                    log.exception("webhook_worker_error")
                    busy = 0
                if not busy:
                    self._wake.clear()
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._wake.wait(), POLL_SECONDS)
        finally:
            set_wake_event(None)

    async def drain(self) -> int:
        """Sends everything due now (used by tests and the test-event endpoint)."""
        total = 0
        while sent := await self.process_batch():
            total += sent
        return total

    async def process_batch(self) -> int:
        now = datetime.now(UTC)
        async with self.services.sessionmaker() as db:
            rows = list(
                await db.scalars(
                    select(WebhookDelivery)
                    .where(
                        or_(
                            WebhookDelivery.status == "pending",
                            WebhookDelivery.status == "delivering",  # expired lease
                        ),
                        WebhookDelivery.next_attempt_at <= now,
                    )
                    .order_by(WebhookDelivery.next_attempt_at)
                    .limit(BATCH)
                    .with_for_update(skip_locked=True)
                )
            )
            for delivery in rows:
                delivery.status = "delivering"
                delivery.next_attempt_at = now + LEASE
            await db.commit()
        if rows:
            await asyncio.gather(*(self._deliver(d.id) for d in rows))
        return len(rows)

    async def _deliver(self, delivery_id: uuid.UUID) -> None:
        async with self.services.sessionmaker() as db:
            delivery = await db.get(WebhookDelivery, delivery_id)
            if delivery is None:
                return
            endpoint = await db.get(WebhookEndpoint, delivery.endpoint_id)
            if endpoint is None or not endpoint.enabled:
                delivery.status = "failed"
                delivery.error = "The endpoint was disabled"
                await db.commit()
                return
            try:
                outcome = await self.services.send(endpoint, delivery)
            except Exception as exc:  # e.g. the secret cannot be decrypted
                log.exception("webhook_send_failed", delivery_id=str(delivery.id))
                outcome = Outcome(False, None, 0, "Internal error (" + type(exc).__name__ + ")")
            now = datetime.now(UTC)
            delivery.attempts += 1
            delivery.response_status = outcome.status
            delivery.response_ms = outcome.ms
            delivery.error = outcome.error
            disabled = False
            if outcome.ok:
                delivery.status = "succeeded"
                delivery.delivered_at = now
                endpoint.last_success_at = now
                endpoint.failures_in_a_row = 0
                endpoint.failing_since = None
            else:
                endpoint.last_failure_at = now
                endpoint.failures_in_a_row += 1
                endpoint.failing_since = endpoint.failing_since or now
                disabled = self._maybe_disable(db, endpoint, now)
                if delivery.attempts >= MAX_ATTEMPTS:
                    delivery.status = "failed"
                else:
                    delivery.status = "pending"
                    delivery.next_attempt_at = now + timedelta(
                        seconds=RETRY_DELAYS[delivery.attempts - 1]
                    )
            await db.commit()
            if disabled:
                await self._notify_disabled(db, endpoint)
            log.info(
                "webhook_delivered" if outcome.ok else "webhook_failed",
                delivery_id=str(delivery.id),
                event_type=delivery.event_type,
                status=outcome.status,
                attempt=delivery.attempts,
                ms=outcome.ms,
            )

    def _maybe_disable(self, db: AsyncSession, endpoint: WebhookEndpoint, now: datetime) -> bool:
        """Turns the endpoint off after `auto_disable_after` of nothing but failures."""
        limit = self.services.auto_disable_after
        if (
            limit is None
            or endpoint.failing_since is None
            or endpoint.failures_in_a_row < MIN_FAILURES_BEFORE_DISABLE
            or now - endpoint.failing_since < limit
        ):
            return False
        days = limit.days or 1
        endpoint.enabled = False
        endpoint.disabled_reason = (
            f"Turned off automatically: every delivery failed for {days} day(s) "
            f"({endpoint.failures_in_a_row} attempts in a row)."
        )
        audit.record(
            db,
            Actor("system", None),
            "webhook.auto_disabled",
            workspace_id=endpoint.workspace_id,
            target_type="webhook",
            target_id=endpoint.id,
            details={"url": endpoint.url, "failures_in_a_row": endpoint.failures_in_a_row},
        )
        log.warning("webhook_auto_disabled", endpoint_id=str(endpoint.id))
        return True

    async def _notify_disabled(self, db: AsyncSession, endpoint: WebhookEndpoint) -> None:
        mailer = self.services.mailer
        if mailer is None:
            return
        workspace = await db.get(Workspace, endpoint.workspace_id)
        if workspace is None:
            return
        for email in await admin_emails(db, endpoint.workspace_id):
            with contextlib.suppress(MailError):
                await mailer.send(
                    templates.webhook_disabled(
                        email,
                        workspace.name,
                        endpoint.url,
                        endpoint.disabled_reason or "",
                        self.services.base_url + "/settings/webhooks",
                    )
                )


async def admin_emails(db: AsyncSession, workspace_id: uuid.UUID) -> list[str]:
    """Emails of the workspace's owners and admins (for operational notices)."""
    rows = await db.scalars(
        select(User.email)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.role.in_([Role.OWNER, Role.ADMIN]),
            User.is_active.is_(True),
        )
        .order_by(User.email)
    )
    return list(rows)
