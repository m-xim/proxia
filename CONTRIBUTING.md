# Contributing

## Development Setup

Requirements: Python 3.14+, [`uv`](https://docs.astral.sh/uv/), and optionally [`just`](https://github.com/casey/just) and Docker.

```bash
uv sync
# or
just install
```

## Checks & Tests

Run formatting, linting, type-checking, and tests:

```bash
just check
```

Or run individual commands:

```bash
just update       # upgrade & sync dependencies (uv.lock + .venv)
just format       # ruff format + ruff check --fix
just lint         # ruff check + ruff format --check
just type-check   # ty check src/
just test         # pytest
just docker-lint  # docker compose config + hadolint Dockerfile
just all          # update deps + run all checks, docker-lint, and tests
```

Without `just`:

```bash
uv run ruff check
uv run ruff format --check
uv run ty check src/
uv run pytest
docker compose -f docker-compose.yml config --quiet
hadolint Dockerfile
```

## Running Locally

Create a `.env` file (see [README.md](README.md)) and run:

```bash
just run         # python -m proxia
# or
just up          # docker compose up -d --build
```

## Pull Requests & Releases

Versioning and `CHANGELOG.md` are automated with Release Please:

- Do not manually edit `version` in `pyproject.toml` or `CHANGELOG.md`.
- Name Pull Requests using [Conventional Commits](https://www.conventionalcommits.org/) (e.g., `feat: ...`, `fix: ...`, `docs: ...`, `refactor: ...`, `chore: ...`). Use `feat!: ...` for breaking changes.
- Run `just check` before opening a PR.
