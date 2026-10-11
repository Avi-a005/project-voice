# syntax=docker/dockerfile:1.7
# Project Voice API image. Build context: apps/api

FROM python:3.12-slim AS builder
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
RUN pip install --no-cache-dir "uv>=0.5"
WORKDIR /app
# Dependencies first for layer caching.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./
RUN uv sync --frozen --no-dev

FROM python:3.12-slim AS runtime
# libgomp: OpenMP runtime used by onnxruntime (voice activity and end-of-turn models).
# tesseract-ocr (+ English data): OCR for scanned PDFs and images in knowledge bases.
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 tesseract-ocr     && rm -rf /var/lib/apt/lists/*
RUN groupadd --system --gid 10001 pv && useradd --system --uid 10001 --gid pv --no-create-home pv
WORKDIR /app
COPY --from=builder --chown=pv:pv /app /app
RUN mkdir -p /app/data/recordings && chown -R pv:pv /app/data
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# Processes per container (uvicorn reads WEB_CONCURRENCY). Scale out further with
# more containers: docker compose up -d --scale api=3
ENV WEB_CONCURRENCY=2
USER pv
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).status == 200 else 1)"]
# Proxy headers are trusted from the internal network (Caddy) to get real client IPs.
# A worker is restarted only after 30 s without answering (default 5 s): restarting
# drops every voice call on it, so short stalls under heavy load must not trigger it.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-access-log", "--timeout-worker-healthcheck", "30"]
