"""Two-factor sign-in with an authenticator app (TOTP) and recovery codes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import totp
from app.core.brand import PRODUCT_NAME
from app.core.config import Settings
from app.core.crypto import CryptoError, SealedSecret
from app.core.errors import BadRequestError, ConflictError
from app.core.security import constant_time_equals, digest_secret, verify_password
from app.models import AuthSession, User
from app.services import audit
from app.services.audit import Actor

RECOVERY_PURPOSE = "mfa-recovery-code"


@dataclass(frozen=True, slots=True)
class MfaSetup:
    secret: str
    otpauth_uri: str


class MfaService:
    def __init__(self, db: AsyncSession, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.keyring = settings.build_keyring()

    # --- Secret storage ----------------------------------------------------

    @staticmethod
    def _aad(user: User) -> bytes:
        return b"totp:" + user.id.bytes

    def _store_secret(self, user: User, secret: str) -> None:
        sealed = self.keyring.seal(secret.encode(), self._aad(user))
        user.totp_key_id = sealed.key_id
        user.totp_wrapped_key = sealed.wrapped_key
        user.totp_ciphertext = sealed.ciphertext

    def _secret(self, user: User) -> str | None:
        if not (user.totp_key_id and user.totp_wrapped_key and user.totp_ciphertext):
            return None
        sealed = SealedSecret(user.totp_key_id, user.totp_wrapped_key, user.totp_ciphertext)
        try:
            return self.keyring.open(sealed, self._aad(user)).decode()
        except CryptoError:
            return None

    def _recovery_digest(self, code: str) -> str:
        return digest_secret(
            self.settings.secret_key.get_secret_value(),
            RECOVERY_PURPOSE,
            totp.normalize_recovery_code(code),
        )

    # --- Checks (used at sign-in and before sensitive changes) --------------

    def check_code(self, user: User, code: str | None) -> bool:
        secret = self._secret(user)
        if secret is None or not code:
            return False
        step = totp.verify(secret, code, last_step=user.totp_last_step)
        if step is None:
            return False
        user.totp_last_step = step  # a code works once
        return True

    def use_recovery_code(self, user: User, code: str | None) -> bool:
        if not code:
            return False
        digest = self._recovery_digest(code)
        remaining = [c for c in user.recovery_codes if not constant_time_equals(c, digest)]
        if len(remaining) == len(user.recovery_codes):
            return False
        user.recovery_codes = remaining
        return True

    def _require_second_factor(self, user: User, code: str | None, recovery: str | None) -> None:
        if not (self.check_code(user, code) or self.use_recovery_code(user, recovery)):
            raise BadRequestError("That code is not valid", code="invalid_mfa_code")

    # --- Enrolment ---------------------------------------------------------

    async def begin_setup(self, user: User, ip: str | None) -> MfaSetup:
        if user.mfa_enabled:
            raise ConflictError("Two-factor sign-in is already on", code="mfa_already_enabled")
        secret = totp.generate_secret()
        self._store_secret(user, secret)
        user.totp_last_step = None
        await self.db.commit()
        return MfaSetup(secret, totp.provisioning_uri(secret, user.email, PRODUCT_NAME))

    async def enable(
        self, user: User, code: str, session: AuthSession | None, ip: str | None
    ) -> list[str]:
        if user.mfa_enabled:
            raise ConflictError("Two-factor sign-in is already on", code="mfa_already_enabled")
        if self._secret(user) is None:
            raise BadRequestError("Start the setup first", code="mfa_setup_required")
        if not self.check_code(user, code):
            raise BadRequestError(
                "That code is not valid. Check the time on your phone and try the next code.",
                code="invalid_mfa_code",
            )
        user.totp_enabled_at = datetime.now(UTC)
        codes = totp.generate_recovery_codes()
        user.recovery_codes = [self._recovery_digest(c) for c in codes]
        if session is not None:
            session.auth_method = "mfa"  # this session has just proven the second factor
        audit.record(self.db, Actor("user", user.id, ip), "auth.mfa_enabled")
        await self.db.commit()
        return codes

    async def disable(
        self,
        user: User,
        password: str | None,
        code: str | None,
        recovery_code: str | None,
        ip: str | None,
    ) -> None:
        if not user.mfa_enabled:
            raise ConflictError("Two-factor sign-in is off", code="mfa_not_enabled")
        if user.has_password and not verify_password(password or "", user.password_hash):
            raise BadRequestError("The password is not correct", code="invalid_password")
        self._require_second_factor(user, code, recovery_code)
        user.totp_enabled_at = None
        user.totp_key_id = user.totp_wrapped_key = user.totp_ciphertext = None
        user.totp_last_step = None
        user.recovery_codes = []
        audit.record(self.db, Actor("user", user.id, ip), "auth.mfa_disabled")
        await self.db.commit()

    async def regenerate_recovery_codes(self, user: User, code: str, ip: str | None) -> list[str]:
        if not user.mfa_enabled:
            raise ConflictError("Two-factor sign-in is off", code="mfa_not_enabled")
        self._require_second_factor(user, code, None)
        codes = totp.generate_recovery_codes()
        user.recovery_codes = [self._recovery_digest(c) for c in codes]
        audit.record(self.db, Actor("user", user.id, ip), "auth.recovery_codes_regenerated")
        await self.db.commit()
        return codes
