from __future__ import annotations

import contextlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
)
from app.core.security import (
    constant_time_equals,
    digest_secret,
    generate_session_token,
    hash_password,
    parse_api_key,
    password_needs_rehash,
    verify_password,
)
from app.mail import Mailer, MailError, templates
from app.models import ApiKey, AuthSession, User
from app.repositories.api_keys import ApiKeyRepository
from app.repositories.sessions import SessionRepository
from app.repositories.users import UserRepository
from app.schemas.auth import LoginRequest, RegisterRequest
from app.services import audit
from app.services.audit import Actor
from app.services.workspaces import WorkspaceService

SESSION_PURPOSE = "session-token"
API_KEY_PURPOSE = "api-key"
MFA_CHALLENGE_PURPOSE = "mfa-challenge"
PASSWORD_RESET_PURPOSE = "password-reset"  # noqa: S105 (a key-derivation label)
# Avoid a DB write on every request; last_used_at / last_seen_at are advisory.
_LAST_USED_GRANULARITY = timedelta(minutes=1)
MFA_CHALLENGE_SECONDS = 300
MFA_MAX_ATTEMPTS = 5
PASSWORD_RESET_MINUTES = 60


@dataclass(frozen=True, slots=True)
class IssuedSession:
    user: User
    session: AuthSession
    token: str


@dataclass(frozen=True, slots=True)
class MfaChallenge:
    """Password accepted; a one-time code is still needed (token valid for 5 minutes)."""

    token: str


class AuthService:
    def __init__(
        self,
        db: AsyncSession,
        settings: Settings,
        redis: Redis | None = None,
        mailer: Mailer | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.redis = redis
        self.mailer = mailer
        self.users = UserRepository(db)
        self.sessions = SessionRepository(db)
        self.api_keys = ApiKeyRepository(db)

    def _secret(self) -> str:
        return self.settings.secret_key.get_secret_value()

    def _redis(self) -> Redis:
        if self.redis is None:
            raise RuntimeError("AuthService needs Redis for this operation")
        return self.redis

    async def register(
        self,
        req: RegisterRequest,
        ip: str | None,
        user_agent: str | None,
        *,
        invited: bool = False,
    ) -> IssuedSession:
        """Creates an account. With `invited`, the caller has checked an invitation for
        this email, so sign-up is allowed even when closed and no personal workspace is
        created (the invitation adds the first membership)."""
        if not self.settings.password_login:
            raise ForbiddenError(
                "This instance uses single sign-on only", code="password_login_disabled"
            )
        # Bootstrap: the very first account may always be created, so a fresh
        # self-hosted install with ALLOW_SIGNUP=false can still get an owner.
        if not invited and not self.settings.allow_signup and await self.users.count() > 0:
            raise ForbiddenError("Sign-up is disabled on this instance", code="signup_disabled")

        email = req.email.lower()
        if await self.users.get_by_email(email):
            raise ConflictError("An account with this email already exists", code="email_taken")

        user = self.users.add(
            User(
                email=email,
                password_hash=hash_password(req.password),
                display_name=req.display_name,
            )
        )
        try:
            await self.db.flush()
        except IntegrityError as exc:  # concurrent registration with the same email
            await self.db.rollback()
            raise ConflictError(
                "An account with this email already exists", code="email_taken"
            ) from exc

        actor = Actor("user", user.id, ip)
        if not invited:
            await WorkspaceService(self.db).create(
                user, req.workspace_name or f"{req.display_name}'s workspace", actor
            )
        audit.record(self.db, actor, "auth.registered", target_type="user", target_id=user.id)
        issued = self.issue_session(user, ip, user_agent, "password")
        if not invited:
            await self.db.commit()
        return issued

    async def login(
        self, req: LoginRequest, ip: str | None, user_agent: str | None
    ) -> IssuedSession | MfaChallenge:
        if not self.settings.password_login:
            raise ForbiddenError(
                "This instance uses single sign-on only", code="password_login_disabled"
            )
        user = await self.users.get_by_email(req.email)
        valid = verify_password(req.password, user.password_hash if user else None)
        if not user or not valid or not user.is_active:
            audit.record(
                self.db,
                Actor("user", user.id if user else None, ip),
                "auth.login_failed",
                details={"email": req.email.lower()},
            )
            await self.db.commit()
            raise UnauthorizedError("Invalid email or password", code="invalid_credentials")

        if user.password_hash and password_needs_rehash(user.password_hash):
            user.password_hash = hash_password(req.password)
        if user.mfa_enabled:
            await self.db.commit()
            return await self._start_mfa_challenge(user)
        user.last_login_at = datetime.now(UTC)
        audit.record(self.db, Actor("user", user.id, ip), "auth.login")
        issued = self.issue_session(user, ip, user_agent, "password")
        await self.db.commit()
        return issued

    # --- Two-factor challenge ----------------------------------------------

    def _challenge_key(self, token: str) -> str:
        return "mfa-challenge:" + digest_secret(self._secret(), MFA_CHALLENGE_PURPOSE, token)

    async def _start_mfa_challenge(self, user: User) -> MfaChallenge:
        token = generate_session_token()
        await self._redis().set(
            self._challenge_key(token),
            json.dumps({"user_id": str(user.id), "attempts": 0}),
            ex=MFA_CHALLENGE_SECONDS,
        )
        return MfaChallenge(token)

    async def complete_mfa_challenge(
        self,
        token: str,
        code: str | None,
        recovery_code: str | None,
        ip: str | None,
        user_agent: str | None,
    ) -> IssuedSession:
        from app.services.mfa import MfaService  # cycle: MfaService builds on AuthService

        redis = self._redis()
        key = self._challenge_key(token)
        raw = await redis.get(key) if token and len(token) <= 256 else None
        if raw is None:
            raise UnauthorizedError(
                "The sign-in attempt expired. Enter your password again.", code="mfa_expired"
            )
        state = json.loads(raw)
        user = await self.users.get(uuid.UUID(state["user_id"]))
        if user is None or not user.is_active or not user.mfa_enabled:
            await redis.delete(key)
            raise UnauthorizedError("Invalid email or password", code="invalid_credentials")

        mfa = MfaService(self.db, self.settings)
        ok = mfa.check_code(user, code) if code else mfa.use_recovery_code(user, recovery_code)
        if not ok:
            state["attempts"] += 1
            if state["attempts"] >= MFA_MAX_ATTEMPTS:
                await redis.delete(key)
            else:
                await redis.set(key, json.dumps(state), keepttl=True)
            audit.record(self.db, Actor("user", user.id, ip), "auth.mfa_failed")
            await self.db.commit()
            raise UnauthorizedError("That code is not valid", code="invalid_mfa_code")

        await redis.delete(key)
        user.last_login_at = datetime.now(UTC)
        audit.record(
            self.db,
            Actor("user", user.id, ip),
            "auth.login",
            details={"mfa": "recovery_code" if recovery_code and not code else "totp"},
        )
        issued = self.issue_session(user, ip, user_agent, "mfa")
        await self.db.commit()
        return issued

    # --- Sessions ----------------------------------------------------------

    def issue_session(
        self, user: User, ip: str | None, user_agent: str | None, method: str
    ) -> IssuedSession:
        token = generate_session_token()
        now = datetime.now(UTC)
        session = self.sessions.add(
            AuthSession(
                user_id=user.id,
                token_hash=digest_secret(self._secret(), SESSION_PURPOSE, token),
                expires_at=now + timedelta(hours=self.settings.session_ttl_hours),
                ip_address=ip,
                user_agent=(user_agent or "")[:512] or None,
                auth_method=method,
                last_seen_at=now,
            )
        )
        return IssuedSession(user=user, session=session, token=token)

    async def logout(self, session: AuthSession, ip: str | None) -> None:
        session.revoked_at = datetime.now(UTC)
        self.db.add(session)
        audit.record(self.db, Actor("user", session.user_id, ip), "auth.logout")
        await self.db.commit()

    async def list_sessions(self, user_id: uuid.UUID) -> list[AuthSession]:
        result = await self.db.execute(
            select(AuthSession)
            .where(
                AuthSession.user_id == user_id,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > datetime.now(UTC),
            )
            .order_by(AuthSession.created_at.desc())
        )
        return list(result.scalars())

    async def revoke_session(self, user: User, session_id: uuid.UUID, ip: str | None) -> None:
        session = await self.db.get(AuthSession, session_id)
        if session is None or session.user_id != user.id or session.revoked_at is not None:
            raise NotFoundError("Session not found")
        session.revoked_at = datetime.now(UTC)
        audit.record(
            self.db,
            Actor("user", user.id, ip),
            "auth.session_revoked",
            target_type="session",
            target_id=session.id,
        )
        await self.db.commit()

    async def revoke_other_sessions(
        self, user: User, keep: uuid.UUID | None, ip: str | None, *, reason: str
    ) -> int:
        """Revokes every active session of `user` except `keep`. Caller-visible count."""
        conditions = [AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None)]
        if keep is not None:
            conditions.append(AuthSession.id != keep)
        result = await self.db.execute(
            update(AuthSession)
            .where(*conditions)
            .values(revoked_at=datetime.now(UTC))
            .returning(AuthSession.id)
        )
        count = len(result.all())
        audit.record(
            self.db,
            Actor("user", user.id, ip),
            "auth.sessions_revoked",
            details={"count": count, "reason": reason},
        )
        return count

    async def resolve_session(self, token: str) -> tuple[AuthSession, User] | None:
        if not token or len(token) > 256:
            return None
        token_hash = digest_secret(self._secret(), SESSION_PURPOSE, token)
        now = datetime.now(UTC)
        resolved = await self.sessions.get_active_with_user(token_hash, now)
        if resolved is not None:
            session = resolved[0]
            if session.last_seen_at is None or now - session.last_seen_at > _LAST_USED_GRANULARITY:
                await self.db.execute(
                    update(AuthSession).where(AuthSession.id == session.id).values(last_seen_at=now)
                )
                await self.db.commit()
                session.last_seen_at = now
        return resolved

    # --- Passwords ---------------------------------------------------------

    async def change_password(
        self,
        user: User,
        current_password: str | None,
        new_password: str,
        session: AuthSession | None,
        ip: str | None,
    ) -> int:
        if user.has_password and not verify_password(current_password or "", user.password_hash):
            raise BadRequestError("The current password is not correct", code="invalid_password")
        user.password_hash = hash_password(new_password)
        audit.record(self.db, Actor("user", user.id, ip), "auth.password_changed")
        signed_out = await self.revoke_other_sessions(
            user, session.id if session else None, ip, reason="password_changed"
        )
        await self.db.commit()
        return signed_out

    def _reset_key(self, token: str) -> str:
        return "password-reset:" + digest_secret(self._secret(), PASSWORD_RESET_PURPOSE, token)

    async def request_password_reset(self, email: str, ip: str | None) -> None:
        """Sends a reset link if the account exists. The response never says whether it does."""
        if self.mailer is None:
            raise RuntimeError("AuthService needs a mailer for password resets")
        user = await self.users.get_by_email(email)
        if user is None or not user.is_active:
            return
        token = generate_session_token()
        await self._redis().set(
            self._reset_key(token), str(user.id), ex=PASSWORD_RESET_MINUTES * 60
        )
        url = f"{self.settings.base_url}/reset-password?token={token}"
        audit.record(self.db, Actor("user", user.id, ip), "auth.password_reset_requested")
        await self.db.commit()
        # Failures are logged by the mailer; the response must not reveal account existence.
        with contextlib.suppress(MailError):
            await self.mailer.send(
                templates.password_reset(user.email, url, PASSWORD_RESET_MINUTES)
            )

    async def confirm_password_reset(self, token: str, new_password: str, ip: str | None) -> None:
        if not token or len(token) > 256:
            raise BadRequestError("This reset link is invalid or expired", code="invalid_token")
        user_id = await self._redis().getdel(self._reset_key(token))
        user = await self.users.get(uuid.UUID(str(user_id))) if user_id else None
        if user is None or not user.is_active:
            raise BadRequestError("This reset link is invalid or expired", code="invalid_token")
        user.password_hash = hash_password(new_password)
        audit.record(self.db, Actor("user", user.id, ip), "auth.password_reset")
        await self.revoke_other_sessions(user, None, ip, reason="password_reset")
        await self.db.commit()

    # --- API keys ----------------------------------------------------------

    async def resolve_api_key(self, raw_key: str) -> ApiKey | None:
        parsed = parse_api_key(raw_key)
        if parsed is None:
            return None
        key = await self.api_keys.get_by_prefix(parsed.prefix)
        if key is None:
            return None
        expected = digest_secret(self._secret(), API_KEY_PURPOSE, raw_key)
        if not constant_time_equals(key.key_hash, expected):
            return None
        now = datetime.now(UTC)
        if key.revoked_at is not None or (key.expires_at is not None and key.expires_at <= now):
            return None
        if key.last_used_at is None or now - key.last_used_at > _LAST_USED_GRANULARITY:
            await self.api_keys.touch(key.id, now)
            await self.db.commit()
            key.last_used_at = now
        return key
