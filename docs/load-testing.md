# Load testing

`scripts/load_test.py` measures how many simultaneous users a running stack serves and how
fast it answers. Each simulated user gets its own workspace, API key and agent, then repeats:
read calls (account, agents, conversations) and text conversations with streamed replies,
pausing about 2 seconds between actions. Replies come from a built-in fake language model that
streams 30 words, one every 20 ms, so the numbers show the **platform's own** speed and
capacity, not a model's. Afterwards it prints latency percentiles per request type and removes
everything it created.

## Running it

From `apps/api` (it uses the API's Python environment):

```bash
# Development API
uv run python ../../scripts/load_test.py --base-url http://127.0.0.1:8000 --users 20

# Docker stack (the API reaches the fake model on the host through host.docker.internal)
uv run python ../../scripts/load_test.py --base-url https://localhost/api --insecure \
    --llm-url-for-api http://host.docker.internal:18090/v1 --users 50 --duration 60
```

| Option | Default | Meaning |
|---|---|---|
| `--users` | 20 | Simultaneous users (each needs one workspace) |
| `--duration` | 60 | Seconds of load |
| `--think` | 2 | Average pause between a user's actions, in seconds |
| `--processes` | one per 25 users | Processes that simulate the users, so the test tool itself never becomes the bottleneck |
| `--tokens`, `--token-delay` | 30, 0.02 | Length and speed of the fake replies |
| `--json FILE` | | Also write the results as JSON |
| `--keep` | | Do not delete the test workspaces |

The API must allow private network provider URLs for the fake model (the default in
development; `PROVIDER_ALLOW_PRIVATE_NETWORKS=true` in Docker). Per-workspace limits still
apply; each user stays below the defaults (60 messages, 600 requests a minute), and any 429 is
reported. Run it against a test instance, not one people are using.

## Results (October 2026)

One Windows 11 laptop (16 logical processors; Docker Desktop with 8 GB), running the whole
Docker stack, the load test and the fake model at once. API containers with
`WEB_CONCURRENCY=2`.

| | 1 API container, 50 users | 1 API container, 150 users | 3 API containers, 150 users |
|---|---|---|---|
| Requests | 1,371 (21.7/s) | 3,859 (40.6/s) | 5,707 (60.2/s) |
| Failed | 0 | 0 | 0 |
| Reads (account, agents, conversations), median / 95th percentile | 18-29 / 48-77 ms | 445-634 ms / 1.2-1.5 s | 43-62 / 400-600 ms |
| Start a conversation, median / 95th | 84 / 135 ms | 1.0 / 3.4 s | 144 ms / 1.8 s |
| First word of a reply, median / 95th / 99th | **122 / 183 / 225 ms** | 1,464 / 2,717 / 4,908 ms | **169** / 1,792 / 3,147 ms |

The fake model itself takes 20 ms to its first word, so a reply's first word left the platform
about 100 ms after the message arrived (the median includes loading the conversation, the agent,
its tools and knowledge settings, and saving the message).

**What this means**

* One API container comfortably serves **50 simultaneous active users** with fast replies.
  At 150 it keeps working without errors but becomes slow: requests wait for a free process.
* Adding containers adds capacity: with three, the same 150 users got 48% more requests
  through and the median first word dropped from 1.5 s to 169 ms. The remaining slow tail
  came from the laptop itself, which also ran Postgres, the test and the fake model; on a
  server, or with more containers, it shrinks.
* A test user sends a message every few seconds, more often than people in a real
  conversation, so real users per container are higher than these numbers.

**Not covered**: live voice calls. Their capacity is set by the speech services (speech-to-text
and text-to-speech) and the language model, not by the API; per-reply voice timings are in
[voice.md](voice.md) and [local-ai.md](local-ai.md).

## Problems the load test found (fixed)

The first run with three containers and 150 users had 61 errors (1.8%):

1. **"sorry, too many clients already"**: each API process may hold 20 database connections,
   so three containers with two processes could ask for 120, more than Postgres' default 100.
   Postgres now allows 200 (`POSTGRES_MAX_CONNECTIONS`), and the pool size is configurable
   (`DB_POOL_SIZE`, `DB_MAX_OVERFLOW`); see [deployment.md](deployment.md#scaling-out).
2. **Connection pool exhausted**: a streamed reply kept a database connection for its whole
   length (the request's session ended only after the stream). The connection is now released
   before streaming starts; the same fix was applied to recording downloads and voice previews.
3. **Workers restarted under load**: uvicorn restarts a worker that does not answer its health
   check within 5 seconds, which ends every call on it. During heavy load on the laptop this
   happened twice; the limit is now 30 seconds.

After the fixes the same test ran with no errors.
