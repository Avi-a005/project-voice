"""Provider credentials: validation, encryption at rest, and provider operations."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import CryptoError, Keyring, SealedSecret
from app.core.egress import EgressError, parse_destination
from app.core.errors import (
    AppError,
    BadGatewayError,
    ConflictError,
    NotFoundError,
    UnprocessableError,
)
from app.core.logging import get_logger
from app.models import ProviderCredential, Workspace
from app.providers.catalog import CredentialValues, ProviderSpec, get_spec
from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.http import ProviderHttp
from app.providers.interfaces import (
    Capability,
    EmbeddingProvider,
    LLMProvider,
    ModelInfo,
    ProviderKind,
    SpeechRequest,
    STTProvider,
    TTSProvider,
    VoiceInfo,
)
from app.repositories.credentials import CredentialRepository
from app.schemas.providers import CredentialCreate, CredentialUpdate
from app.services import audit
from app.services.audit import Actor
from app.telephony.base import TelephonyProvider
from app.usage.pricing import fields_for

log = get_logger(__name__)
KIND_ORDER = (
    ProviderKind.LLM,
    ProviderKind.STT,
    ProviderKind.TTS,
    ProviderKind.EMBEDDING,
    ProviderKind.TELEPHONY,
)


class CredentialUnreadableError(AppError):
    status_code, code = 500, "credential_unreadable"


def to_app_error(exc: ProviderError) -> AppError:
    if exc.kind is ProviderErrorKind.BLOCKED:
        return UnprocessableError(exc.message, code="egress_blocked")
    return BadGatewayError(exc.message, code="provider_" + exc.kind.value)


def kinds_of(spec: ProviderSpec) -> list[ProviderKind]:
    return [k for k in KIND_ORDER if k in spec.kinds]


def unsupported(spec: ProviderSpec, what: str) -> UnprocessableError:
    return UnprocessableError(
        spec.name + " does not support " + what, code="capability_unsupported"
    )


@dataclass(frozen=True, slots=True)
class TestOutcome:
    ok: bool
    kind: ProviderKind
    latency_ms: int
    error_code: str | None
    message: str


@dataclass(frozen=True, slots=True)
class SpeechStream:
    content_type: str
    chunks: AsyncIterator[bytes]


class CredentialService:
    def __init__(self, db: AsyncSession, keyring: Keyring, http: ProviderHttp) -> None:
        self.db = db
        self.keyring = keyring
        self.http = http
        self.repo = CredentialRepository(db)

    # --- CRUD -------------------------------------------------------------

    async def list_all(self, workspace: Workspace) -> list[ProviderCredential]:
        return await self.repo.list_for_workspace(workspace.id)

    async def get(self, workspace: Workspace, credential_id: uuid.UUID) -> ProviderCredential:
        credential = await self.repo.get_in_workspace(workspace.id, credential_id)
        if credential is None:
            raise NotFoundError("Credential not found")
        return credential

    async def create(
        self,
        workspace: Workspace,
        req: CredentialCreate,
        created_by: uuid.UUID | None,
        actor: Actor,
    ) -> ProviderCredential:
        spec = self._spec(req.provider)
        secrets, config = self._split_values(spec, req.values)
        if await self.repo.label_exists(workspace.id, req.label):
            raise ConflictError("A credential with this label already exists", code="label_taken")
        credential = ProviderCredential(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            provider=spec.slug,
            label=req.label,
            config=config,
            created_by_user_id=created_by,
        )
        self._store_secrets(credential, secrets)
        self.repo.add(credential)
        audit.record(
            self.db,
            actor,
            "provider_credential.created",
            workspace_id=workspace.id,
            target_type="provider_credential",
            target_id=credential.id,
            details={"provider": spec.slug, "label": req.label},
        )
        await self.db.commit()
        await self.db.refresh(credential)
        return credential

    async def update(
        self,
        workspace: Workspace,
        credential_id: uuid.UUID,
        req: CredentialUpdate,
        actor: Actor,
    ) -> ProviderCredential:
        credential = await self.get(workspace, credential_id)
        spec = self._spec(credential.provider)
        changed: list[str] = []
        if req.label is not None and req.label != credential.label:
            if await self.repo.label_exists(workspace.id, req.label, exclude=credential.id):
                raise ConflictError(
                    "A credential with this label already exists", code="label_taken"
                )
            credential.label = req.label
            changed.append("label")
        if req.values:
            current = self._decrypt(credential)
            merged = {**current.secrets, **current.config, **req.values}
            secrets, config = self._split_values(spec, merged)
            credential.config = config
            self._store_secrets(credential, secrets)
            for name in req.values:
                changed.append("rotated:" + name if name in spec.secret_fields else name)
            # A new secret or endpoint invalidates the previous test result.
            credential.last_tested_at = None
            credential.last_test_ok = None
            credential.last_test_message = None
        if changed:
            audit.record(
                self.db,
                actor,
                "provider_credential.updated",
                workspace_id=workspace.id,
                target_type="provider_credential",
                target_id=credential.id,
                details={"changes": changed},
            )
            await self.db.commit()
            await self.db.refresh(credential)
        return credential

    async def set_prices(
        self,
        workspace: Workspace,
        credential_id: uuid.UUID,
        prices: dict[str, float | None],
        actor: Actor,
    ) -> ProviderCredential:
        credential = await self.get(workspace, credential_id)
        spec = self._spec(credential.provider)
        allowed = {f.name for f in fields_for(kinds_of(spec))}
        wrong = sorted(set(prices) - allowed)
        if wrong:
            raise UnprocessableError(
                spec.name + " has no prices for: " + ", ".join(wrong), code="unknown_price"
            )
        merged = dict(credential.prices or {})
        for name, value in prices.items():
            if value is None:
                merged.pop(name, None)
            else:
                merged[name] = float(value)
        credential.prices = merged
        audit.record(
            self.db,
            actor,
            "provider_credential.prices_updated",
            workspace_id=workspace.id,
            target_type="provider_credential",
            target_id=credential.id,
            details={"prices": merged},
        )
        await self.db.commit()
        await self.db.refresh(credential)
        return credential

    async def delete(self, workspace: Workspace, credential_id: uuid.UUID, actor: Actor) -> None:
        credential = await self.get(workspace, credential_id)
        audit.record(
            self.db,
            actor,
            "provider_credential.deleted",
            workspace_id=workspace.id,
            target_type="provider_credential",
            target_id=credential.id,
            details={"provider": credential.provider, "label": credential.label},
        )
        await self.repo.delete(credential)
        await self.db.commit()

    # --- Provider operations ----------------------------------------------

    async def test(self, credential: ProviderCredential, actor: Actor) -> TestOutcome:
        spec = self._spec(credential.provider)
        kind = kinds_of(spec)[0]
        values = self._decrypt(credential)
        started = time.perf_counter()
        error: ProviderError | None = None
        try:
            if kind is ProviderKind.LLM:
                await self._llm(spec, values).verify()
            elif kind is ProviderKind.STT:
                await self._stt(spec, values).verify()
            elif kind is ProviderKind.TELEPHONY:
                await self._telephony(spec, values).verify()
            else:
                await self._tts(spec, values).verify()
        except ProviderError as exc:
            error = exc
        latency_ms = round((time.perf_counter() - started) * 1000)
        message = error.message if error else "Connection verified"
        credential.last_tested_at = datetime.now(UTC)
        credential.last_test_ok = error is None
        credential.last_test_message = message[:500]
        audit.record(
            self.db,
            actor,
            "provider_credential.tested",
            workspace_id=credential.workspace_id,
            target_type="provider_credential",
            target_id=credential.id,
            details={"ok": error is None, "error": error.kind.value if error else None},
        )
        await self.db.commit()
        return TestOutcome(
            ok=error is None,
            kind=kind,
            latency_ms=latency_ms,
            error_code="provider_" + error.kind.value if error else None,
            message=message,
        )

    def values_for(self, credential: ProviderCredential) -> CredentialValues:
        """Decrypted secrets and config (used to build real-time voice services)."""
        return self._decrypt(credential)

    def llm_for(self, credential: ProviderCredential) -> LLMProvider:
        """Builds the LLM adapter for a stored credential (used by the agent runtime)."""
        spec = self._spec(credential.provider)
        self._require(spec, ProviderKind.LLM, None)
        return self._llm(spec, self._decrypt(credential))

    def embedder_for(self, credential: ProviderCredential) -> EmbeddingProvider:
        """Builds the embedding adapter for a stored credential (knowledge bases)."""
        spec = self._spec(credential.provider)
        self._require(spec, ProviderKind.EMBEDDING, None)
        if spec.embedding is None:
            raise unsupported(spec, "embeddings")
        return spec.embedding(self.http, self._decrypt(credential))

    def telephony_for(self, credential: ProviderCredential) -> TelephonyProvider:
        """Builds the telephony adapter for a stored phone-provider credential."""
        spec = self._spec(credential.provider)
        self._require(spec, ProviderKind.TELEPHONY, None)
        return self._telephony(spec, self._decrypt(credential))

    async def list_models(
        self, credential: ProviderCredential, kind: ProviderKind
    ) -> list[ModelInfo]:
        spec = self._spec(credential.provider)
        self._require(spec, kind, Capability.MODEL_LISTING)
        values = self._decrypt(credential)
        try:
            if kind in (ProviderKind.LLM, ProviderKind.EMBEDDING):
                return await self._llm(spec, values).list_models()
            return await self._stt(spec, values).list_models()
        except ProviderError as exc:
            raise to_app_error(exc) from exc

    async def list_voices(self, credential: ProviderCredential) -> list[VoiceInfo]:
        spec = self._spec(credential.provider)
        self._require(spec, ProviderKind.TTS, Capability.VOICE_LISTING)
        try:
            return await self._tts(spec, self._decrypt(credential)).list_voices()
        except ProviderError as exc:
            raise to_app_error(exc) from exc

    async def speech(self, credential: ProviderCredential, request: SpeechRequest) -> SpeechStream:
        """Starts synthesis and waits for the first chunk, so provider errors surface
        as proper HTTP errors instead of a truncated audio stream."""
        spec = self._spec(credential.provider)
        self._require(spec, ProviderKind.TTS, None)
        tts = self._tts(spec, self._decrypt(credential))
        stream = tts.synthesize(request).__aiter__()
        try:
            first = await anext(stream)
        except StopAsyncIteration as exc:
            raise BadGatewayError("Provider returned no audio", code="provider_protocol") from exc
        except ProviderError as exc:
            raise to_app_error(exc) from exc

        async def chunks() -> AsyncIterator[bytes]:
            yield first
            try:
                async for chunk in stream:
                    yield chunk
            except ProviderError as exc:  # headers already sent; end the stream
                log.warning("tts_stream_interrupted", error=exc.kind.value)

        return SpeechStream(tts.content_type, chunks())

    # --- Internals --------------------------------------------------------

    @staticmethod
    def _spec(slug: str) -> ProviderSpec:
        spec = get_spec(slug)
        if spec is None:
            raise UnprocessableError("Unknown provider: " + slug, code="unknown_provider")
        return spec

    @staticmethod
    def _require(spec: ProviderSpec, kind: ProviderKind, capability: Capability | None) -> None:
        support = spec.kinds.get(kind)
        if support is None or (capability is not None and capability not in support.capabilities):
            raise unsupported(spec, capability.value if capability else kind.value)

    @staticmethod
    def _split_values(
        spec: ProviderSpec, values: dict[str, str]
    ) -> tuple[dict[str, str], dict[str, str]]:
        known = {f.name: f for f in spec.fields}
        unknown = sorted(set(values) - set(known))
        if unknown:
            raise UnprocessableError(
                "Unknown fields for " + spec.name + ": " + ", ".join(unknown),
                code="unknown_fields",
            )
        secrets: dict[str, str] = {}
        config: dict[str, str] = {}
        for name, field in known.items():
            value = values.get(name, "")
            if not value:
                if field.required:
                    raise UnprocessableError(field.label + " is required", code="missing_field")
                continue
            if field.input == "url":
                try:
                    parse_destination(value)
                except EgressError as exc:
                    raise UnprocessableError(
                        field.label + ": " + str(exc), code="invalid_url"
                    ) from exc
            (secrets if field.secret else config)[name] = value
        return secrets, config

    @staticmethod
    def _aad(credential: ProviderCredential) -> bytes:
        parts = [credential.workspace_id, credential.id, credential.provider]
        return ("pv:provider-credential:" + ":".join(str(p) for p in parts)).encode()

    def _store_secrets(self, credential: ProviderCredential, secrets: dict[str, str]) -> None:
        sealed = self.keyring.seal(json.dumps(secrets).encode(), self._aad(credential))
        credential.key_id = sealed.key_id
        credential.wrapped_key = sealed.wrapped_key
        credential.ciphertext = sealed.ciphertext
        primary = secrets.get("api_key")
        # Only show a hint for keys long enough that 4 characters reveal little.
        credential.secret_hint = primary[-4:] if primary and len(primary) >= 16 else None

    def _decrypt(self, credential: ProviderCredential) -> CredentialValues:
        sealed = SealedSecret(credential.key_id, credential.wrapped_key, credential.ciphertext)
        try:
            secrets = json.loads(self.keyring.open(sealed, self._aad(credential)))
        except (CryptoError, ValueError) as exc:
            log.error("credential_decrypt_failed", credential_id=str(credential.id))
            raise CredentialUnreadableError(
                "This credential cannot be decrypted with the configured ENCRYPTION_KEYS"
            ) from exc
        return CredentialValues(secrets=secrets, config=dict(credential.config))

    def _llm(self, spec: ProviderSpec, values: CredentialValues) -> LLMProvider:
        if spec.llm is None:
            raise unsupported(spec, "llm")
        return spec.llm(self.http, values)

    def _stt(self, spec: ProviderSpec, values: CredentialValues) -> STTProvider:
        if spec.stt is None:
            raise unsupported(spec, "stt")
        return spec.stt(self.http, values)

    def _telephony(self, spec: ProviderSpec, values: CredentialValues) -> TelephonyProvider:
        if spec.telephony is None:
            raise unsupported(spec, "telephony")
        return spec.telephony(self.http, values)

    def _tts(self, spec: ProviderSpec, values: CredentialValues) -> TTSProvider:
        if spec.tts is None:
            raise unsupported(spec, "tts")
        return spec.tts(self.http, values)
