import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, update

from app.models import AuditLog, ProviderCredential
from tests.integration.conftest import ClientFactory, RegisterFn
from tests.integration.fake_providers import fake_http

GOOD_KEY = "sk-good-0123456789abcdef"


@pytest.fixture
async def upstream(app: FastAPI) -> AsyncIterator[None]:
    original = app.state.provider_http
    app.state.provider_http = fake_http()
    yield
    await app.state.provider_http.aclose()
    app.state.provider_http = original


async def _create(client: AsyncClient, **overrides: Any) -> Any:
    body = {"provider": "openai", "label": "OpenAI prod", "values": {"api_key": GOOD_KEY}}
    body.update(overrides)
    response = await client.post("/v1/credentials", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def test_catalog_lists_providers(client: AsyncClient, register: RegisterFn) -> None:
    assert (await client.get("/v1/providers")).status_code == 401
    await register(client)
    catalog = {p["slug"]: p for p in (await client.get("/v1/providers")).json()}
    assert set(catalog) == {
        "openai", "anthropic", "google", "openai_compatible", "groq", "mistral", "azure_openai",
        "deepgram", "whisper_compatible", "elevenlabs", "cartesia", "openai_compatible_tts",
        "twilio", "telnyx", "vonage",
    }  # fmt: skip
    assert [k["kind"] for k in catalog["twilio"]["kinds"]] == ["telephony"]
    assert [k["kind"] for k in catalog["openai"]["kinds"]] == ["llm", "stt", "tts", "embedding"]
    assert catalog["openai_compatible"]["fields"][0]["name"] == "base_url"
    assert "voice_listing" in catalog["cartesia"]["kinds"][0]["capabilities"]


async def test_create_never_exposes_or_stores_plaintext(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    created = await _create(client)
    assert created["secret_hint"] == GOOD_KEY[-4:]
    assert created["kinds"] == ["llm", "stt", "tts", "embedding"]
    assert GOOD_KEY not in str(created)
    assert GOOD_KEY not in (await client.get("/v1/credentials")).text

    async with app.state.sessionmaker() as db:
        row = await db.get(ProviderCredential, uuid.UUID(created["id"]))
        assert row is not None
        assert GOOD_KEY.encode() not in row.ciphertext
        assert row.key_id == "dev" or row.key_id
        logs = (await db.execute(select(AuditLog))).scalars().all()
        assert all(GOOD_KEY not in str(entry.details) for entry in logs)


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"provider": "nope", "label": "x", "values": {}}, "unknown_provider"),
        ({"provider": "openai", "label": "x", "values": {}}, "missing_field"),
        (
            {"provider": "openai", "label": "x", "values": {"api_key": "k", "x": "y"}},
            "unknown_fields",
        ),
        (
            {"provider": "openai_compatible", "label": "x", "values": {"base_url": "ftp://h"}},
            "invalid_url",
        ),
    ],
)
async def test_create_validation(
    client: AsyncClient, register: RegisterFn, body: dict[str, Any], code: str
) -> None:
    await register(client)
    response = await client.post("/v1/credentials", json=body)
    assert response.status_code == 422
    assert response.json()["code"] == code


async def test_duplicate_label_conflicts(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    await _create(client)
    response = await client.post(
        "/v1/credentials",
        json={"provider": "anthropic", "label": "OpenAI prod", "values": {"api_key": "x" * 20}},
    )
    assert response.status_code == 409


async def test_roles_and_isolation(make_client: ClientFactory, register: RegisterFn) -> None:
    alice, bob = make_client(), make_client()
    a = await register(alice, email="alice@example.com")
    await register(bob, email="bob@example.com")
    created = await _create(alice)

    # Bob cannot see Alice's credential from his own workspace.
    assert (await bob.get(f"/v1/credentials/{created['id']}")).status_code == 404

    await alice.post("/v1/members", json={"email": "bob@example.com", "role": "member"})
    bob.headers["x-workspace-id"] = a["workspace_id"]
    assert (await bob.get("/v1/credentials")).status_code == 200
    denied = await bob.post(
        "/v1/credentials", json={"provider": "openai", "label": "b", "values": {"api_key": "k"}}
    )
    assert denied.status_code == 403
    assert (await bob.delete(f"/v1/credentials/{created['id']}")).status_code == 403

    bob_id = (await bob.get("/v1/auth/me")).json()["user"]["id"]
    await alice.patch(f"/v1/members/{bob_id}", json={"role": "viewer"})
    assert (await bob.get("/v1/credentials")).status_code == 403


@pytest.mark.usefixtures("upstream")
async def test_connection_test_success_and_failure(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    good = await _create(client)
    result = (await client.post(f"/v1/credentials/{good['id']}/test")).json()
    assert result["ok"] is True
    assert result["kind"] == "llm"
    assert result["message"] == "Connection verified"
    stored = (await client.get(f"/v1/credentials/{good['id']}")).json()
    assert stored["last_test_ok"] is True

    bad = await _create(client, label="Bad", values={"api_key": "sk-bad-0123456789abcdef"})
    result = (await client.post(f"/v1/credentials/{bad['id']}/test")).json()
    assert result["ok"] is False
    assert result["error_code"] == "provider_auth"
    assert result["message"] == "Invalid API key"


@pytest.mark.usefixtures("upstream")
async def test_models_voices_and_capabilities(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    openai = await _create(client)
    models = (await client.get(f"/v1/credentials/{openai['id']}/models")).json()
    assert [m["id"] for m in models] == ["model-a", "model-b"]

    eleven = await _create(
        client, provider="elevenlabs", label="Voices", values={"api_key": "xi-good-key-123456"}
    )
    voices = (await client.get(f"/v1/credentials/{eleven['id']}/voices")).json()
    assert voices == [{"id": "v1", "name": "Aria", "language": "en", "description": None}]

    # ElevenLabs has no LLM; Deepgram cannot list voices.
    unsupported = await client.get(f"/v1/credentials/{eleven['id']}/models?kind=llm")
    assert unsupported.status_code == 422
    assert unsupported.json()["code"] == "capability_unsupported"


@pytest.mark.usefixtures("upstream")
async def test_speech_preview_streams_audio(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    eleven = await _create(
        client, provider="elevenlabs", label="Voices", values={"api_key": "xi-good-key-123456"}
    )
    response = await client.post(
        f"/v1/credentials/{eleven['id']}/speech", json={"text": "Hello there", "voice": "v1"}
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.content == b"ID3-fake-mp3-audio"

    failed = await client.post(
        f"/v1/credentials/{eleven['id']}/speech", json={"text": "Hi", "voice": "missing"}
    )
    assert failed.status_code == 502
    assert failed.json()["code"] == "provider_invalid_request"
    assert failed.json()["detail"] == "voice_not_found"


@pytest.mark.usefixtures("upstream")
async def test_rotate_secret_resets_test_status(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    created = await _create(client)
    await client.post(f"/v1/credentials/{created['id']}/test")
    new_key = "sk-good-rotated-9999zzzz"
    updated = (
        await client.patch(
            f"/v1/credentials/{created['id']}",
            json={"label": "Renamed", "values": {"api_key": new_key}},
        )
    ).json()
    assert updated["label"] == "Renamed"
    assert updated["secret_hint"] == "zzzz"
    assert updated["last_test_ok"] is None
    entries = (await client.get("/v1/audit-logs")).json()["items"]
    update_entry = next(e for e in entries if e["action"] == "provider_credential.updated")
    assert update_entry["details"]["changes"] == ["label", "rotated:api_key"]
    assert new_key not in str(entries)


async def test_metadata_destination_blocked_at_request_time(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    original = app.state.provider_http
    app.state.provider_http = fake_http(real_guard=True)
    try:
        created = await _create(
            client,
            provider="openai_compatible",
            label="Sneaky",
            values={"base_url": "http://169.254.169.254/latest"},
        )
        result = (await client.post(f"/v1/credentials/{created['id']}/test")).json()
        assert result["ok"] is False
        assert result["error_code"] == "provider_blocked"
    finally:
        await app.state.provider_http.aclose()
        app.state.provider_http = original


async def test_ciphertext_is_bound_to_its_row(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    first = await _create(client)
    second = await _create(client, label="Second", values={"api_key": "sk-other-0123456789ab"})
    async with app.state.sessionmaker() as db:
        source = await db.get(ProviderCredential, uuid.UUID(first["id"]))
        assert source is not None
        await db.execute(
            update(ProviderCredential)
            .where(ProviderCredential.id == uuid.UUID(second["id"]))
            .values(wrapped_key=source.wrapped_key, ciphertext=source.ciphertext)
        )
        await db.commit()
    response = await client.post(f"/v1/credentials/{second['id']}/test")
    assert response.status_code == 500
    assert response.json()["code"] == "credential_unreadable"


@pytest.mark.usefixtures("upstream")
async def test_provider_operations_are_rate_limited(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    created = await _create(client)
    statuses = [
        (await client.post(f"/v1/credentials/{created['id']}/test")).status_code for _ in range(31)
    ]
    assert statuses[:30] == [200] * 30
    assert statuses[30] == 429


async def test_delete(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    created = await _create(client)
    assert (await client.delete(f"/v1/credentials/{created['id']}")).status_code == 204
    assert (await client.get(f"/v1/credentials/{created['id']}")).status_code == 404
