import pytest
from pydantic import ValidationError

from app.tools.definitions import (
    HttpToolConfig,
    function_name,
    validate_headers,
    validate_schema,
    validate_tool_url,
)

ORDER_SCHEMA = {
    "type": "object",
    "properties": {"order_id": {"type": "string"}},
    "required": ["order_id"],
}


@pytest.mark.parametrize(
    "url",
    [
        "https://{host}.example.com/a",
        "https://api.example.com:{port}/a",
        "https://api.example.com/a?id={order_id}",
        "https://api.example.com/a#{order_id}",
        "{scheme}://api.example.com/a",
    ],
)
def test_placeholders_only_in_path(url: str) -> None:
    with pytest.raises(ValueError, match="only allowed in the URL path"):
        validate_tool_url(url, templated=True)


def test_url_rules() -> None:
    assert validate_tool_url("https://api.example.com/o/{id}?v=2", templated=True)
    with pytest.raises(ValueError, match="Only http and https"):
        validate_tool_url("file:///etc/{x}", templated=True)
    with pytest.raises(ValueError, match="credentials"):
        validate_tool_url("https://user:pw@api.example.com/a", templated=True)
    with pytest.raises(ValueError, match="cannot contain"):
        validate_tool_url("https://mcp.example.com/{x}", templated=False)
    with pytest.raises(ValueError, match="unbalanced"):
        validate_tool_url("https://api.example.com/{id", templated=True)


def test_placeholders_must_be_required_parameters() -> None:
    config = HttpToolConfig(
        url="https://api.example.com/orders/{order_id}", parameters=ORDER_SCHEMA
    )
    assert config.method == "GET"
    with pytest.raises(ValidationError, match="not a parameter"):
        HttpToolConfig(url="https://api.example.com/orders/{other}", parameters=ORDER_SCHEMA)
    optional = {"type": "object", "properties": {"order_id": {"type": "string"}}}
    with pytest.raises(ValidationError, match="must be a required parameter"):
        HttpToolConfig(url="https://api.example.com/orders/{order_id}", parameters=optional)


def test_schema_validation() -> None:
    assert validate_schema(ORDER_SCHEMA) == ORDER_SCHEMA
    with pytest.raises(ValueError, match="object"):
        validate_schema({"type": "string"})
    with pytest.raises(ValueError, match="invalid JSON Schema"):
        validate_schema({"type": "object", "properties": {"a": {"type": "nope"}}})
    with pytest.raises(ValueError, match="parameter names"):
        validate_schema({"type": "object", "properties": {"bad name": {"type": "string"}}})


def test_headers_cannot_override_platform_headers() -> None:
    assert validate_headers({"X-Api-Version": "2"}) == {"X-Api-Version": "2"}
    for name in ("Host", "Content-Length", "Cookie", "Transfer-Encoding"):
        with pytest.raises(ValueError, match="managed by the platform"):
            validate_headers({name: "x"})
    with pytest.raises(ValueError, match="invalid value"):
        validate_headers({"X-Test": "a\r\nInjected: yes"})
    with pytest.raises(ValueError, match="duplicate"):
        validate_headers({"X-A": "1", "x-a": "2"})


def test_function_names_are_namespaced_and_bounded() -> None:
    assert function_name("lookup_order") == "lookup_order"
    assert function_name("crm", "get.contact") == "crm__get_contact"
    long_a = function_name("crm", "a" * 80)
    long_b = function_name("crm", "a" * 79 + "b")
    assert len(long_a) == 64
    assert len(long_b) == 64
    assert long_a != long_b
