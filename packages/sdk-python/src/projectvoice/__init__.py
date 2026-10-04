"""Python SDK for the Project Voice API.

from projectvoice import ProjectVoice

pv = ProjectVoice(api_key="pv_...", base_url="https://voice.example.com/api")
for agent in pv.list_agents():
    print(agent["name"])
"""

from projectvoice._client import AsyncProjectVoice, ProjectVoice
from projectvoice._core import StreamEvent
from projectvoice._errors import (
    APIConnectionError,
    APIError,
    AuthenticationError,
    BadRequestError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ProjectVoiceError,
    RateLimitError,
    ServerError,
    ValidationError,
)
from projectvoice._version import __version__
from projectvoice.webhooks import WebhookVerificationError, construct_event

__all__ = [
    "APIConnectionError",
    "APIError",
    "AsyncProjectVoice",
    "AuthenticationError",
    "BadRequestError",
    "ConflictError",
    "NotFoundError",
    "PermissionDeniedError",
    "ProjectVoice",
    "ProjectVoiceError",
    "RateLimitError",
    "ServerError",
    "StreamEvent",
    "ValidationError",
    "WebhookVerificationError",
    "__version__",
    "construct_event",
]
