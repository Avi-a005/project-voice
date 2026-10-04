import httpx
import pytest

from app.core.egress import EgressError
from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.http import ProviderHttp, iter_sse
from tests.unit.providers.helpers import make_http


@pytest.mark.parametrize(
    ("status", "body", "kind", "message"),
    [
        (
            401,
            {"error": {"message": "Incorrect API key"}},
            ProviderErrorKind.AUTH,
            "Incorrect API key",
        ),
        (
            403,
            {"detail": {"message": "missing_permissions"}},
            ProviderErrorKind.AUTH,
            "missing_permissions",
        ),
        (429, {"message": "slow down"}, ProviderErrorKind.RATE_LIMITED, "slow down"),
        (404, {"error": "model not found"}, ProviderErrorKind.INVALID_REQUEST, "model not found"),
        (503, {"err_msg": "busy"}, ProviderErrorKind.UNAVAILABLE, "busy"),
    ],
)
async def test_error_mapping(
    status: int, body: object, kind: ProviderErrorKind, message: str
) -> None:
    http, _ = make_http(lambda r: httpx.Response(status, json=body))
    with pytest.raises(ProviderError) as info:
        await http.request("GET", "https://api.example.com/x")
    assert info.value.kind is kind
    assert info.value.message == message
    assert info.value.status == status


async def test_redirects_are_not_followed() -> None:
    http, rec = make_http(
        lambda r: httpx.Response(302, headers={"location": "http://169.254.169.254/"})
    )
    with pytest.raises(ProviderError) as info:
        await http.request("GET", "https://api.example.com/x")
    assert info.value.kind is ProviderErrorKind.PROTOCOL
    assert len(rec.requests) == 1


async def test_transport_errors_are_mapped() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    http, _ = make_http(boom)
    with pytest.raises(ProviderError) as info:
        await http.request("GET", "https://api.example.com/x")
    assert info.value.kind is ProviderErrorKind.TIMEOUT


async def test_guard_blocks_before_any_request() -> None:
    async def deny(url: str) -> None:
        raise EgressError("Destination address is not allowed")

    calls: list[httpx.Request] = []
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(200))
    )
    http = ProviderHttp(client, deny)
    with pytest.raises(ProviderError) as info:
        await http.request("GET", "http://169.254.169.254/")
    assert info.value.kind is ProviderErrorKind.BLOCKED
    assert calls == []


async def test_sse_parser_handles_comments_multiline_and_events() -> None:
    body = b': keepalive\nevent: a\ndata: line1\ndata: line2\n\ndata: {"x":1}\n\ndata: tail'
    http, _ = make_http(lambda r: httpx.Response(200, content=body))
    async with http.stream("GET", "https://api.example.com/s") as response:
        events = [e async for e in iter_sse(response)]
    assert events == [("a", "line1\nline2"), (None, '{"x":1}'), (None, "tail")]
