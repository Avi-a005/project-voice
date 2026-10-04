"""Step check: a short, focused model call that decides whether the caller has
already satisfied one of the current step's exits.

Small local models often keep chatting instead of calling an exit function, even
when the caller gave everything the step needs. Asking the same model a narrow
question ("which exit, which details?") in JSON is far more reliable (measured
with qwen3:4b: every probe case right once empty placeholder values are
discarded) at the cost of one extra call per turn (about 0.9 s on a shared
8 GB GPU). Workflows can turn it off and rely on exit functions alone.
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.providers.errors import ProviderError
from app.providers.interfaces import ChatMessage, ChatRequest, LLMProvider, TextDelta, Usage
from app.workflows.engine import WorkflowEngine, WorkflowState

MAX_TURNS = 8
EMPTY_VALUES = {"", "none", "null", "unknown", "n/a", "na", "not given", "not provided"}


@dataclass(frozen=True, slots=True)
class CheckResult:
    function: str | None
    details: dict[str, Any]
    duration_ms: int
    error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0


def _prompt(engine: WorkflowEngine, state: WorkflowState) -> str | None:
    step = engine.step(state)
    exits = engine.transitions(state)
    if step is None or not exits:
        return None
    lines = [
        "You check the progress of a phone conversation. Decide whether the caller has already "
        "satisfied one of the exits below. Reply with one JSON object only, no other text:",
        '{"exit": "<exit id or none>", "details": {<details the caller actually gave>}}',
        "",
        "Current step: " + (step.instructions or step.name),
        "Exits:",
    ]
    lines += ["- " + t.function + ": " + t.edge.label for t in exits]
    if step.extract:
        lines.append("Details:")
        lines += [
            "- "
            + f.name
            + " ("
            + f.type
            + (", required" if f.required else "")
            + "): "
            + (f.description or f.name)
            for f in step.extract
        ]
        lines.append("Choose an exit only when every required detail is known.")
    return "\n".join(lines)


def _clean(details: Any) -> dict[str, Any]:
    if not isinstance(details, dict):
        return {}
    return {
        str(k): v
        for k, v in details.items()
        if v is not None and not (isinstance(v, str) and v.strip().lower() in EMPTY_VALUES)
    }


def _parse(text: str) -> dict[str, Any] | None:
    try:
        start, end = text.index("{"), text.rindex("}") + 1
        value = json.loads(text[start:end])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


async def check_step(
    llm: LLMProvider,
    model: str,
    engine: WorkflowEngine,
    state: WorkflowState,
    turns: Sequence[tuple[str, str]],
) -> CheckResult:
    """`turns` are (role, text) pairs, oldest first, user/assistant only."""
    started = time.perf_counter()
    prompt = _prompt(engine, state)
    if prompt is None or not turns:
        return CheckResult(None, {}, 0)
    transcript = "\n".join(
        ("Caller: " if role == "user" else "Agent: ") + text
        for role, text in turns[-MAX_TURNS:]
        if text.strip()
    )
    request = ChatRequest(
        model=model,
        messages=[ChatMessage("system", prompt), ChatMessage("user", transcript)],
        temperature=0,
        max_tokens=150,
    )
    text = ""
    tokens = [0, 0]
    try:
        async for event in llm.stream_chat(request):
            if isinstance(event, TextDelta):
                text += event.text
            elif isinstance(event, Usage):
                tokens[0] += event.input_tokens or 0
                tokens[1] += event.output_tokens or 0
    except ProviderError as exc:
        return CheckResult(None, {}, _ms(started), "provider_" + exc.kind.value)
    answer = _parse(text)
    if answer is None:
        return CheckResult(None, {}, _ms(started), "unreadable answer")
    chosen = str(answer.get("exit") or "")
    valid = {t.function for t in engine.transitions(state)}
    return CheckResult(
        chosen if chosen in valid else None,
        _clean(answer.get("details")),
        _ms(started),
        input_tokens=tokens[0],
        output_tokens=tokens[1],
    )


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
