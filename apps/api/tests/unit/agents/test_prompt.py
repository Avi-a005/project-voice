from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.agents.config import AgentConfig, Instructions, Variable
from app.agents.messages import merge_consecutive
from app.agents.prompt import VOICE_STYLE, compile_prompt
from app.agents.templates import TEMPLATES
from app.models import ConversationMessage
from app.services.conversations import build_messages

NOW = datetime(2026, 10, 3, 4, 30, tzinfo=UTC)


def test_voice_style_first_then_sections_in_order_and_empty_skipped() -> None:
    config = AgentConfig(instructions=Instructions(rules="R", role="Ro", goal="G"))
    prompt = compile_prompt(config, agent_name="Ava", now=NOW).system_prompt
    assert prompt.startswith(VOICE_STYLE)
    assert prompt.index("## Role") < prompt.index("## Goal") < prompt.index("## Rules")
    assert "## Knowledge" not in prompt
    assert prompt.rstrip().endswith("- Your name is Ava.")


def test_variables_defaults_overrides_and_builtins() -> None:
    config = AgentConfig(
        variables=[Variable(name="business_name", default="Acme")],
        instructions=Instructions(role="You work at {{business_name}}. Today: {{ current_date }}."),
        first_message="Hi from {{business_name}}, I am {{agent_name}}.",
    )
    default = compile_prompt(config, agent_name="Ava", now=NOW)
    assert "You work at Acme. Today: Saturday, 3 October 2026." in default.system_prompt
    assert default.first_message == "Hi from Acme, I am Ava."
    custom = compile_prompt(config, agent_name="Ava", now=NOW, overrides={"business_name": "Zed"})
    assert custom.first_message == "Hi from Zed, I am Ava."
    assert custom.variables["business_name"] == "Zed"


def test_undefined_variables_are_reported_and_removed() -> None:
    config = AgentConfig(instructions=Instructions(role="Hello {{customer}} and {{other}}"))
    result = compile_prompt(config, agent_name="Ava", now=NOW)
    assert result.undefined_variables == ["customer", "other"]
    assert "{{" not in result.system_prompt


def test_timezone_and_language() -> None:
    config = AgentConfig(timezone="Asia/Kolkata", language="hi")
    prompt = compile_prompt(config, agent_name="Ava", now=NOW).system_prompt
    assert "the time is 10:00 (Asia/Kolkata)" in prompt
    assert "Always reply in Hindi." in prompt


def test_warnings() -> None:
    result = compile_prompt(AgentConfig(), agent_name="Ava", now=NOW)
    assert any("role or goal" in w for w in result.warnings)


@pytest.mark.parametrize(
    "bad",
    [
        {"variables": [{"name": "Bad Name"}]},
        {"variables": [{"name": "current_date"}]},
        {"variables": [{"name": "a"}, {"name": "a"}]},
        {"timezone": "Mars/Base"},
        {"llm": {"max_tokens": 5}},
        {"unknown_field": 1},
    ],
)
def test_invalid_configs(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        AgentConfig.model_validate(bad)


@pytest.mark.parametrize("slug", sorted(TEMPLATES))
def test_templates_compile_cleanly(slug: str) -> None:
    result = compile_prompt(TEMPLATES[slug].config, agent_name="Ava", now=NOW)
    assert result.undefined_variables == []
    assert result.warnings == []
    assert result.first_message
    assert "{{" not in result.system_prompt + result.first_message


def _msg(role: str, content: str) -> ConversationMessage:
    return ConversationMessage(role=role, content=content)


def test_greeting_stays_a_turn_after_an_opening_placeholder() -> None:
    messages = build_messages(
        "SYSTEM", [_msg("assistant", "Hello!"), _msg("user", "Hi"), _msg("assistant", "Yes?")]
    )
    assert [(m.role, m.content) for m in messages] == [
        ("system", "SYSTEM"),
        ("user", "(The conversation started.)"),
        ("assistant", "Hello!"),
        ("user", "Hi"),
        ("assistant", "Yes?"),
    ]


def test_consecutive_turns_are_merged() -> None:
    messages = build_messages(
        "SYSTEM", [_msg("user", "My name is Ava."), _msg("user", "I am calling about billing.")]
    )
    assert [(m.role, m.content) for m in messages] == [
        ("system", "SYSTEM"),
        ("user", "My name is Ava. I am calling about billing."),
    ]


def test_pipecat_context_merge_keeps_other_messages() -> None:
    messages: list[dict[str, object]] = [
        {"role": "system", "content": "S"},
        {"role": "user", "content": "(The call connected.)"},
        {"role": "assistant", "content": "Hi!"},
        {"role": "user", "content": "Hi. My name is Ava."},
        {"role": "user", "content": "and I am calling about billing."},
        {"role": "user", "content": [{"type": "text", "text": "rich"}]},
    ]
    merged = merge_consecutive(messages)
    assert [m["role"] for m in merged] == ["system", "user", "assistant", "user", "user"]
    assert merged[3]["content"] == "Hi. My name is Ava. and I am calling about billing."


def test_reference_passages_replace_earlier_ones() -> None:
    from app.knowledge.runtime import REFERENCE_MARKER, strip_reference, with_reference

    first = with_reference("Are you open?", REFERENCE_MARKER + "old passages")
    assert first.startswith("Are you open?")
    assert strip_reference(first) == "Are you open?"
    second = with_reference(first, REFERENCE_MARKER + "new passages")
    assert "old passages" not in second
    assert second.endswith("new passages")
