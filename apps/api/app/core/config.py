"""Application configuration.

All runtime configuration comes from environment variables (optionally a `.env`
file). Settings are validated at startup so a misconfigured deployment fails
fast instead of running in an insecure state.
"""

from __future__ import annotations

from functools import cached_property
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.core.crypto import Keyring

Environment = Literal["development", "test", "production"]

# Value shipped in .env.example / used by local tooling. Never accepted in production.
DEV_SECRET_KEY = "dev-insecure-secret-key-change-me-0123456789"  # noqa: S105

CommaList = Annotated[list[str], NoDecode]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        # compose.yaml passes optional settings as "${NAME:-}"; empty means "use the default".
        env_ignore_empty=True,
    )

    env: Environment = "development"
    log_level: str = "INFO"
    log_json: bool = Field(default=False, description="Emit JSON logs (enable in production).")

    database_url: str = "postgresql+asyncpg://pv:pv@127.0.0.1:5432/pv"
    redis_url: str = "redis://127.0.0.1:6379/0"
    # Database connections per API process: pool + overflow. Keep
    # containers x WEB_CONCURRENCY x (pool + overflow) below Postgres max_connections.
    db_pool_size: int = Field(default=10, ge=1, le=200)
    db_max_overflow: int = Field(default=10, ge=0, le=200)

    # Root secret. Sub-keys for API-key and session-token hashing are derived from it.
    secret_key: SecretStr = SecretStr(DEV_SECRET_KEY)

    # Browser origins allowed to call the API with cookies (dashboard URL(s)).
    # Development default covers both spellings of the local dashboard address.
    allowed_origins: CommaList = ["http://localhost:3000", "http://127.0.0.1:3000"]
    trusted_hosts: CommaList = ["*"]

    allow_signup: bool = True
    # Email + password sign-in. Turn off to allow single sign-on only (OIDC must be set).
    password_login: bool = True
    session_ttl_hours: int = Field(default=24 * 7, ge=1, le=24 * 90)
    invitation_ttl_days: int = Field(default=7, ge=1, le=90)

    # Outgoing email (invitations, password resets, budget alerts). Unset = no email.
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str = "Project Voice <no-reply@localhost>"

    # Single sign-on with any OpenID Connect provider (Keycloak, Authentik, Dex,
    # Entra ID, Google Workspace, Okta...). Unset issuer = off.
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: SecretStr | None = None
    oidc_display_name: str = "Single sign-on"
    oidc_scopes: str = "openid email profile"
    # Create accounts for people who sign in with SSO for the first time.
    oidc_allow_signup: bool = True
    # Require the provider to mark the email as verified (`email_verified`). Turn off
    # only for providers that never send the claim but own the domain (Entra ID).
    oidc_require_verified_email: bool = True
    # Only these email domains may sign in with SSO (empty = any the provider vouches for).
    oidc_allowed_domains: CommaList = []
    session_cookie_name: str = "pv_session"
    cookie_secure: bool | None = Field(
        default=None, description="Defaults to true outside development."
    )

    # Envelope-encryption master keys for stored provider credentials:
    # "kid:base64key[,kid:base64key]" (first is active). Required in production.
    encryption_keys: SecretStr | None = None
    # Allow provider base URLs that resolve to private networks (e.g. local Ollama).
    # Defaults to true in development and false elsewhere.
    provider_allow_private_networks: bool | None = None
    provider_ops_per_minute: int = Field(default=30, ge=1)
    # Agent tools (HTTP tools and MCP servers). Private network destinations for
    # tools are a separate switch from providers: tools are called with
    # model-chosen arguments, so internal access deserves its own decision.
    # Defaults to true in development and false elsewhere.
    tool_allow_private_networks: bool | None = None
    tool_calls_per_minute: int = Field(default=120, ge=1)
    # JSON file listing local (stdio) MCP servers workspaces may use; unset = none.
    mcp_stdio_config: str | None = None
    # Public URL of the dashboard (used for OAuth redirect URIs). Defaults to the
    # first ALLOWED_ORIGINS entry.
    public_url: str | None = None
    chat_messages_per_minute: int = Field(default=60, ge=1)
    # Real-time voice.
    voice_sessions_per_workspace: int = Field(default=3, ge=1)
    voice_max_session_minutes: int = Field(default=30, ge=1, le=240)
    recordings_dir: str = "data/recordings"
    # Where recordings are stored: a local folder or S3-compatible object storage.
    recordings_storage: Literal["local", "s3"] = "local"
    s3_endpoint: str | None = None  # https://s3.eu-west-1.amazonaws.com, http://minio:9000
    s3_region: str = "us-east-1"
    s3_bucket: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_prefix: str = "recordings"
    # true: bucket in the path (MinIO, most self-hosted stores); false: virtual-hosted.
    s3_path_style: bool = True

    # Telephony. Public URL of the API as phone providers reach it (webhooks and
    # media streams); defaults to PUBLIC_URL (or the first ALLOWED_ORIGINS entry)
    # plus "/api". Phone providers need it to be a public https:// address.
    telephony_public_url: str | None = None
    # Run the outbound campaign dialer in this process (off in tests).
    campaign_worker: bool = True

    # Outbound webhooks. Private network destinations need their own switch
    # (defaults to true in development and false elsewhere).
    webhook_allow_private_networks: bool | None = None
    # Run the webhook delivery worker in this process (off in tests).
    webhook_worker: bool = True
    # Check monthly limits and send budget alerts in this process (off in tests).
    budget_worker: bool = True
    # Turn a webhook off when every delivery attempt failed for this many days (0 = never).
    webhook_auto_disable_days: int = Field(default=3, ge=0, le=60)
    # OpenTelemetry: OTLP/HTTP endpoint (for example http://otel-lgtm:4318); unset = off.
    otel_exporter_otlp_endpoint: str | None = None
    otel_service_name: str = "project-voice-api"
    otel_metric_interval_seconds: int = Field(default=15, ge=1, le=3600)

    max_request_body_bytes: int = Field(default=1_048_576, ge=1024)
    # Knowledge base file uploads (PDF, Word, text).
    knowledge_max_upload_bytes: int = Field(default=10_485_760, ge=1024)
    # Run the document indexing worker in this process (off in tests).
    knowledge_worker: bool = True
    # OCR for scanned PDFs and images (Tesseract). Unset command = "tesseract" on PATH.
    ocr_tesseract_cmd: str | None = None
    ocr_languages: str = Field(default="eng", pattern=r"^[a-z_]{3,}(\+[a-z_]{3,})*$")
    ocr_max_pages: int = Field(default=50, ge=1, le=500)
    auth_rate_limit_per_minute: int = Field(default=10, ge=1)
    api_rate_limit_per_minute: int = Field(default=600, ge=1)

    @field_validator("allowed_origins", "trusted_hosts", "oidc_allowed_domains", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("allowed_origins")
    @classmethod
    def _no_wildcard_origin(cls, value: list[str]) -> list[str]:
        if "*" in value:
            raise ValueError("allowed_origins must list explicit origins; '*' is not permitted")
        return [origin.rstrip("/") for origin in value]

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        secret = self.secret_key.get_secret_value()
        if len(secret) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters")
        if self.env == "production":
            if secret == DEV_SECRET_KEY:
                raise ValueError("SECRET_KEY must be changed from the development default")
            if self.cookie_secure is False:
                raise ValueError("COOKIE_SECURE cannot be disabled in production")
            if "*" in self.trusted_hosts:
                raise ValueError("TRUSTED_HOSTS must be explicit in production")
            if self.encryption_keys is None:
                raise ValueError("ENCRYPTION_KEYS is required in production")
        if self.encryption_keys is not None:
            Keyring.parse(self.encryption_keys.get_secret_value())  # validate format early
        if self.oidc_issuer and not (self.oidc_client_id and self.oidc_client_secret):
            raise ValueError("OIDC_ISSUER needs OIDC_CLIENT_ID and OIDC_CLIENT_SECRET")
        if self.oidc_issuer and self.is_production and not self.oidc_issuer.startswith("https://"):
            raise ValueError("OIDC_ISSUER must be an https:// URL in production")
        if self.recordings_storage == "s3" and not (
            self.s3_endpoint
            and self.s3_bucket
            and self.s3_access_key_id
            and self.s3_secret_access_key
        ):
            raise ValueError(
                "RECORDINGS_STORAGE=s3 needs S3_ENDPOINT, S3_BUCKET, S3_ACCESS_KEY_ID and "
                "S3_SECRET_ACCESS_KEY"
            )
        if not self.password_login and not self.oidc_issuer:
            raise ValueError("PASSWORD_LOGIN=false requires single sign-on (OIDC_ISSUER)")
        return self

    @property
    def sso_enabled(self) -> bool:
        return bool(self.oidc_issuer)

    def build_keyring(self) -> Keyring:
        if self.encryption_keys is not None:
            return Keyring.parse(self.encryption_keys.get_secret_value())
        return Keyring.derived_for_development(self.secret_key.get_secret_value())

    @property
    def allow_private_provider_urls(self) -> bool:
        if self.provider_allow_private_networks is not None:
            return self.provider_allow_private_networks
        return self.env == "development"

    @property
    def allow_private_tool_urls(self) -> bool:
        if self.tool_allow_private_networks is not None:
            return self.tool_allow_private_networks
        return self.env == "development"

    @property
    def allow_private_webhook_urls(self) -> bool:
        if self.webhook_allow_private_networks is not None:
            return self.webhook_allow_private_networks
        return self.env == "development"

    @property
    def base_url(self) -> str:
        return (self.public_url or self.allowed_origins[0]).rstrip("/")

    @property
    def telephony_url(self) -> str:
        return (self.telephony_public_url or self.base_url + "/api").rstrip("/")

    @cached_property
    def secure_cookies(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.env != "development"

    @property
    def is_production(self) -> bool:
        return self.env == "production"
