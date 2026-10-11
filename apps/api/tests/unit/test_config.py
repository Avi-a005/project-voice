import pytest
from pydantic import ValidationError

from app.core.config import DEV_SECRET_KEY, Settings
from app.core.crypto import generate_key_spec

STRONG = "s" * 48
KEYS = generate_key_spec()


def test_defaults_are_valid_for_development() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.env == "development"
    assert settings.secure_cookies is False


def test_csv_lists_are_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://a.example, https://b.example/")
    monkeypatch.setenv("TRUSTED_HOSTS", "a.example,b.example")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.allowed_origins == ["https://a.example", "https://b.example"]
    assert settings.trusted_hosts == ["a.example", "b.example"]


def test_empty_environment_values_mean_default(monkeypatch: pytest.MonkeyPatch) -> None:
    # compose.yaml passes unset optional settings as empty strings.
    monkeypatch.setenv("SMTP_PORT", "")
    monkeypatch.setenv("SMTP_HOST", "")
    monkeypatch.setenv("OIDC_ISSUER", "")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.smtp_port == 587
    assert settings.smtp_host is None
    assert settings.sso_enabled is False


def test_wildcard_origin_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, allowed_origins=["*"])  # type: ignore[call-arg]


def test_short_secret_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, secret_key="short")  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "overrides",
    [
        {"secret_key": DEV_SECRET_KEY, "trusted_hosts": ["voice.example"], "encryption_keys": KEYS},
        {"secret_key": STRONG, "trusted_hosts": ["*"], "encryption_keys": KEYS},
        {
            "secret_key": STRONG,
            "trusted_hosts": ["voice.example"],
            "cookie_secure": False,
            "encryption_keys": KEYS,
        },
        {"secret_key": STRONG, "trusted_hosts": ["voice.example"]},
    ],
)
def test_production_guards(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, env="production", **overrides)  # type: ignore[call-arg, arg-type]


def test_valid_production_settings() -> None:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        env="production",
        secret_key=STRONG,
        trusted_hosts=["voice.example"],
        encryption_keys=KEYS,
    )
    assert settings.secure_cookies is True
    assert settings.allow_private_provider_urls is False
    assert settings.build_keyring().active_key_id == "k1"


def test_invalid_encryption_keys_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, encryption_keys="k1:short")  # type: ignore[call-arg]


def test_development_defaults_for_providers() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.allow_private_provider_urls is True
    assert settings.build_keyring().active_key_id == "dev"
