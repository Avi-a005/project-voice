import base64
import os

import pytest

from app.core.crypto import CryptoError, Keyring, SealedSecret, generate_key_spec


def _ring(*kids: str) -> Keyring:
    return Keyring({k: os.urandom(32) for k in kids}, kids[0])


def test_seal_and_open_roundtrip() -> None:
    ring = _ring("k1")
    sealed = ring.seal(b'{"api_key":"sk-123"}', b"ws1:cred1")
    assert sealed.key_id == "k1"
    assert b"sk-123" not in sealed.ciphertext
    assert ring.open(sealed, b"ws1:cred1") == b'{"api_key":"sk-123"}'


def test_each_seal_uses_fresh_keys_and_nonces() -> None:
    ring = _ring("k1")
    a, b = ring.seal(b"same", b"aad"), ring.seal(b"same", b"aad")
    assert a.ciphertext != b.ciphertext
    assert a.wrapped_key != b.wrapped_key


def test_wrong_aad_is_rejected() -> None:
    ring = _ring("k1")
    sealed = ring.seal(b"secret", b"workspace-a:cred")
    with pytest.raises(CryptoError):
        ring.open(sealed, b"workspace-b:cred")


def test_tampering_is_rejected() -> None:
    ring = _ring("k1")
    sealed = ring.seal(b"secret", b"aad")
    flipped = bytes([sealed.ciphertext[-1] ^ 1])
    tampered = SealedSecret(sealed.key_id, sealed.wrapped_key, sealed.ciphertext[:-1] + flipped)
    with pytest.raises(CryptoError):
        ring.open(tampered, b"aad")


def test_rotation_keeps_old_keys_readable() -> None:
    old_key, new_key = os.urandom(32), os.urandom(32)
    old_ring = Keyring({"k1": old_key}, "k1")
    sealed = old_ring.seal(b"secret", b"aad")
    rotated = Keyring({"k2": new_key, "k1": old_key}, "k2")
    assert rotated.open(sealed, b"aad") == b"secret"
    assert rotated.seal(b"x", b"aad").key_id == "k2"
    with pytest.raises(CryptoError):
        Keyring({"k2": new_key}, "k2").open(sealed, b"aad")


def test_parse_spec() -> None:
    spec = generate_key_spec("k2") + "," + generate_key_spec("k1")
    ring = Keyring.parse(spec)
    assert ring.active_key_id == "k2"
    assert ring.key_ids == ["k2", "k1"]


@pytest.mark.parametrize(
    "spec",
    [
        "",
        "nokey",
        "k1:not-base64!!",
        "k1:" + base64.b64encode(b"short").decode(),
        "BAD ID:" + base64.b64encode(os.urandom(32)).decode(),
        generate_key_spec("k1") + "," + generate_key_spec("k1"),
    ],
)
def test_parse_rejects_invalid_specs(spec: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011
        Keyring.parse(spec)


def test_development_keyring_is_deterministic() -> None:
    a = Keyring.derived_for_development("x" * 40)
    b = Keyring.derived_for_development("x" * 40)
    assert a.open(b.seal(b"v", b"aad"), b"aad") == b"v"
