import base64

from app.core import totp

# RFC 6238 appendix B: SHA-1 secret "12345678901234567890" (last 6 of the 8-digit codes).
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()


def test_rfc6238_vectors() -> None:
    for timestamp, expected in [(59, "287082"), (1111111109, "081804"), (2000000000, "279037")]:
        assert totp.code_at(RFC_SECRET, totp.current_step(timestamp)) == expected


def test_verify_accepts_drift_and_refuses_reuse() -> None:
    now = 1_800_000_000.0
    step = totp.current_step(now)
    previous = totp.code_at(RFC_SECRET, step - 1)
    assert totp.verify(RFC_SECRET, previous, last_step=None, now=now) == step - 1
    assert totp.verify(RFC_SECRET, previous, last_step=step - 1, now=now) is None
    two_back = totp.code_at(RFC_SECRET, step - 2)
    assert totp.verify(RFC_SECRET, two_back, last_step=None, now=now) is None
    current = totp.code_at(RFC_SECRET, step)
    assert totp.verify(RFC_SECRET, current[:3] + " " + current[3:], last_step=None, now=now) == step
    assert totp.verify(RFC_SECRET, "abcdef", last_step=None, now=now) is None


def test_generated_secrets_and_recovery_codes() -> None:
    secret = totp.generate_secret()
    assert len(secret) == 32
    assert totp.code_at(secret, 1).isdigit()
    codes = totp.generate_recovery_codes()
    assert len(set(codes)) == 10
    assert all(len(c) == 11 and c[5] == "-" for c in codes)
    assert totp.normalize_recovery_code(codes[0].upper().replace("-", " ")) == codes[0]


def test_provisioning_uri() -> None:
    uri = totp.provisioning_uri("ABC", "a@b.co", "Project Voice")
    assert uri.startswith(
        "otpauth://totp/Project%20Voice%3Aa%40b.co?secret=ABC&issuer=Project+Voice"
    )
