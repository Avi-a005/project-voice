from httpx import AsyncClient


async def test_liveness(client: AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_readiness_checks_dependencies(client: AsyncClient) -> None:
    response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json()["checks"] == {"database": "ok", "redis": "ok"}


async def test_problem_json_and_request_id(client: AsyncClient) -> None:
    response = await client.get("/v1/does-not-exist", headers={"x-request-id": "trace-12345678"})
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.headers["x-request-id"] == "trace-12345678"
    assert response.json()["request_id"] == "trace-12345678"


async def test_security_headers(client: AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"


async def test_untrusted_host_rejected(client: AsyncClient) -> None:
    response = await client.get("/healthz", headers={"host": "evil.example"})
    assert response.status_code == 400


async def test_oversized_body_rejected(client: AsyncClient) -> None:
    response = await client.post("/v1/auth/login", content=b"x" * 2_000_000)
    assert response.status_code == 413
