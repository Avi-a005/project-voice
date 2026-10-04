from app.core.security import (
    digest_secret,
    generate_api_key,
    hash_password,
    parse_api_key,
    verify_password,
)


def test_password_hash_roundtrip() -> None:
    hashed = hash_password("correct horse battery staple")
    assert hashed.startswith("$argon2id$")
    assert verify_password("correct horse battery staple", hashed)
    assert not verify_password("wrong password", hashed)


def test_verify_without_hash_is_false() -> None:
    assert not verify_password("anything", None)
    assert not verify_password("anything", "not-a-hash")


def test_api_key_format_and_parse() -> None:
    key = generate_api_key(production=True)
    assert key.plaintext.startswith(f"pv_live_{key.prefix}_")
    parsed = parse_api_key(key.plaintext)
    assert parsed is not None
    assert parsed.prefix == key.prefix
    assert parsed.env == "live"
    assert generate_api_key(production=False).plaintext.startswith("pv_test_")


def test_api_keys_are_unique() -> None:
    keys = {generate_api_key(production=False).plaintext for _ in range(200)}
    assert len(keys) == 200


def test_parse_rejects_malformed_keys() -> None:
    for value in [
        "",
        "pv_live_short_x",
        "sk_live_abcdefgh_" + "a" * 40,
        "pv_live_ABCDEFGH_" + "a" * 40,
    ]:
        assert parse_api_key(value) is None


def test_digest_is_keyed_and_purpose_bound() -> None:
    a = digest_secret("k" * 32, "api-key", "value")
    assert a == digest_secret("k" * 32, "api-key", "value")
    assert a != digest_secret("k" * 32, "session-token", "value")
    assert a != digest_secret("j" * 32, "api-key", "value")
