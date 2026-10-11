# Telephony: phone numbers, calls and campaigns

Agents can answer phone numbers and call people, with the same voice pipeline
as browser calls (speech-to-text, model, tools, knowledge, workflows,
recording, per-turn latency). Three phone providers are supported:

| Provider | Incoming calls | Outbound calls | Audio on the media stream | Webhook verification |
|---|---|---|---|---|
| Twilio | Number's Voice URL returns TwiML `<Connect><Stream>` | REST `Calls.json` | 8 kHz mu-law, base64 JSON | `X-Twilio-Signature` (HMAC-SHA1 with the auth token) |
| Telnyx | Call Control app webhook; answered through the API with streaming | REST `/v2/calls` with `stream_url` | 8 kHz PCMU (RTP mode) | Ed25519 signature with the account public key, 5 minute window |
| Vonage | Application answer URL returns an NCCO `connect` to a WebSocket | REST `/v1/calls` (RS256 JWT) | 16 kHz linear PCM, 20 ms binary frames | Signed webhooks: HS256 JWT with the signature secret plus a SHA-256 hash of the body |

During calls the agent can read keypad presses, hand the caller to a person, and (in
campaigns) recognise answering machines; every call shows its cost. See
[During a call](#during-a-call).

Not built yet: a direct SIP trunk or self-hosted PBX connection (Asterisk, FreeSWITCH).
Calls go through one of the three providers above.

## How a call flows

```
Caller ──PSTN──> Provider ──webhook (signed)──> /v1/telephony/accounts/{account}/inbound
                    │                             │ verify signature, find the number's agent,
                    │                             │ check the agent can talk, create the call,
                    │<── TwiML / NCCO / API answer ┘ issue a single-use media token
                    │
                    └──WebSocket──> /v1/telephony/media/{token}
                                     │ provider handshake (stream id, call id)
                                     │ conversation starts, voice pipeline runs:
                                     │ phone audio -> 16 kHz -> VAD/turns -> STT -> model -> TTS
                                     │ -> provider codec (mu-law 8 kHz or PCM 16 kHz)
Status events ──webhook (signed)──> /v1/telephony/.../events  (ringing, answered, completed, busy...)
```

Outbound calls (single calls and campaigns) go the other way: the platform asks
the provider to dial with `/v1/telephony/calls/{call}/answer` and
`/v1/telephony/calls/{call}/events` as the call's webhooks (Telnyx gets the
media URL directly). When the agent ends the call (a workflow End node or the
time limit) the platform hangs up through the provider API; when the caller
hangs up, the stream closes and the call is marked completed.

Every phone call is a conversation with channel `phone`, so transcripts,
recordings, tool traces and turn latency appear like any voice conversation.
The agent's variables `caller_number` (incoming) and `phone_number` (outbound)
are filled automatically when the agent declares them; campaign contacts can
carry more variables.

## Setup

### 1. A public HTTPS address

Phone providers must reach the platform from the internet. The API tells you
whether they can: the Phone page shows a warning when they cannot.

* On a server: set `DOMAIN` in `.env`; webhooks use `https://DOMAIN/api`.
* On your PC: use a tunnel and tell the platform its address:

  ```bash
  # Cloudflare quick tunnel to the local HTTPS stack (keeps the Host header
  # the proxy expects).
  cloudflared tunnel --url https://localhost --no-tls-verify --http-host-header localhost
  # .env
  TELEPHONY_PUBLIC_URL=https://<random-name>.trycloudflare.com/api
  ```

  Restart the stack after changing `.env` (`docker compose up -d`). In
  development (`pnpm dev`) point the tunnel at `http://localhost:3000` instead.

`TELEPHONY_PUBLIC_URL` defaults to `PUBLIC_URL + /api` (or the dashboard URL).
Signatures are checked against this URL, so it must be exactly the address
the provider calls.

### 2. Connect a phone account (Providers page)

| Provider | Fields | Where to find them |
|---|---|---|
| Twilio | Account SID, Auth token | Twilio Console home |
| Telnyx | API key, Call Control application ID, Webhook public key | Create a Call Control application (Voice > Programmable Voice); public key under Keys & Credentials |
| Vonage | Application ID, Private key (PEM), Signature secret | Create a Voice application; enable signed webhooks in the account settings |

**Save and test** checks the credentials against the provider API.

### 3. Add a number (Phone page)

**Add number** lists the numbers on the account (Twilio and Telnyx) or takes
one you type in E.164 format (`+14155550123`). Choose the agent that answers.

**Connect** points the provider at the platform:

* Twilio: sets the number's Voice URL and status callback.
* Telnyx: sets the Call Control application's webhook URL and assigns the
  number to the application.
* Vonage: cannot be set from here. Copy the URLs from **Webhook URLs** into the
  Vonage application (answer URL = incoming calls, method POST; event URL =
  call status, method POST).

### 4. Call

* **Call a number** on the Phone page: the agent calls one person. Variables
  (`name=value` lines) fill the agent's variables for that call.
* **Campaigns**: create one (agent, caller number, calls at once, tries per
  person, retry delay, calling hours and time zone), add contacts as CSV, and
  start it.

## Campaigns

```csv
phone,name,customer_name,plan
+14155550123,Ravi,Ravi Kumar,gold
```

* `phone` is required (E.164); `name` is optional; any other column becomes a
  variable for the agent (columns the agent does not declare are ignored).
  Duplicates are skipped and invalid rows reported.
* The dialer runs in every API process and checks running campaigns every two
  seconds. Contacts are claimed with `FOR UPDATE SKIP LOCKED`, so several API
  replicas never call the same contact twice.
* Calls start only inside the calling hours (start = end means any time),
  never more than **Calls at once**, and never more than the workspace's free
  voice lines (`VOICE_SESSIONS_PER_WORKSPACE`, shared with browser voice).
* Busy, unanswered and failed calls are retried after the retry delay until
  **Tries per person** is used up. Answered calls count as reached (a machine counts
  as not reached when the campaign hangs up on machines; see
  [Answering machines](#answering-machines-campaigns)).
* If the agent cannot take calls (for example a provider was removed) or the
  phone account is gone, the campaign pauses itself and shows why.
* A call that never reports a status (webhooks unreachable) is marked failed
  after 3 minutes so a campaign cannot stall.

## During a call

Set these on the agent's **Model and voice** tab, under **Phone calls**. They only apply to
phone calls, not to browser voice or text chats.

### Keypad (DTMF)

On by default. Keys the caller presses reach the agent as a message such as `Keypad: 4711#`.
Digits pressed close together are collected; the message is sent after 2 seconds without a
key, or at once when the caller presses `#`. The agent's instructions say what the digits are
for, for example: "Ask for the order number; callers may type it on the keypad."

### Transfer to a person

Enter a **transfer number** (international format, for example `+14155550123`). The agent
then gets a `transfer_call` function and is told to use it when the caller asks for a person
or it cannot help. The agent says the **transfer message** ("One moment please, I am
transferring you to a colleague."), and once it has been spoken (at most 12 seconds) the
provider moves the call to the number; the agent leaves the call.

If the provider refuses the transfer (for example a trial account that may only call verified
numbers), the agent says "I am sorry, I could not transfer the call" and the conversation
continues. Transferred calls show **Transferred** and the number in the calls table.

### Answering machines (campaigns)

Each campaign chooses what happens when a machine or voicemail answers:

| Choice | What happens | Contact result |
|---|---|---|
| Let the agent talk (default) | No detection; the agent talks as usual | as usual |
| Hang up and try again later | The call ends; the contact is called again after the retry delay while tries are left | `voicemail` |
| Leave a message | The provider's voice reads your message after the beep, then hangs up | `voicemail_left` |

Detection is done by the provider (Twilio `AsyncAmd`, Telnyx answering machine detection,
Vonage advanced machine detection). It takes a few seconds, is not perfect, and some providers
charge for it; it is only requested when the campaign uses one of the last two choices. The
calls table shows **Machine** for calls a machine answered.

### Cost per call

The calls table and `GET /v1/calls` show each call's cost: the priced usage of its
conversation (phone minutes, speech-to-text, model tokens, text-to-speech), using the prices
you set per provider (see [observability.md](observability.md)). Calls without priced usage
show no cost.

## Security

* Webhooks are public URLs, so each one is verified with the provider's
  signature for the account in the URL before anything else happens. A wrong,
  missing, stale (Telnyx, Vonage) or tampered signature gets 403. The account
  id and call id in the URL decide whose data a webhook may touch, and an
  event for a different call id than the call's own is refused.
* Media streams need a random single-use token (valid 3 minutes) that the
  platform only hands out inside a verified webhook reply or a dial request.
  Only a keyed digest of it is stored. Browser pages cannot open media streams
  (an `Origin` header that is not the dashboard is rejected).
* Phone credentials live in the encrypted provider vault like all other keys.
* Calls count against the workspace voice line limit, and the per-call time
  limit (`VOICE_MAX_SESSION_MINUTES`) applies; at the limit the platform hangs up.
* Placing calls requires the member role; numbers and campaigns require admin.
  Calls, numbers and campaign changes are written to the audit log.

## Testing without a phone provider account

* `apps/api/tests/integration/test_telephony.py` signs webhooks exactly like
  Twilio, Telnyx and Vonage and fakes their REST APIs.
* `apps/api/tests/live/twilio_call.py` plays Twilio against a running API: it
  sends a signed incoming-call webhook, opens the media stream from the TwiML
  and streams caller speech (made by Kokoro) as 8 kHz mu-law in real time,
  then prints the conversation and the latency on the phone line:

  ```bash
  # API with a public URL setting (any https URL works for this test)
  TELEPHONY_PUBLIC_URL=https://voice.example.com/api uv run uvicorn app.main:app
  uv run python -m tests.live.twilio_call
  ```

  Measured on the development machine (Ollama `qwen3:4b-instruct`, Whisper
  base.en on the GPU, Kokoro on the CPU), warm models: 1.4-1.7 s from the end
  of the caller's sentence to the first agent audio on the line, the same as
  browser voice. The first call after starting Ollama took 6-10 s while the
  models loaded.

## API

| Method and path | Role | Purpose |
|---|---|---|
| `GET /v1/telephony/setup` | viewer | The public URL providers must reach, and whether it looks reachable |
| `GET/POST /v1/phone-numbers`, `GET/PATCH/DELETE /v1/phone-numbers/{id}` | viewer / admin | Numbers and the agent that answers each |
| `POST /v1/phone-numbers/{id}/connect` | admin | Configure the provider's incoming-call webhook |
| `GET /v1/credentials/{id}/phone-numbers` | admin | Numbers on a phone account (import) |
| `GET /v1/calls`, `GET /v1/calls/{id}` | viewer | Calls, newest first (filter by `agent_id`, `campaign_id`) |
| `POST /v1/calls` | member | Call a number with an agent |
| `POST /v1/calls/{id}/hangup` | member | End a call |
| `GET/POST /v1/campaigns`, `GET/PATCH/DELETE /v1/campaigns/{id}` | viewer / admin | Campaigns |
| `POST /v1/campaigns/{id}/start`, `/pause`, `/cancel` | admin | Run control |
| `GET/POST /v1/campaigns/{id}/contacts` | viewer / admin | Contacts (JSON list or CSV) |

The provider-facing endpoints under `/v1/telephony/` (webhooks and the media
WebSocket) are not part of the public API schema.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Phone page says providers cannot reach the address | Set `TELEPHONY_PUBLIC_URL` (or `DOMAIN`) to a public https address, for example a tunnel |
| Caller hears "this number is not taking calls" | The number has no answering agent, or the agent cannot talk (missing speech or voice provider). The call shows **Failed** with the reason |
| Calls fail with "No status from the phone provider" | The provider cannot reach the events URL: check the tunnel and the webhook URLs |
| Webhooks get 403 | Signature mismatch: `TELEPHONY_PUBLIC_URL` must be exactly the address configured at the provider (scheme, host, `/api` prefix); for Telnyx check the public key and the server clock |
| Behind a tunnel every request gets 400 Invalid host | Keep the Host header the proxy expects (`--http-host-header localhost`) or add the tunnel host to `TRUSTED_HOSTS` and `DOMAIN` |
| Campaign paused by itself | Read the reason on the campaign page; fix the agent or phone account and press Resume |
| Agent sounds choppy on Vonage | Vonage needs exact 20 ms frames; this is handled by the platform. Check the server CPU (Kokoro on CPU) |
