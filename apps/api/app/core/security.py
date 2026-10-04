"""Credential primitives: password hashing, opaque tokens and API keys.

Storage strategy
----------------
* Passwords: argon2id (memory-hard, salted, self-describing hash strings).
* Session tokens and API keys: high-entropy random secrets, stored only as
  HMAC-SHA256 digests keyed with a sub-key derived from SECRET_KEY. A database
  leak alone therefore cannot be used to authenticate, and lookups stay O(1).
  (Slow hashes are unnecessary for 256-bit random secrets.)

API key format: ``pv_<env>_<prefix>_<secret>``
  * ``env`` is ``live`` in production and ``test`` elsewhere, so keys are
    recognisable by secret scanners and environments are not mixed up.
  * ``prefix`` (8 chars) is stored in clear text and indexed; it is displayed in
    the UI to identify a key without revealing it.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import string
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.brand import API_KEY_PREFIX

_hasher = PasswordHasher()  # argon2id with library-recommended parameters
# Verified against when the user does not exist, to equalise login timing.
_DUMMY_HASH = _hasher.hash("timing-equaliser-not-a-real-password")

_ALPHABET = string.ascii_letters + string.digits
_API_KEY_RE = re.compile(
    rf"^{API_KEY_PREFIX}_(live|test)_([a-z0-9]{{8}})_([A-Za-z0-9]{{40}})$",
)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """Constant-ish time verification; always performs one argon2 verification."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def _derive_key(root_secret: str, purpose: str) -> bytes:
    return hmac.new(root_secret.encode(), f"pv:{purpose}".encode(), hashlib.sha256).digest()


def digest_secret(root_secret: str, purpose: str, value: str) -> str:
    """Keyed digest used to store tokens/API keys at rest."""
    return hmac.new(_derive_key(root_secret, purpose), value.encode(), hashlib.sha256).hexdigest()


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


@dataclass(frozen=True, slots=True)
class GeneratedApiKey:
    plaintext: str
    prefix: str


@dataclass(frozen=True, slots=True)
class ParsedApiKey:
    env: str
    prefix: str


def generate_api_key(*, production: bool) -> GeneratedApiKey:
    env = "live" if production else "test"
    prefix = "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(8))
    body = "".join(secrets.choice(_ALPHABET) for _ in range(40))
    return GeneratedApiKey(plaintext=f"{API_KEY_PREFIX}_{env}_{prefix}_{body}", prefix=prefix)


def parse_api_key(value: str) -> ParsedApiKey | None:
    match = _API_KEY_RE.match(value)
    if not match:
        return None
    return ParsedApiKey(env=match.group(1), prefix=match.group(2))


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
