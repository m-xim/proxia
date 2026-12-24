set shell := ["bash", "-eu", "-o", "pipefail", "-c"]

_default:
    @just --list --unsorted

install:
    uv sync --locked --dev

update:
    uv lock --upgrade
    uv sync --dev

format:
    uv run ruff format
    uv run ruff check --fix

lint:
    uv run ruff check
    uv run ruff format --check

docker-lint:
    PROXIA_API_TOKEN="${PROXIA_API_TOKEN:-ci-dummy-token}" PROXIA_GATEWAY_PASSWORD="${PROXIA_GATEWAY_PASSWORD:-ci-dummy-password}" docker compose -f docker-compose.yml config --quiet
    if command -v hadolint >/dev/null; then hadolint Dockerfile; else docker run --rm -i hadolint/hadolint < Dockerfile; fi

type-check:
    uv run ty check src/

test *args:
    uv run pytest {{args}}

check: lint type-check test

all: update check docker-lint

run:
    uv run python -m proxia

up *args:
    docker compose up -d --build {{args}}

down *args:
    docker compose down {{args}}

logs *args:
    docker compose logs -f {{args}}
