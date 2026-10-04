from asgi_lifespan import LifespanManager
from httpx import AsyncClient

from app.main import create_app
from tests.integration.conftest import ClientFactory, RegisterFn, make_settings

PASSWORD = "a-very-long-password"


async def test_register_creates_owned_workspace_and_session(
    client: AsyncClient, register: RegisterFn
) -> None:
    body = await register(client)
    assert body["principal_type"] == "user"
    assert body["user"]["email"] == "ada@example.com"
    assert body["workspaces"][0]["role"] == "owner"
    assert "pv_session" in client.cookies

    me = await client.get("/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["id"] == body["user"]["id"]


async def test_session_cookie_flags(client: AsyncClient) -> None:
    response = await client.post(
        "/v1/auth/register",
        json={"email": "c@example.com", "password": PASSWORD, "display_name": "C"},
    )
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie


async def test_duplicate_email_is_conflict(client: AsyncClient, register: RegisterFn) -> None:
    await register(client, email="Dup@Example.com")
    response = await client.post(
        "/v1/auth/register",
        json={"email": "dup@example.com", "password": PASSWORD, "display_name": "Again"},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "email_taken"


async def test_register_validation(client: AsyncClient) -> None:
    short = await client.post(
        "/v1/auth/register",
        json={"email": "a@example.com", "password": "short", "display_name": "A"},
    )
    assert short.status_code == 422
    extra = await client.post(
        "/v1/auth/register",
        json={"email": "a@example.com", "password": PASSWORD, "display_name": "A", "role": "owner"},
    )
    assert extra.status_code == 422


async def test_login_logout_flow(make_client: ClientFactory, register: RegisterFn) -> None:
    await register(make_client())
    client = make_client()

    bad = await client.post(
        "/v1/auth/login", json={"email": "ada@example.com", "password": "wrong"}
    )
    assert bad.status_code == 401
    unknown = await client.post(
        "/v1/auth/login", json={"email": "nobody@example.com", "password": "wrong"}
    )
    assert unknown.json()["detail"] == bad.json()["detail"]  # no account enumeration

    ok = await client.post(
        "/v1/auth/login", json={"email": "ADA@example.com", "password": PASSWORD}
    )
    assert ok.status_code == 200
    assert (await client.get("/v1/auth/me")).status_code == 200

    assert (await client.post("/v1/auth/logout")).status_code == 204
    assert (await client.get("/v1/auth/me")).status_code == 401


async def test_revoked_session_token_rejected(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    client = make_client()
    await register(client)
    token = client.cookies["pv_session"]
    await client.post("/v1/auth/logout")

    replay = make_client()
    replay.cookies.set("pv_session", token)
    assert (await replay.get("/v1/auth/me")).status_code == 401


async def test_unauthenticated_requests_rejected(client: AsyncClient) -> None:
    response = await client.get("/v1/auth/me")
    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


async def test_cross_origin_mutations_rejected(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    evil = make_client(origin="https://evil.example")
    response = await evil.post(
        "/v1/auth/register",
        json={"email": "x@example.com", "password": PASSWORD, "display_name": "X"},
    )
    assert response.status_code == 403

    client = make_client()
    await register(client)
    client.headers["origin"] = "https://evil.example"
    response = await client.patch("/v1/workspace", json={"name": "pwned"})
    assert response.status_code == 403
    assert response.json()["code"] == "origin_not_allowed"
    client.headers["origin"] = "http://localhost:3000"
    assert (await client.get("/v1/workspace")).json()["name"] != "pwned"


async def test_signup_disabled_still_allows_first_user(make_client: ClientFactory) -> None:
    app = create_app(make_settings(allow_signup=False))
    async with LifespanManager(app):
        payload = {"password": PASSWORD, "display_name": "U"}
        first = await make_client(app).post(
            "/v1/auth/register", json={"email": "first@example.com", **payload}
        )
        assert first.status_code == 201
        second = await make_client(app).post(
            "/v1/auth/register", json={"email": "second@example.com", **payload}
        )
        assert second.status_code == 403
        assert second.json()["code"] == "signup_disabled"


async def test_auth_rate_limit(client: AsyncClient) -> None:
    statuses = []
    for _ in range(11):
        response = await client.post(
            "/v1/auth/login", json={"email": "ada@example.com", "password": "wrong"}
        )
        statuses.append(response.status_code)
    assert statuses[:10] == [401] * 10
    assert statuses[10] == 429
    assert int(response.headers["retry-after"]) >= 1
