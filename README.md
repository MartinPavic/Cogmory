# Cogmory

Cogmory helps industrial automation integrators and robotics service teams investigate incidents faster by bringing together incident tickets, technical documentation, logs, software versions, deployment history, and previously resolved cases. It does not autonomously diagnose or operate industrial equipment: it provides evidence-linked search, structured timelines, candidate explanations, and suggested investigation steps for a human engineer to review.

Full specification: [Cogmory_SPEC.md](Cogmory_SPEC.md).

## Quick start

```sh
cp .env.example .env   # then set POSTGRES_PASSWORD in .env
docker compose up --build
```

Add `--profile web` to also start the frontend dev server. Host ports are
overridable in `.env` via `COGMORY_DB_PORT`, `COGMORY_REDIS_PORT`,
`COGMORY_API_PORT` and `COGMORY_WEB_PORT`.

## Tests

Backend (from `backend/`, needs Docker for testcontainers):

```sh
uv sync --frozen
uv run ruff check . && uv run ruff format --check .
uv run mypy app
COGMORY_LLM_PROVIDER=fake COGMORY_EMBEDDING_PROVIDER=fake uv run pytest
```

Frontend (from `frontend/`):

```sh
pnpm install --frozen-lockfile
pnpm check && pnpm typecheck && pnpm test && pnpm build
```

After changing any API schema, regenerate the client with `pnpm gen:api` (from `frontend/`).
