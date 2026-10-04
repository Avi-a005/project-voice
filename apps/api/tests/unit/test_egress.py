import ipaddress

import pytest

from app.core.egress import EgressError, EgressPolicy, check_url, classify, parse_destination

OPEN = EgressPolicy(allow_private=True)
STRICT = EgressPolicy(allow_private=False)


def resolver_for(*addresses: str):  # type: ignore[no-untyped-def]
    async def resolve(host: str, port: int) -> list[str]:
        return list(addresses)

    return resolve


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("8.8.8.8", "public"),
        ("10.0.0.5", "private"),
        ("192.168.1.10", "private"),
        ("127.0.0.1", "private"),
        ("100.64.1.1", "private"),
        ("169.254.169.254", "blocked"),
        ("169.254.10.10", "blocked"),
        ("100.100.100.200", "blocked"),
        ("0.0.0.0", "blocked"),  # noqa: S104 - classifier input, not a bind address
        ("224.0.0.1", "blocked"),
        ("::ffff:169.254.169.254", "blocked"),
        ("fd00:ec2::254", "blocked"),
        ("::1", "private"),
        ("2606:4700::1111", "public"),
    ],
)
def test_classify(address: str, expected: str) -> None:
    assert classify(ipaddress.ip_address(address)) == expected


@pytest.mark.parametrize(
    "url", ["ftp://x.example", "file:///etc/passwd", "https://user:pw@x.example", "https://", "x"]
)
def test_static_rejections(url: str) -> None:
    with pytest.raises(EgressError):
        parse_destination(url)


async def test_public_https_allowed() -> None:
    dest = await check_url("https://api.example.com/v1", STRICT, resolver_for("93.184.216.34"))
    assert (dest.host, dest.port) == ("api.example.com", 443)


async def test_public_plain_http_rejected() -> None:
    with pytest.raises(EgressError, match="Plain http"):
        await check_url("http://api.example.com", OPEN, resolver_for("93.184.216.34"))


async def test_private_requires_policy() -> None:
    with pytest.raises(EgressError, match="Private network"):
        await check_url("http://ollama:11434/v1", STRICT, resolver_for("172.18.0.4"))
    dest = await check_url("http://ollama:11434/v1", OPEN, resolver_for("172.18.0.4"))
    assert dest.port == 11434


async def test_metadata_blocked_even_when_private_allowed() -> None:
    with pytest.raises(EgressError, match="not allowed"):
        await check_url("http://169.254.169.254/latest/meta-data", OPEN)
    with pytest.raises(EgressError, match="not allowed"):
        await check_url("https://evil.example", OPEN, resolver_for("8.8.8.8", "169.254.169.254"))


async def test_unresolvable_host() -> None:
    async def failing(host: str, port: int) -> list[str]:
        raise OSError("nxdomain")

    with pytest.raises(EgressError, match="resolve"):
        await check_url("https://nope.invalid", STRICT, failing)
