"""Envelope encryption for secrets stored at rest (provider credentials).

Each record gets a fresh 256-bit data-encryption key (DEK). The payload is
encrypted with the DEK using AES-256-GCM, and the DEK is wrapped (encrypted)
with a key-encryption key (KEK) from the configured keyring, also AES-256-GCM.

Both layers use the same Additional Authenticated Data (AAD), which binds the
ciphertext to its owner (e.g. workspace + record id). A ciphertext copied into
another row or workspace fails authentication instead of decrypting.

The keyring holds several KEKs identified by an id; new data is sealed with the
first (active) key while older keys remain available for decryption, which
allows key rotation without downtime.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_NONCE_BYTES = 12
_KEY_BYTES = 32
_KID_ALLOWED = set("abcdefghijklmnopqrstuvwxyz0123456789-_")


class CryptoError(Exception):
    """Raised when a secret cannot be decrypted (wrong key, tampering, wrong AAD)."""


@dataclass(frozen=True, slots=True)
class SealedSecret:
    key_id: str
    wrapped_key: bytes  # nonce || AESGCM(KEK, DEK)
    ciphertext: bytes  # nonce || AESGCM(DEK, payload)


class Keyring:
    def __init__(self, keys: dict[str, bytes], active_key_id: str) -> None:
        if active_key_id not in keys:
            raise ValueError("active key id is not in the keyring")
        for kid, key in keys.items():
            if len(key) != _KEY_BYTES:
                raise ValueError(f"key '{kid}' must be exactly 32 bytes")
        self._keys = dict(keys)
        self.active_key_id = active_key_id

    @classmethod
    def parse(cls, spec: str) -> Keyring:
        """Parses ``kid:base64key[,kid:base64key...]``; the first entry is active."""
        keys: dict[str, bytes] = {}
        order: list[str] = []
        for raw in spec.split(","):
            entry = raw.strip()
            if not entry:
                continue
            kid, sep, encoded = entry.partition(":")
            if not sep or not kid or not set(kid) <= _KID_ALLOWED:
                raise ValueError("ENCRYPTION_KEYS entries must look like 'kid:base64key'")
            try:
                key = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ValueError(f"key '{kid}' is not valid base64") from exc
            if kid in keys:
                raise ValueError(f"duplicate key id '{kid}'")
            keys[kid] = key
            order.append(kid)
        if not order:
            raise ValueError("ENCRYPTION_KEYS is empty")
        return cls(keys, order[0])

    @classmethod
    def derived_for_development(cls, root_secret: str) -> Keyring:
        """Deterministic dev-only key so local data survives restarts. Never used in production."""
        key = hmac.new(root_secret.encode(), b"pv:dev-encryption-key", hashlib.sha256).digest()
        return cls({"dev": key}, "dev")

    @property
    def key_ids(self) -> list[str]:
        return list(self._keys)

    def seal(self, plaintext: bytes, aad: bytes) -> SealedSecret:
        dek = AESGCM.generate_key(bit_length=256)
        payload_nonce = os.urandom(_NONCE_BYTES)
        ciphertext = payload_nonce + AESGCM(dek).encrypt(payload_nonce, plaintext, aad)
        wrap_nonce = os.urandom(_NONCE_BYTES)
        kek = self._keys[self.active_key_id]
        wrapped = wrap_nonce + AESGCM(kek).encrypt(wrap_nonce, dek, aad)
        return SealedSecret(self.active_key_id, wrapped, ciphertext)

    def open(self, sealed: SealedSecret, aad: bytes) -> bytes:
        kek = self._keys.get(sealed.key_id)
        if kek is None:
            raise CryptoError(f"encryption key '{sealed.key_id}' is not configured")
        try:
            dek = AESGCM(kek).decrypt(
                sealed.wrapped_key[:_NONCE_BYTES], sealed.wrapped_key[_NONCE_BYTES:], aad
            )
            return AESGCM(dek).decrypt(
                sealed.ciphertext[:_NONCE_BYTES], sealed.ciphertext[_NONCE_BYTES:], aad
            )
        except (InvalidTag, ValueError) as exc:
            raise CryptoError("secret could not be decrypted") from exc


def generate_key_spec(key_id: str = "k1") -> str:
    """Returns a new ``kid:base64key`` entry for ENCRYPTION_KEYS."""
    return f"{key_id}:{base64.b64encode(os.urandom(_KEY_BYTES)).decode()}"
