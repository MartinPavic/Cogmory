# M0 Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A runnable, empty Cogmory: FastAPI app with health endpoints, error envelope and request IDs; PostgreSQL + pgvector under Alembic; a Celery worker; a React shell; Docker Compose; CI.

**Architecture:** Modular monolith. One package per spec §6 module under `backend/app/<module>/`; shared plumbing in `backend/app/core/`. Frontend in `frontend/`, talking to the API through a Vite proxy (same origin in dev). `docker compose up` runs everything.

**Tech Stack:** Python 3.12, uv, FastAPI, Pydantic v2, pydantic-settings, SQLAlchemy 2 (sync) + psycopg 3, Alembic, Celery + Redis, structlog, pytest, testcontainers; React 19, Vite, TypeScript, MUI, TanStack Query, React Router, openapi-typescript + openapi-fetch, Biome, Vitest.

**Spec:** `Cogmory_SPEC.md` v0.2 — §6, §8 (Conventions, Health), §12 M0, §17.

## Global Constraints

- Python ≥ 3.12; image `pgvector/pgvector:pg16`; `redis:7`.
- All API routes under `/api/v1`; OpenAPI at `/api/v1/openapi.json`.
- Error body: `{"error": {"code": str, "message": str, "details": object, "request_id": str}}`.
- `X-Request-ID` on every response; incoming value reused only if it matches `^[A-Za-z0-9-]{1,64}$`, otherwise a new UUID4.
- Configuration via env vars prefixed `COGMORY_`; `.env.example` holds placeholders only, never real secrets.
- Automated tests never call paid APIs; CI sets `COGMORY_LLM_PROVIDER=fake` and `COGMORY_EMBEDDING_PROVIDER=fake`.
- UUID primary keys; all timestamps `timestamptz` in UTC.
- CI host: GitHub Actions (spec §17 Q1; port to `.gitlab-ci.yml` if the answer is GitLab).
- Convention for all later plans: service functions `flush()`, routers call `db.commit()` explicitly (needed so background tasks are enqueued only after commit).

## Review Focus

- `X-Request-ID` containing a newline or 65+ chars → replaced, never echoed (header injection). Task 1.
- Database down when `/health/ready` is called → 503 naming `database`, not a 500. Task 1.
- Unhandled exception in a route → envelope with code `internal_error`, no traceback in the body. Task 1.
- `alembic upgrade head` run twice → second run is a no-op. Task 2.
- Request from an origin not in `COGMORY_CORS_ORIGINS` → no `Access-Control-Allow-Origin` header. Task 1.

## File Map

```
backend/
  pyproject.toml            uv project, ruff + mypy + pytest config
  alembic.ini, alembic/env.py, alembic/versions/0001_extensions.py
  app/main.py               create_app()
  app/api.py                api_router (prefix /api/v1); every module router is included here
  app/config.py             Settings, get_settings()
  app/db.py                 Base, engine, SessionLocal, get_db()
  app/core/errors.py        AppError + subclasses + exception handlers
  app/core/request_id.py    RequestIdMiddleware, request_id_var
  app/core/logging.py       configure_logging()
  app/core/models.py        UUIDPk, Timestamps mixins, utcnow()
  app/health/router.py      /health/live, /health/ready, get_readiness_checks()
  app/worker.py             celery_app
  app/export_openapi.py     writes the OpenAPI JSON to a path
  tests/conftest.py         pg container, db, app, client fixtures
frontend/                   Vite React app
docker-compose.yml, .env.example, .github/workflows/ci.yml, README.md, AGENTS.md
```

---

### Task 1: API skeleton — config, errors, request IDs, health

**Files:**
- Create: `backend/pyproject.toml`, `backend/app/{__init__,main,api,config}.py`, `backend/app/core/{__init__,errors,request_id,logging}.py`, `backend/app/health/{__init__,router}.py`
- Test: `backend/tests/test_core.py`, `backend/tests/test_health.py`

**Interfaces:**
- Produces:
  - `class Settings(BaseSettings)` (`env_prefix="COGMORY_"`): `env: Literal["dev","test","prod"]="dev"`, `database_url: str`, `redis_url: str`, `cors_origins: list[str]=[]`, `cookie_secure: bool=True`, `storage_backend: Literal["local","s3"]="local"`, `storage_local_root: Path=Path("/data/storage")`, `s3_bucket: str|None`, `s3_endpoint_url: str|None`, `llm_provider: Literal["openai","fake"]="fake"`, `llm_model: str="set-me"`, `embedding_provider: Literal["openai","fake"]="fake"`, `embedding_model: str="text-embedding-3-small"`, `openai_api_key: SecretStr|None=None`, `llm_prices: dict[str, tuple[float, float]]={}` (USD per 1M input/output tokens), `sentry_dsn: SecretStr | None = None`.
  - When `sentry_dsn` is set, `create_app` initialises Sentry with `send_default_pii=False` and `max_request_body_size="never"` (no document text or prompts leave via error reports).
  - `get_settings() -> Settings` (`lru_cache`).
  - `create_app(settings: Settings | None = None) -> FastAPI`.
  - `api_router: APIRouter` (prefix `/api/v1`) in `app/api.py`.
  - `AppError(code: str, message: str, status_code: int = 400, details: dict | None = None)`; subclasses `Unauthorized()` 401 `unauthorized`, `Forbidden()` 403 `forbidden`, `NotFound(resource: str)` 404 `not_found`, `Conflict(code: str, message: str)` 409, `RateLimited()` 429 `rate_limited`.
  - `request_id_var: ContextVar[str]`.
  - `get_readiness_checks() -> dict[str, Callable[[], None]]` — `database` (`SELECT 1`) and `redis` (`PING`) now; M2 adds `storage`.

- [ ] **Step 1: Write failing tests**

```python
# tests/test_core.py
def test_request_id_reused_when_valid(client):
    r = client.get("/api/v1/health/live", headers={"X-Request-ID": "abc-123"})
    assert r.headers["X-Request-ID"] == "abc-123"

@pytest.mark.parametrize("bad", ["x" * 65, "a b", "a\nb"])
def test_request_id_replaced_when_invalid(client, bad):
    r = client.get("/api/v1/health/live", headers={"X-Request-ID": bad})
    assert r.headers["X-Request-ID"] != bad
    assert len(r.headers["X-Request-ID"]) == 36

def test_unhandled_error_uses_envelope(app):
    @app.get("/api/v1/_boom")
    def boom(): raise RuntimeError("secret detail")
    r = TestClient(app, raise_server_exceptions=False).get("/api/v1/_boom")
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "internal_error"
    assert "secret detail" not in r.text and "Traceback" not in r.text
    assert r.json()["error"]["request_id"] == r.headers["X-Request-ID"]

def test_validation_error_uses_envelope(app, client):
    @app.get("/api/v1/_n")
    def n(n: int): return {}
    r = client.get("/api/v1/_n?n=x")
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"

def test_cors_rejects_unknown_origin(client):
    r = client.get("/api/v1/health/live", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers

# tests/test_health.py
def test_live(client):
    assert client.get("/api/v1/health/live").json() == {"status": "ok"}

def test_ready_names_failing_component(app, client):
    def down(): raise RuntimeError("down")
    app.dependency_overrides[get_readiness_checks] = lambda: {"database": down, "redis": lambda: None}
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 503
    assert r.json()["error"]["details"]["failing"] == ["database"]
```

Temporary `tests/conftest.py` for this task: `app` = `create_app(Settings(env="test", database_url="postgresql+psycopg://x/x", redis_url="redis://x", cors_origins=["http://localhost:5173"]))` with readiness checks overridden to pass; `client = TestClient(app)`. Task 2 replaces it.

- [ ] **Step 2: Run** `cd backend && uv run pytest tests/test_core.py tests/test_health.py -v` — expected: FAIL (modules missing).
- [ ] **Step 3: Implement** the files above. Request ID middleware is pure ASGI (not `BaseHTTPMiddleware`) and also binds the ID into structlog contextvars. `configure_logging()` emits JSON lines in `prod`, console output otherwise. The 500 handler logs the exception with traceback and returns the generic envelope.
- [ ] **Step 4: Run** the same command — expected: PASS. Also `uv run ruff check . && uv run ruff format --check . && uv run mypy app` — expected: clean.
- [ ] **Step 5: Commit** `git add backend && git commit -m "feat(api): app skeleton with error envelope, request ids, health"`

### Task 2: Database, Alembic, test database

**Files:**
- Create: `backend/app/db.py`, `backend/app/core/models.py`, `backend/alembic.ini`, `backend/alembic/env.py`, `backend/alembic/versions/0001_extensions.py`
- Modify: `backend/tests/conftest.py`, `backend/app/health/router.py` (real `database` check uses `SessionLocal`)
- Test: `backend/tests/test_db.py`

**Interfaces:**
- Produces:
  - `class Base(DeclarativeBase)` with a naming convention for constraints (`ix_%(column_0_label)s`, `uq_%(table_name)s_%(column_0_name)s`, `fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s`, `pk_%(table_name)s`).
  - `get_engine() -> Engine`, `SessionLocal: sessionmaker[Session]`, `get_db() -> Iterator[Session]` (rolls back on exception, always closes).
  - `utcnow() -> datetime` (tz-aware UTC); mixins `UUIDPk` (`id: Mapped[uuid.UUID]`, default `uuid4`), `Timestamps` (`created_at`, `updated_at` with `onupdate=utcnow`).
  - Test fixtures: `pg_url` (session scope: `PostgresContainer("pgvector/pgvector:pg16", driver="psycopg")`, then `alembic upgrade head`), `db` (per test: connection + outer transaction, `Session(bind=conn, join_transaction_mode="create_savepoint")`, rolled back after), `app` (overrides `get_db` to yield `db`, readiness checks pass), `client` (`TestClient(app)` with default header `X-Cogmory-CSRF: 1`).
- `0001_extensions`: `CREATE EXTENSION IF NOT EXISTS vector`.

- [ ] **Step 1: Write failing tests**

```python
def test_vector_extension_installed(db):
    assert db.execute(text("select extname from pg_extension where extname='vector'")).scalar() == "vector"

def test_upgrade_is_idempotent(pg_url):
    cfg = alembic_config(pg_url)
    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")
```

- [ ] **Step 2: Run** `uv run pytest tests/test_db.py -v` — expected: FAIL.
- [ ] **Step 3: Implement.** `alembic/env.py` reads the URL from `get_settings().database_url` unless `config.attributes["url"]` is set (tests set it) and uses `Base.metadata` as `target_metadata`, importing `app.models_registry` (a module that imports every module's `models.py`; starts empty).
- [ ] **Step 4: Run** `uv run pytest -v` — expected: all PASS (Docker must be running).
- [ ] **Step 5: Commit** `git commit -am "feat(db): sqlalchemy base, alembic with pgvector, test database fixtures"`

### Task 3: Worker, Docker Compose, env template

**Files:**
- Create: `backend/app/worker.py`, `backend/Dockerfile`, `docker-compose.yml`, `.env.example`
- Test: `backend/tests/test_worker.py`

**Interfaces:**
- Produces: `celery_app: Celery` (broker and result backend = `settings.redis_url`, `task_acks_late=True`, `worker_prefetch_multiplier=1`, `include=[]` — later plans append `"app.sources.tasks"`, `"app.investigations.tasks"`); task `ping() -> str` named `"system.ping"`.
- Compose services: `db` (`pgvector/pgvector:pg16`, healthcheck `pg_isready`), `redis` (`redis:7`), `api` (runs `alembic upgrade head && uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000 --reload`, volume `./storage:/data/storage`), `worker` (`celery -A app.worker worker -l info`, same volume), `frontend` (`pnpm dev --host`, proxy target `http://api:8000`). `.env.example` sets `COGMORY_ENV=dev`, `COGMORY_COOKIE_SECURE=false`, fake providers, placeholder `COGMORY_OPENAI_API_KEY=`.

- [ ] **Step 1: Write failing test**

```python
def test_ping_task():
    celery_app.conf.task_always_eager = True
    assert ping.delay().get() == "pong"
```

- [ ] **Step 2: Run** `uv run pytest tests/test_worker.py -v` — expected: FAIL.
- [ ] **Step 3: Implement** the worker, Dockerfile (`python:3.12-slim`, uv, non-root user), compose file, `.env.example`.
- [ ] **Step 4: Verify** `uv run pytest tests/test_worker.py -v` passes, then `cp .env.example .env && docker compose up -d --build && curl -fsS localhost:8000/api/v1/health/ready` — expected: `{"status":"ok"}`. Then `docker compose exec worker celery -A app.worker inspect ping` — expected: `pong`.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat(infra): celery worker and docker compose stack"`

### Task 4: Frontend shell with typed API client

**Files:**
- Create: `frontend/` via `pnpm create vite frontend --template react-ts` **into an empty directory** (no force flags), then `frontend/biome.json`, `frontend/src/api/client.ts`, `frontend/src/theme.ts`, `frontend/src/App.tsx`, `frontend/src/App.test.tsx`, `frontend/src/api/client.test.ts`; `backend/app/export_openapi.py`
- Modify: `frontend/vite.config.ts` (proxy `/api` → `process.env.VITE_API_PROXY ?? "http://localhost:8000"`; Vitest `environment: "jsdom"`)

**Interfaces:**
- Produces:
  - `python -m app.export_openapi <path>` writes `create_app().openapi()` as sorted, indented JSON.
  - `pnpm gen:api` = `cd ../backend && uv run python -m app.export_openapi ../frontend/openapi.json && cd ../frontend && openapi-typescript openapi.json -o src/api/schema.d.ts`.
  - `export const api = createClient<paths>({ baseUrl: "", credentials: "include" })` with a middleware adding `X-Cogmory-CSRF: 1` to non-GET/HEAD requests.
  - `export const queryClient: QueryClient`; `<App/>` wraps `ThemeProvider`, `QueryClientProvider`, `RouterProvider` (route `/` shows "Cogmory").

- [ ] **Step 1: Write failing tests**

```tsx
it("renders the shell", () => { render(<App />); expect(screen.getByText("Cogmory")).toBeInTheDocument(); });
it("adds the CSRF header to mutations only", async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 200, headers: { "content-type": "application/json" } }));
  vi.stubGlobal("fetch", fetchMock);
  await api.POST("/api/v1/auth/logout" as never);
  await api.GET("/api/v1/health/live");
  expect((fetchMock.mock.calls[0][0] as Request).headers.get("X-Cogmory-CSRF")).toBe("1");
  expect((fetchMock.mock.calls[1][0] as Request).headers.get("X-Cogmory-CSRF")).toBeNull();
});
```

- [ ] **Step 2: Run** `cd frontend && pnpm vitest run` — expected: FAIL.
- [ ] **Step 3: Implement** the files; run `pnpm gen:api`.
- [ ] **Step 4: Run** `pnpm vitest run && pnpm biome ci . && pnpm tsc --noEmit && pnpm build` — expected: all pass.
- [ ] **Step 5: Commit** `git add frontend backend/app/export_openapi.py && git commit -m "feat(web): react shell with generated api client"`

### Task 5: CI, README, AGENTS.md

**Files:**
- Create: `.github/workflows/ci.yml`, `README.md`, `AGENTS.md`

**Interfaces:**
- CI jobs (on push and PR):
  - `backend`: `uv sync --frozen`, `ruff check`, `ruff format --check`, `mypy app`, `pytest` (ubuntu runner has Docker for testcontainers); env sets fake providers.
  - `openapi-drift`: `uv run python -m app.export_openapi ../frontend/openapi.json && git diff --exit-code frontend/openapi.json`.
  - `frontend`: `pnpm install --frozen-lockfile`, `biome ci .`, `tsc --noEmit`, `vitest run`, `build`.
- `README.md`: what Cogmory is (one paragraph from spec §1), quick start (`cp .env.example .env`, `docker compose up`), test commands, link to `Cogmory_SPEC.md`.
- `AGENTS.md`: commands; module layout; rules — every query on tenant data filters by `principal.tenant_id`; cross-tenant access returns 404; routers commit, services flush; enqueue tasks only after commit; tests never call paid APIs; generate migrations with `alembic revision --autogenerate` and review them by hand; regenerate the API client after changing any schema.

- [ ] **Step 1: Write** the three files.
- [ ] **Step 2: Verify** locally with `act -j backend` if available; otherwise push a branch and confirm all three jobs are green.
- [ ] **Step 3: Commit** `git add .github README.md AGENTS.md && git commit -m "chore: ci pipeline, readme, agent guide"`
