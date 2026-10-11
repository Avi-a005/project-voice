# Development

## Prerequisites

| Tool | Version | Install |
|---|---|---|
| Node.js | 22+ | https://nodejs.org |
| pnpm | 12 | `npm i -g pnpm` (or `corepack enable`) |
| Python | 3.11+ | https://python.org |
| uv | 0.5+ | `pip install uv` |
| Docker | 24+ with Compose v2 | Docker Desktop or Docker Engine |

## First run

```bash
pnpm install                      # web + workspace tooling
(cd apps/api && uv sync)          # Python dependencies into apps/api/.venv
pnpm deps:up                      # Postgres, Redis, Mailpit (infra/compose.dev.yml), waits for health
pnpm db:migrate                   # alembic upgrade head
pnpm dev                          # API on :8000 and dashboard on :3000
```

Open http://localhost:3000 and create the first account. API reference (development only):
http://127.0.0.1:8000/docs.

The dev Postgres container also creates a `pv_test` database used by the test suite.

## Everyday commands

| Command | What it does |
|---|---|
| `pnpm dev` | Run API (reload) and web (Fast Refresh) together |
| `pnpm lint` | ruff + eslint |
| `pnpm typecheck` | mypy (strict) + tsc |
| `pnpm test` | pytest (unit + integration) + vitest |
| `pnpm e2e` | Playwright against a running stack (`E2E_BASE_URL`, default http://localhost:3000) |
| `pnpm gen:api` | Regenerate `apps/web/openapi.json` and the typed client after API changes |
| `pnpm deps:down` | Stop dev Postgres/Redis/Mailpit (data persists in volumes) |

API only (from `apps/api`): `uv run pytest -k isolation`, `uv run ruff format .`,
`uv run alembic revision --autogenerate -m "describe change"`.

## Configuration in development

The API works with built-in development defaults. To override, create `apps/api/.env`
(see `apps/api/app/core/config.py` for every setting), for example:

```
LOG_LEVEL=DEBUG
ALLOW_SIGNUP=false
```

The root `.env` is for the Docker deployment only.

### Email (Mailpit)

`pnpm deps:up` also starts Mailpit, a test inbox. To send invitations and password resets to
it, add to `apps/api/.env`:

```
SMTP_HOST=127.0.0.1
SMTP_PORT=1025
SMTP_SECURITY=none
```

Read the emails at http://127.0.0.1:8025.

### Single sign-on (Dex)

`docker compose -f infra/compose.dev.yml --profile sso up -d` starts a test OpenID Connect
provider; see [accounts.md](accounts.md#try-it-locally) for the settings and test user.

### OCR

Scanned PDFs and images need [Tesseract](https://github.com/tesseract-ocr/tesseract) on the
machine running the API (the Docker image has it). On Windows install it from the UB Mannheim
build and set `OCR_TESSERACT_CMD=C:\Program Files\Tesseract-OCR	esseract.exe` in
`apps/api/.env`; on macOS `brew install tesseract`; on Debian/Ubuntu
`apt install tesseract-ocr`. The OCR tests are skipped when it is missing.

### Other devices on your network

`next dev` refuses to serve its development files to addresses other than `localhost`
unless they are allowed, and the API accepts sign-ins only from the dashboard addresses it
knows. With your PC's address (for example 172.16.70.201):

```
# apps/api/.env
ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:3000,http://172.16.70.201:3000

# apps/web/.env.local
DEV_ALLOWED_HOSTS=172.16.70.201
```

Restart both servers and open http://172.16.70.201:3000 from the other device (same network).
Browsers allow the microphone only on `localhost` or HTTPS, so voice calls work only on the PC
itself in this setup.

## Making an API change

1. Change models in `app/models`, then `uv run alembic revision --autogenerate -m "..."` and
   review the generated migration (autogenerate is a draft, not a final answer).
2. Add or change schemas (`app/schemas`), repository queries, service rules, then the route.
3. Write tests in `tests/integration` against the real database.
4. `pnpm gen:api` so the dashboard's types match. CI fails if `openapi.json` is stale.

## Providers in development

Development allows private-network provider URLs by default, so a local Ollama
(`http://127.0.0.1:11434/v1`) works as an "OpenAI-compatible LLM". Without
`ENCRYPTION_KEYS`, credentials are encrypted with a key derived from the development
`SECRET_KEY`. To check an adapter against the real provider API use the smoke test described
in [providers.md](providers.md#verifying-a-provider-with-your-own-key).

## Voice in development

The Next.js dev server does not proxy WebSockets, so the browser connects voice calls directly to
the API at `ws://127.0.0.1:8000` (set `NEXT_PUBLIC_VOICE_WS_ORIGIN` to override). Start the local
speech services with `docker compose --profile local-ai up -d` (add `-f compose.yaml -f compose.gpu.yaml`
for GPU Whisper) and see [voice.md](voice.md).

A real browser voice test feeds a WAV file in as the microphone (local only):

```bash
PV_LOCAL_AI=1 PV_FAKE_MIC=/path/to/speech.wav pnpm e2e e2e/voice-local.spec.ts
```

## Load tests

`scripts/load_test.py` simulates many users against a running stack; see
[load-testing.md](load-testing.md).

## Tests

* `apps/api/tests/unit`: pure functions (security primitives, config validation, redaction).
* `apps/api/tests/integration`: the real app against real Postgres and Redis. The schema is
  rebuilt from migrations once per run; tables are truncated between tests.
* `apps/web/src/**/*.test.ts(x)`: vitest + Testing Library.
* `apps/api/tests/unit/providers`: each adapter against the provider's documented request and
  response format, using an in-memory HTTP transport.
* `apps/web/e2e`: Playwright. `onboarding.spec.ts` runs against any stack; `providers.spec.ts`
  uses a local OpenAI-compatible mock (`e2e/mock-openai-server.mjs`, started automatically) and
  runs only against the development stack.

## Conventions

* Python: ruff (lint + format), mypy strict, no `assert` in runtime code.
* TypeScript: strict mode with `noUncheckedIndexedAccess`; data access through `src/lib/queries.ts`.
* UI: only design tokens from `globals.css`; never hard-coded colors.
* No placeholder or simulated features. If something is not implemented, it is absent from
  the UI and documented as not built yet.
