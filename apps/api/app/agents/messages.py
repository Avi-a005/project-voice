"""Shapes conversation history for the model, the same way for text and voice.

* The greeting stays a real assistant turn. Models follow instructions (and
  workflow steps) much more reliably when they can see they already greeted;
  measured with a local 4B model, a greeting folded into the system prompt made
  it skip workflow step exits entirely.
* A short user placeholder comes first when the conversation starts with the
  agent, because several providers require the first message to be a user one.
* Consecutive messages of the same role are merged. A caller who pauses mid
  sentence produces two user turns (the reply to the first is cut off), and
  models handle one combined turn far better.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

from app.providers.interfaces import ChatMessage

OPENING_TEXT = "(The conversation started.)"
OPENING_CALL = "(The call connected.)"


def conversation_messages(
    system_prompt: str, turns: Iterable[tuple[str, str]], opening: str = OPENING_TEXT
) -> list[ChatMessage]:
    messages = [ChatMessage("system", system_prompt)]
    for raw_role, content in turns:
        role: Literal["user", "assistant"] = "user" if raw_role == "user" else "assistant"
        if len(messages) == 1 and role == "assistant":
            messages.append(ChatMessage("user", opening))
        last = messages[-1]
        if len(messages) > 1 and last.role == role and not last.tool_calls:
            messages[-1] = ChatMessage(role, (last.content + " " + content).strip())
        else:
            messages.append(ChatMessage(role, content))
    return messages


def merge_consecutive(messages: list[dict[str, object]]) -> list[dict[str, object]]:
    """The same merge for pipecat context messages (plain-text user turns only)."""
    merged: list[dict[str, object]] = []
    for message in messages:
        previous = merged[-1] if merged else None
        if (
            previous is not None
            and message.get("role") == "user"
            and previous.get("role") == "user"
            and isinstance(message.get("content"), str)
            and isinstance(previous.get("content"), str)
        ):
            merged[-1] = {
                **previous,
                "content": str(previous["content"]) + " " + str(message["content"]),
            }
        else:
            merged.append(message)
    return merged
