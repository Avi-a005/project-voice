"""Re-encrypts every stored secret with the active encryption key.

After adding a new key in front of ENCRYPTION_KEYS ("k2:NEW,k1:OLD"), run:

    python -m app.rotate_keys            # re-encrypt
    python -m app.rotate_keys --check    # only count what still uses older keys

Then remove the old key from ENCRYPTION_KEYS. Covers provider credentials,
tool secrets, webhook signing secrets and two-factor (TOTP) secrets. Rows are
processed in batches; the command can be stopped and run again safely.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.crypto import CryptoError, Keyring, SealedSecret
from app.db.session import create_engine, create_sessionmaker
from app.models import ProviderCredential, Tool, User, WebhookEndpoint
from app.services.credentials import CredentialService
from app.tools.runtime import _aad as tool_aad
from app.webhooks.delivery import secret_aad

BATCH = 200


@dataclass(frozen=True, slots=True)
class SealedColumns:
    label: str
    model: Any
    aad: Callable[[Any], bytes]
    key_id: str = "key_id"
    wrapped: str = "wrapped_key"
    ciphertext: str = "ciphertext"


TARGETS = (
    SealedColumns("provider credentials", ProviderCredential, CredentialService._aad),
    SealedColumns("tool secrets", Tool, tool_aad),
    SealedColumns("webhook signing secrets", WebhookEndpoint, secret_aad),
    SealedColumns(
        "two-factor secrets",
        User,
        lambda user: b"totp:" + user.id.bytes,
        "totp_key_id",
        "totp_wrapped_key",
        "totp_ciphertext",
    ),
)


@dataclass(slots=True)
class Report:
    label: str
    outdated: int = 0
    rotated: int = 0
    failed: int = 0


async def rotate(
    sessionmaker: async_sessionmaker[AsyncSession],
    keyring: Keyring,
    target: SealedColumns,
    *,
    check_only: bool,
) -> Report:
    report = Report(target.label)
    key_column = getattr(target.model, target.key_id)
    seen_failed: set[Any] = set()
    while True:
        async with sessionmaker() as db:
            query = (
                select(target.model)
                .where(key_column.is_not(None), key_column != keyring.active_key_id)
                .order_by(target.model.id)
                .limit(BATCH)
            )
            if seen_failed:
                query = query.where(target.model.id.not_in(seen_failed))
            if not check_only:
                query = query.with_for_update(skip_locked=True)
            rows = list(await db.scalars(query))
            if not rows:
                return report
            report.outdated += len(rows)
            if check_only:
                seen_failed.update(row.id for row in rows)
                continue
            for row in rows:
                sealed = SealedSecret(
                    getattr(row, target.key_id),
                    getattr(row, target.wrapped),
                    getattr(row, target.ciphertext),
                )
                try:
                    plain = keyring.open(sealed, target.aad(row))
                except CryptoError:
                    report.failed += 1
                    seen_failed.add(row.id)
                    continue
                fresh = keyring.seal(plain, target.aad(row))
                setattr(row, target.key_id, fresh.key_id)
                setattr(row, target.wrapped, fresh.wrapped_key)
                setattr(row, target.ciphertext, fresh.ciphertext)
                report.rotated += 1
            await db.commit()


async def run(settings: Settings, *, check_only: bool) -> list[Report]:
    keyring = settings.build_keyring()
    engine = create_engine(settings.database_url)
    try:
        sessionmaker = create_sessionmaker(engine)
        return [
            await rotate(sessionmaker, keyring, target, check_only=check_only) for target in TARGETS
        ]
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--check", action="store_true", help="only count secrets that use older keys"
    )
    args = parser.parse_args()
    settings = Settings()
    reports = asyncio.run(run(settings, check_only=args.check))
    active = settings.build_keyring().active_key_id
    print(f"Active key: {active}")
    failed = 0
    for r in reports:
        if args.check:
            print(f"  {r.label}: {r.outdated} still use an older key")
        else:
            print(f"  {r.label}: {r.rotated} re-encrypted, {r.failed} could not be decrypted")
        failed += r.failed
    if failed:
        print("Some secrets could not be decrypted with the configured keys; they were left as-is.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
