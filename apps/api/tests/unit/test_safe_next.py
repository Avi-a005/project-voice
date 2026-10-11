import pytest

from app.services.sso import safe_next


@pytest.mark.parametrize("path", ["/", "/agents", "/agents/123?tab=tools", "/settings/members#x"])
def test_same_site_paths_are_kept(path: str) -> None:
    assert safe_next(path) == path


@pytest.mark.parametrize(
    "path",
    [
        None,
        "",
        "agents",
        "https://evil.example",
        "//evil.example",
        "/\\evil.example",
        "/\t/evil.example",
        "/\n/evil.example",
        "/\r\n/evil.example",
        "/\x00/evil.example",
        "/\x7f/evil.example",
    ],
)
def test_other_sites_and_control_characters_are_refused(path: str | None) -> None:
    assert safe_next(path) == "/"


def test_long_paths_are_cut() -> None:
    assert len(safe_next("/" + "a" * 2000)) == 500
