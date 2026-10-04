"""Compiles an agent configuration into the system prompt the model receives.

Layout (fixed for the whole conversation, so providers can reuse the prompt
cache across turns):

1. Platform voice-style rules (always first; written for spoken output).
2. The agent's instruction sections, in a fixed order, with variables filled in.
3. A short "Conversation context" block with date, time and language.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.agents.config import BUILTIN_VARIABLES, AgentConfig

PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z][a-zA-Z0-9_]*)\s*\}\}")

VOICE_STYLE = """You are a voice assistant. Everything you write is converted to speech, so:
- Speak naturally in short sentences. Keep most replies to one to three sentences.
- Begin every reply with a short first sentence of a few words (spoken while the rest is prepared).
- Never use markdown, bullet points, numbered lists, headings, emojis or URLs.
- Ask one question at a time and wait for the answer.
- Say numbers, dates, times and prices the way people say them out loud.
- When you collect details such as names, phone numbers or dates, repeat them back to confirm.
- If you do not know something, say so and offer an alternative. Never invent facts.
- Follow the instructions below. If a request falls outside them, politely decline."""

TOOL_STYLE = """## Using tools
- You can call tools to look up or change information. Use them only when they help.
- Before calling a tool, say in a few words what you are doing (One moment, let me check).
- Never read raw tool output aloud. Say only what matters, in plain words.
- Never invent tool results. If a tool fails, say so briefly and offer another way to help.
- If a tool says it needs the caller's agreement, say what you will do and wait for a clear yes."""

SECTIONS: tuple[tuple[str, str], ...] = (
    ("role", "Role"),
    ("goal", "Goal"),
    ("personality", "Personality and tone"),
    ("flow", "Conversation flow"),
    ("knowledge", "Knowledge"),
    ("rules", "Rules and boundaries"),
    ("closing", "Ending the conversation"),
)

LANGUAGE_NAMES = {
    "en": "English", "hi": "Hindi", "bn": "Bengali", "es": "Spanish", "fr": "French",
    "de": "German", "pt": "Portuguese", "it": "Italian", "ja": "Japanese", "zh": "Chinese",
    "ar": "Arabic", "ta": "Tamil", "te": "Telugu", "mr": "Marathi", "ur": "Urdu",
}  # fmt: skip

LONG_PROMPT_WORDS = 3000


@dataclass(frozen=True, slots=True)
class CompiledPrompt:
    system_prompt: str
    first_message: str
    variables: dict[str, str]
    undefined_variables: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def language_name(code: str) -> str:
    return LANGUAGE_NAMES.get(code.split("-")[0].lower(), code)


def resolve_variables(
    config: AgentConfig, *, agent_name: str, overrides: dict[str, str], now: datetime
) -> dict[str, str]:
    try:
        local = now.astimezone(ZoneInfo(config.timezone))
    except (ZoneInfoNotFoundError, ValueError):
        local = now
    values = {
        "current_date": f"{local:%A}, {local.day} {local:%B %Y}",
        "current_time": f"{local:%H:%M}",
        "timezone": config.timezone,
        "agent_name": agent_name,
    }
    for variable in config.variables:
        values[variable.name] = overrides.get(variable.name, variable.default)
    return values


def _fill(text: str, values: dict[str, str], undefined: set[str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in values:
            return values[name]
        undefined.add(name)
        return ""

    return PLACEHOLDER.sub(replace, text)


def compile_prompt(
    config: AgentConfig,
    *,
    agent_name: str,
    now: datetime,
    overrides: dict[str, str] | None = None,
) -> CompiledPrompt:
    values = resolve_variables(config, agent_name=agent_name, overrides=overrides or {}, now=now)
    undefined: set[str] = set()

    parts = [VOICE_STYLE]
    for key, title in SECTIONS:
        body = getattr(config.instructions, key).strip()
        if body:
            parts.append(f"## {title}\n{_fill(body, values, undefined)}")
    if config.tools:
        parts.append(TOOL_STYLE)
    context = [
        "## Conversation context",
        f"- Today is {values['current_date']}; "
        f"the time is {values['current_time']} ({config.timezone}).",
        f"- Your name is {agent_name}.",
    ]
    if config.language.split("-")[0].lower() != "en":
        context.append(f"- Always reply in {language_name(config.language)}.")
    parts.append("\n".join(context))
    system_prompt = "\n\n".join(parts)
    first_message = _fill(config.first_message, values, undefined).strip()

    warnings: list[str] = []
    if not config.instructions.role.strip() and not config.instructions.goal.strip():
        warnings.append("Add a role or goal so the agent knows what it is for.")
    if len(system_prompt.split()) > LONG_PROMPT_WORDS:
        warnings.append(
            "The instructions are long; local models answer more slowly with long prompts."
        )
    custom = {v.name for v in config.variables}
    return CompiledPrompt(
        system_prompt=system_prompt,
        first_message=first_message,
        variables={k: v for k, v in values.items() if k in custom or k in BUILTIN_VARIABLES},
        undefined_variables=sorted(undefined),
        warnings=warnings,
    )
