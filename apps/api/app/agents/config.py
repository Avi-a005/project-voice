"""Agent configuration (the editable draft and each published version's snapshot)."""

from __future__ import annotations

import re
import uuid
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.workflows.graph import Workflow

VARIABLE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
SECTION_MAX = 8000
BUILTIN_VARIABLES = ("current_date", "current_time", "timezone", "agent_name")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LLMSettings(_Strict):
    credential_id: uuid.UUID | None = None
    model: str | None = Field(default=None, max_length=200)
    temperature: float | None = Field(default=0.6, ge=0, le=2)
    # Spoken replies are short; a low cap also bounds latency and cost.
    max_tokens: int = Field(default=300, ge=16, le=4096)


class VoiceSettings(_Strict):
    """Text-to-speech used for previews and real-time voice."""

    credential_id: uuid.UUID | None = None
    voice_id: str | None = Field(default=None, max_length=200)
    model: str | None = Field(default=None, max_length=120)


class STTSettings(_Strict):
    """Speech-to-text for real-time voice."""

    credential_id: uuid.UUID | None = None
    model: str | None = Field(default=None, max_length=200)


class TurnSettings(_Strict):
    """Turn-taking for real-time voice."""

    # Silence (seconds) before the end-of-turn model (Smart Turn) decides whether
    # the user finished. 0.2 is pipecat's recommended value with Smart Turn;
    # raise it if callers who pause mid-sentence get cut off.
    stop_secs: float = Field(default=0.2, ge=0.2, le=2.0)
    # Let the user interrupt the agent by speaking over it.
    allow_interruptions: bool = True


class KnowledgeSettings(_Strict):
    """Knowledge bases the agent answers from."""

    base_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    # always: search with the caller's last message before every reply (reliable,
    # adds one embedding call). tool: the model calls search_knowledge when needed.
    mode: Literal["always", "tool"] = "always"
    top_k: int = Field(default=4, ge=1, le=10)
    # Only documents with one of these tags ([] = all documents).
    tags: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("base_ids")
    @classmethod
    def _unique(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        return list(dict.fromkeys(value))


class Instructions(_Strict):
    role: str = Field(default="", max_length=SECTION_MAX)
    goal: str = Field(default="", max_length=SECTION_MAX)
    personality: str = Field(default="", max_length=SECTION_MAX)
    flow: str = Field(default="", max_length=SECTION_MAX)
    knowledge: str = Field(default="", max_length=SECTION_MAX * 4)
    rules: str = Field(default="", max_length=SECTION_MAX)
    closing: str = Field(default="", max_length=SECTION_MAX)


class Variable(_Strict):
    name: str
    default: str = Field(default="", max_length=500)
    description: str = Field(default="", max_length=200)

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        if not VARIABLE_NAME.match(value):
            raise ValueError("use lowercase letters, digits and _ (start with a letter)")
        if value in BUILTIN_VARIABLES:
            raise ValueError(f"'{value}' is a built-in variable")
        return value


E164_NUMBER = re.compile(r"^\+[1-9]\d{6,14}$")


class PhoneSettings(_Strict):
    """Phone call behaviour (not used in browser voice or text chats)."""

    # Keys the caller presses reach the agent as "Keypad: 123" (# sends at once).
    keypad: bool = True
    # A person to hand the caller to: the model gets a transfer_call function.
    transfer_number: str | None = None
    transfer_message: str = Field(
        default="One moment please, I am transferring you to a colleague.", max_length=300
    )

    @field_validator("transfer_number")
    @classmethod
    def _e164(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        number = re.sub(r"[\s().-]", "", value)
        if not E164_NUMBER.match(number):
            raise ValueError("use international format, for example +14155550123")
        return number


class AgentConfig(_Strict):
    language: str = Field(default="en", min_length=2, max_length=16)
    timezone: str = Field(default="UTC", max_length=64)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    voice: VoiceSettings = Field(default_factory=VoiceSettings)
    stt: STTSettings = Field(default_factory=STTSettings)
    turn: TurnSettings = Field(default_factory=TurnSettings)
    # Store call audio (off by default for privacy).
    recording: bool = False
    instructions: Instructions = Field(default_factory=Instructions)
    first_message: str = Field(default="", max_length=1000)
    variables: list[Variable] = Field(default_factory=list, max_length=50)
    # Workspace tools (HTTP tools and MCP servers) the agent may call.
    tools: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    knowledge: KnowledgeSettings = Field(default_factory=KnowledgeSettings)
    # Optional conversation graph; when enabled it guides the agent step by step.
    workflow: Workflow = Field(default_factory=Workflow)
    phone: PhoneSettings = Field(default_factory=PhoneSettings)

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("unknown timezone (use an IANA name such as Asia/Kolkata)") from exc
        return value

    @field_validator("tools")
    @classmethod
    def _unique_tools(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        return list(dict.fromkeys(value))

    @field_validator("variables")
    @classmethod
    def _unique_names(cls, value: list[Variable]) -> list[Variable]:
        names = [v.name for v in value]
        if len(names) != len(set(names)):
            raise ValueError("variable names must be unique")
        return value
