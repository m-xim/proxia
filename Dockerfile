# syntax=docker/dockerfile:1.7

FROM ghcr.io/monosans/proxy-scraper-checker:c3201383e0bdd4af2a8afea62e06033560bbd549@sha256:bd5da4e56472f25c3ce39f23ec952f467b76a183737d978539f7e418da530648 AS checker

FROM ghcr.io/astral-sh/uv:0.13.12 AS uv

FROM python:3.15-slim AS builder

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=0

COPY --from=uv /uv /bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock ./

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev --no-editable

FROM python:3.15-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2 \
    PYTHONPATH=/app/src \
    XDG_CACHE_HOME=/var/cache/proxia \
    PROXIA_CHECKER_BINARY=/usr/local/bin/proxy-scraper-checker \
    PATH="/app/.venv/bin:$PATH"

# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=checker /app/proxy-scraper-checker /usr/local/bin/proxy-scraper-checker
COPY --from=builder /app/.venv /app/.venv

WORKDIR /app

COPY src/proxia/ src/proxia/

RUN mkdir -p /var/cache/proxia/checker

CMD ["python", "-m", "proxia"]
