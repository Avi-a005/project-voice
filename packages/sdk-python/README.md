# project-voice-sdk (Python)

Python client for the Project Voice API: agents, conversations (including
streamed replies), phone numbers and calls, campaigns, knowledge bases, tools,
analytics and webhooks. Every API operation is a method, generated from the
API's OpenAPI schema, with typed request and response dictionaries.

```bash
pip install ./packages/sdk-python      # from this repository
```

## Quick start

```python
from projectvoice import ProjectVoice

pv = ProjectVoice(
    api_key="pv_live_...",  # or PROJECT_VOICE_API_KEY
    base_url="https://voice.example.com/api",  # or PROJECT_VOICE_BASE_URL
)

agents = pv.list_agents()
conversation = pv.start_conversation(agents[0]["id"], {"variables": {"business_name": "Glow"}})

for event in pv.send_message(conversation["id"], {"content": "Are you open on Saturday?"}):
    if event.event == "delta":
        print(event.data["text"], end="", flush=True)
```

Async: `AsyncProjectVoice` has the same methods (`await pv.list_agents()`,
`async for event in pv.send_message(...)`).

## Phone calls

```python
call = pv.place_call(
    {
        "agent_id": agent_id,
        "phone_number_id": number_id,
        "to": "+14155550123",
        "variables": {"customer_name": "Ravi"},
    }
)
```

`place_call` and `start_conversation` always send an `Idempotency-Key` (pass
`idempotency_key=` to choose it), so the SDK can retry them after a network
error without placing a second call.

## Errors and retries

API errors raise `APIError` subclasses with the server's problem details:
`AuthenticationError` (401), `PermissionDeniedError` (403), `NotFoundError`
(404), `ConflictError` (409), `ValidationError` (422), `RateLimitError` (429,
with `retry_after`), `ServerError` (5xx). Network failures raise
`APIConnectionError`.

Requests are retried up to `max_retries` times (default 2) on network errors,
408, 429 and 5xx, with exponential backoff that honours `Retry-After`. Only
safe requests are retried: GET, PUT, PATCH, DELETE, and POSTs that carry an
idempotency key.

## Webhooks

```python
from projectvoice import WebhookVerificationError, construct_event


def handle(request):
    try:
        event = construct_event(request.body, request.headers, secret="whsec_...")
    except WebhookVerificationError:
        return 400
    if event["type"] == "call.ended":
        print(event["data"]["status"], event["data"]["duration_seconds"])
    return 200
```

Use the raw body. Deliveries are retried for about a day, so handle each
event id once.

## Development

```bash
uv sync
uv run pytest
uv run mypy
python ../../scripts/generate_sdks.py   # after API changes (regenerates _models.py and _operations.py)
```
