# AGENTS.md

Spec: `Cogmory_SPEC.md`. Plans: `docs/superpowers/plans/`.

## Commands

Backend (in `backend/`):
- `uv sync --frozen`
- `uv run ruff check .` and `uv run ruff format --check .`
- `uv run mypy app`
- `uv run pytest` (needs Docker)

Frontend (in `frontend/`):
- `pnpm check` (Biome), `pnpm typecheck`, `pnpm test`, `pnpm build`
- `pnpm gen:api` regenerates `openapi.json` and `src/api/schema.d.ts`

Run everything: `docker compose up --build` (`--profile web` for the frontend).

## Layout

- `backend/app/<module>/` one package per spec §6 module; routers are included in `app/api.py`.
- `backend/app/core/` shared plumbing (errors, request id, logging, model mixins).
- `backend/alembic/versions/` migrations.
- `frontend/src/` React app; `frontend/src/api/` generated client.

## Rules

- Every query on tenant data filters by `principal.tenant_id`.
- Cross-tenant access returns 404, never 403.
- Routers call `db.commit()`; services only `flush()`.
- Enqueue background tasks only after commit.
- Tests never call paid APIs; use `COGMORY_LLM_PROVIDER=fake` and `COGMORY_EMBEDDING_PROVIDER=fake`.
- Generate migrations with `alembic revision --autogenerate` and review them by hand.
- Regenerate the API client after changing any schema.
- All routes live under `/api/v1`; errors use the `{"error": {...}}` envelope.
- Routes read settings via `Depends(get_settings)`; never call `get_settings()` inside a request handler.
- Config comes from `COGMORY_*` env vars; never commit secrets.
