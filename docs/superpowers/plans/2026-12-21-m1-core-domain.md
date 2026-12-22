# M1 Core Domain Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Users log into a tenant, are authorized by role, and create, list, filter, view, edit, and soft-delete incidents through the API and the React UI, with every important action audited.

**Architecture:** Server-side sessions in Postgres referenced by a cookie. A `Principal` (user, tenant, role) is resolved per request; every service function takes it and filters by `principal.tenant_id`. Authorization is a permission check (`VIEW`, `EDIT`, `APPROVE`, `ADMIN`) mapped from roles.

**Tech Stack:** M0 stack + argon2-cffi, redis-py (fakeredis in tests), typer; MSW for frontend tests.

**Spec:** `Cogmory_SPEC.md` v0.2 — §3 (matrix, rules), §5 Authentication/Incident management, §7 Tenant/User/TenantMembership/AuthSession/Incident/AuditEvent, §8 Auth/Incidents/Audit, §11 audited actions.

**Depends on:** M0.

## Global Constraints

- Roles: `tenant_admin`, `engineer`, `reviewer`, `read_only`. Permissions: `read_only`={VIEW}; `engineer`={VIEW, EDIT}; `reviewer`={VIEW, EDIT, APPROVE}; `tenant_admin`={VIEW, EDIT, APPROVE, ADMIN}.
- Other tenant's or soft-deleted resources → 404 `not_found`, never 403.
- Cookie `cogmory_session`: `HttpOnly`, `Secure` (= `settings.cookie_secure`), `SameSite=Strict`, `Path=/`. Token = `secrets.token_urlsafe(32)`; only its SHA-256 is stored.
- Session expiry: 12 h idle, 7 days absolute.
- Mutating methods (POST, PUT, PATCH, DELETE) require `X-Cogmory-CSRF: 1`, else 403 `csrf_failed` — including login.
- Login throttle: 5 failures per lower-cased email within 15 min → 429 `rate_limited`, even with the right password.
- Passwords: argon2id; minimum 12 characters.
- Email stored `strip().lower()`; unique.
- Incident status `new | investigating | awaiting_information | resolved | closed`; severity `low | medium | high | critical`.
- Lists: `limit` 1..100 (default 20), `offset` ≥ 0 → `{"items","total","limit","offset"}`.
- The last active `tenant_admin` of a tenant cannot be demoted or deactivated → 409 `last_admin`.

## Review Focus

- Login email with different case or surrounding spaces → same account. Task 4.
- Membership deactivated while its session is live → next request 401. Task 4.
- User in two tenants: a session for tenant A never returns tenant B incidents, even by ID. Task 6.
- PATCH sets only `occurred_from`, later than the stored `occurred_to` → 422 (validation uses merged values). Task 6.
- Failed login for an unknown email → no audit row (no tenant), same 401 body as a wrong password (no user enumeration). Task 4.

---

### Task 1: Tenancy, user, session, and audit models

**Files:**
- Create: `backend/app/tenants/models.py`, `backend/app/auth/models.py`, `backend/app/audit/models.py`, `backend/alembic/versions/0002_tenancy.py`, `backend/tests/factories.py`
- Modify: `backend/app/core/models.py` (add `TenantOwned`), `backend/app/models_registry.py`
- Test: `backend/tests/test_tenancy_models.py`

**Interfaces:**
- Produces:
  - `class Role(StrEnum)`: `tenant_admin`, `engineer`, `reviewer`, `read_only`.
  - `TenantOwned` mixin: `tenant_id: Mapped[UUID]` FK `tenants.id`, indexed, not null.
  - Models per spec §7: `Tenant` (`settings: dict` JSONB default `{}`), `User` (`must_change_password: bool`), `TenantMembership` (`is_active: bool = True`, unique `(tenant_id, user_id)`), `AuthSession` (`token_hash` unique), `AuditEvent` (`tenant_id`, `user_id` nullable, `action`, `resource_type`, `resource_id` nullable, `metadata` JSONB as attribute `event_metadata`, `request_id` nullable, index `(tenant_id, created_at)`).
  - `tests/factories.py`: `DEFAULT_PASSWORD = "correct-horse-battery"`; `make_tenant(db, name="Acme") -> Tenant`; `make_user(db, tenant, role=Role.engineer, email=None) -> User` (creates membership; password `DEFAULT_PASSWORD`).

- [ ] **Step 1: Write failing tests**

```python
def test_membership_unique_per_tenant(db):
    t = make_tenant(db); u = make_user(db, t)
    db.add(TenantMembership(tenant_id=t.id, user_id=u.id, role=Role.reviewer))
    with pytest.raises(IntegrityError): db.flush()

def test_email_unique(db):
    t = make_tenant(db); make_user(db, t, email="a@x.io")
    with pytest.raises(IntegrityError): make_user(db, t, email="a@x.io")
```

- [ ] **Step 2: Run** `uv run pytest tests/test_tenancy_models.py -v` — FAIL.
- [ ] **Step 3: Implement** models and migration (`alembic revision --autogenerate -m tenancy`, reviewed by hand).
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(auth): tenancy, user, session and audit models"`

### Task 2: Passwords, sessions, permissions, principal

**Files:**
- Create: `backend/app/auth/passwords.py`, `backend/app/auth/sessions.py`, `backend/app/auth/permissions.py`, `backend/app/auth/deps.py`
- Test: `backend/tests/test_sessions.py`, `backend/tests/test_permissions.py`

**Interfaces:**
- Produces:
  - `hash_password(password: str) -> str`; `verify_password(password_hash: str, password: str) -> bool`; `MIN_PASSWORD_LENGTH = 12`.
  - `create_session(db, user_id: UUID, tenant_id: UUID, now: datetime | None = None) -> str` (returns raw token); `resolve_session(db, token: str, now: datetime | None = None) -> AuthSession | None` (None if unknown, revoked, past `expires_at`, or `last_seen_at` older than 12 h; otherwise updates `last_seen_at`); `revoke_session(db, token: str) -> None`; `revoke_user_sessions(db, user_id: UUID, except_token: str | None = None) -> None`.
  - `class Permission(StrEnum)`: `view`, `edit`, `approve`, `admin`; `ROLE_PERMISSIONS: dict[Role, frozenset[Permission]]`.
  - `@dataclass(frozen=True) class Principal`: `user_id`, `tenant_id`, `role: Role`, `email: str`; `can(p: Permission) -> bool`.
  - `get_principal(request: Request, db: Session = Depends(get_db)) -> Principal` — 401 if cookie missing/invalid, user inactive, or membership missing/inactive.
  - `require(p: Permission) -> Callable[..., Principal]` — dependency factory; 403 `forbidden` if `not principal.can(p)`.

- [ ] **Step 1: Write failing tests**

```python
def test_idle_expiry(db, now):
    t = make_tenant(db); u = make_user(db, t)
    tok = create_session(db, u.id, t.id, now=now)
    assert resolve_session(db, tok, now=now + timedelta(hours=11, minutes=59)) is not None
    assert resolve_session(db, tok, now=now + timedelta(hours=24)) is None

def test_absolute_expiry(db, now):
    tok = ...  # resolve every 6 h for 7 days → None after 7 days

def test_revoked(db, now): ...  # revoke_session → resolve is None

def test_raw_token_not_stored(db, now):
    tok = create_session(...); assert db.scalar(select(AuthSession.token_hash)) != tok

@pytest.mark.parametrize("role,perm,allowed", [
    (Role.read_only, Permission.view, True), (Role.read_only, Permission.edit, False),
    (Role.engineer, Permission.edit, True), (Role.engineer, Permission.approve, False),
    (Role.reviewer, Permission.approve, True), (Role.reviewer, Permission.admin, False),
    (Role.tenant_admin, Permission.admin, True)])
def test_role_permissions(role, perm, allowed):
    assert (perm in ROLE_PERMISSIONS[role]) is allowed
```

- [ ] **Step 2: Run** `uv run pytest tests/test_sessions.py tests/test_permissions.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(auth): sessions, permissions, principal dependency"`

### Task 3: Audit service, pagination, tenancy helper, audit endpoint

**Files:**
- Create: `backend/app/audit/service.py`, `backend/app/audit/router.py`, `backend/app/audit/schemas.py`, `backend/app/core/pagination.py`, `backend/app/core/tenancy.py`
- Test: `backend/tests/test_audit.py`

**Interfaces:**
- Produces:
  - `record_audit(db, *, tenant_id: UUID, user_id: UUID | None, action: str, resource_type: str, resource_id: UUID | None = None, metadata: dict | None = None) -> AuditEvent` — sets `request_id` from `request_id_var` (None outside requests).
  - `PageParams` dependency (`limit`, `offset`); `class Page(BaseModel, Generic[T])`: `items: list[T]`, `total: int`, `limit: int`, `offset: int`; `paginate(db, stmt: Select, params: PageParams, to_item: Callable[[Any], T]) -> Page[T]`.
  - `get_owned(db, model: type[M], obj_id: UUID, tenant_id: UUID) -> M` — raises `NotFound(model.__tablename__)` when missing, other tenant, or `deleted_at` set (if the model has it).
  - `GET /api/v1/audit-events` (ADMIN), query: `action`, `resource_type`, `resource_id`, `user_id`, `from`, `to` + paging; newest first. Item: `id, user_id, action, resource_type, resource_id, metadata, request_id, created_at`.
  - Test fixtures in `conftest.py`: `tenant` and `other_tenant` (`make_tenant`), `now` (fixed `datetime(2026, 12, 1, 12, tzinfo=UTC)`), and `client_as(role: Role, tenant: Tenant | None = None) -> TestClient`: creates a user in `tenant` (default: fixture `tenant`), logs in through `POST /auth/login`, returns a client carrying cookie + CSRF header, with `.user` and `.tenant` attributes. (Depends on Task 4's login route — write the fixture here, its first use is Task 4's tests; this task's test uses `record_audit` directly plus `client_as`, so implement Task 3 and Task 4 back to back and run Task 3's endpoint test after Task 4.)

- [ ] **Step 1: Write failing tests**

```python
def test_record_audit_sets_fields(db):
    t = make_tenant(db)
    e = record_audit(db, tenant_id=t.id, user_id=None, action="incident.created", resource_type="incident")
    assert e.created_at is not None and e.action == "incident.created"

def test_get_owned_hides_other_tenant(db):
    a, b = make_tenant(db, "A"), make_tenant(db, "B")
    e = record_audit(db, tenant_id=a.id, user_id=None, action="x", resource_type="y")
    with pytest.raises(NotFound): get_owned(db, AuditEvent, e.id, b.id)

def test_audit_endpoint_admin_only_and_scoped(client_as, db, tenant, other_tenant):
    record_audit(db, tenant_id=other_tenant.id, user_id=None, action="secret", resource_type="x")
    assert client_as(Role.engineer).get("/api/v1/audit-events").status_code == 403
    items = client_as(Role.tenant_admin).get("/api/v1/audit-events").json()["items"]
    assert all(i["action"] != "secret" for i in items)
```

- [ ] **Step 2: Run** `uv run pytest tests/test_audit.py -v` — FAIL.
- [ ] **Step 3: Implement**; include `audit.router` in `api_router`.
- [ ] **Step 4: Run** the first two tests now, the endpoint test after Task 4 — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(audit): audit service, pagination, tenant-owned lookup, audit endpoint"`

### Task 4: Auth endpoints, CSRF, login throttle

**Files:**
- Create: `backend/app/core/csrf.py`, `backend/app/core/redis.py`, `backend/app/auth/throttle.py`, `backend/app/auth/router.py`, `backend/app/auth/schemas.py`
- Modify: `backend/app/main.py` (CSRF middleware), `backend/tests/conftest.py` (`fakeredis` override for `get_redis`)
- Test: `backend/tests/test_auth_api.py`

**Interfaces:**
- Consumes: Task 2 sessions/principal, Task 3 `record_audit`.
- Produces:
  - `get_redis() -> Redis` dependency.
  - `LoginThrottle(redis)`: `is_blocked(email: str) -> bool` (≥ 5), `register_failure(email: str) -> None` (`INCR login_fail:{email}`, `EXPIRE 900` on first), `reset(email: str) -> None`.
  - `POST /auth/login` body `{email, password, tenant_id?}` → 200 `MeOut` + cookie. Errors: 429 when blocked (checked before verifying password); 401 `invalid_credentials` for unknown email, wrong password, inactive user, or no active membership (same message); 400 `tenant_selection_required` with `details.tenants=[{id,name}]` when the user has several active memberships and no `tenant_id`.
  - `MeOut`: `user_id, email, display_name, tenant: {id, name}, role, must_change_password`.
  - `POST /auth/logout` → 204, revokes session, deletes cookie. `GET /auth/me` → `MeOut`. `POST /auth/password` `{current_password, new_password}` → 204; 400 `invalid_password` if current is wrong or new < 12 chars; clears `must_change_password`; revokes the user's other sessions.
  - Audit actions: `auth.login_succeeded`, `auth.login_failed` (only for existing users, once per active membership tenant), `auth.logout`, `auth.password_changed`.

- [ ] **Step 1: Write failing tests**

```python
def test_login_sets_cookie_and_me_works(client, db):
    t = make_tenant(db); make_user(db, t, email="eng@x.io")
    r = client.post("/api/v1/auth/login", json={"email": " ENG@x.io ", "password": DEFAULT_PASSWORD})
    assert r.status_code == 200 and "cogmory_session" in r.cookies
    assert client.get("/api/v1/auth/me").json()["email"] == "eng@x.io"

def test_wrong_password_and_unknown_email_look_identical(client, db): ...  # both 401 with identical body

def test_sixth_attempt_blocked_even_with_right_password(client, db):
    ...  # 5 wrong → 401 each; then right password → 429

def test_missing_csrf_header_rejected(db, app):
    r = TestClient(app).post("/api/v1/auth/login", json={...})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"

def test_deactivated_membership_kills_session(client_as, db):
    c = client_as(Role.engineer)
    db.execute(update(TenantMembership).values(is_active=False)); db.flush()
    assert c.get("/api/v1/auth/me").status_code == 401

def test_multi_tenant_user_must_choose(client, db): ...  # 400 tenant_selection_required, then login with tenant_id OK

def test_logout_revokes(client_as):
    c = client_as(Role.engineer); assert c.post("/api/v1/auth/logout").status_code == 204
    assert c.get("/api/v1/auth/me").status_code == 401

def test_password_change_revokes_other_sessions(client, db): ...
def test_unknown_email_writes_no_audit(client, db): ...
```

- [ ] **Step 2: Run** `uv run pytest tests/test_auth_api.py tests/test_audit.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(auth): login, logout, me, password change with csrf and throttling"`

### Task 5: Tenant and member management

**Files:**
- Create: `backend/app/tenants/router.py`, `backend/app/tenants/schemas.py`, `backend/app/tenants/service.py`
- Test: `backend/tests/test_members_api.py`

**Interfaces:**
- Produces:
  - `GET /tenants/current` (VIEW) → `{id, name}` (settings only for ADMIN: `settings` field present iff admin).
  - `GET /tenants/current/members` (VIEW) → `Page[MemberOut]`; `MemberOut`: `membership_id, user_id, email, display_name, role, is_active, created_at`.
  - `POST /tenants/current/members` (ADMIN) `{email, display_name, role}` → 201 `{member: MemberOut, temporary_password: str | null}`. New user: random 16-char password from `secrets`, `must_change_password=True`. Existing user (other tenant): membership only, `temporary_password=null`. Already a member → 409 `already_member`.
  - `PATCH /tenants/current/members/{membership_id}` (ADMIN) `{role?, is_active?}` → `MemberOut`; 409 `last_admin` per Global Constraints; deactivation revokes that user's sessions for this tenant.
  - Audit: `member.created`, `member.updated` (metadata: changed fields).

- [ ] **Step 1: Write failing tests** — admin creates member and the temp password logs in with `must_change_password=true`; engineer POST → 403; existing user from tenant B is added without a password; PATCH last admin to engineer → 409; PATCH membership of tenant B → 404; deactivate → that user's client gets 401.
- [ ] **Step 2: Run** `uv run pytest tests/test_members_api.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(tenants): current tenant and member management"`

### Task 6: Incidents

**Files:**
- Create: `backend/app/incidents/{models,schemas,service,router}.py`, `backend/alembic/versions/0003_incidents.py`
- Modify: `backend/tests/factories.py` (add `make_incident`)
- Test: `backend/tests/test_incidents_api.py`

**Interfaces:**
- Produces:
  - `IncidentStatus(StrEnum)`, `Severity(StrEnum)`; model `Incident` per spec §7 with `asset_ids: list[str]` JSONB, `software_versions: dict[str, str]` JSONB, `tags: list[str]` (`ARRAY(Text)`, GIN index), `deleted_at`. Indexes: `(tenant_id, status)`, `(tenant_id, severity)`, `(tenant_id, created_at)`.
  - Schemas: `IncidentCreate` (`title` 1..200, `description` 1..20000, `status="new"`, `severity="medium"`, optional rest; `timezone` validated with `zoneinfo.ZoneInfo`; tags trimmed, deduped, each 1..50 chars, max 20), `IncidentUpdate` (all optional), `IncidentOut` (all fields + `created_by`, timestamps).
  - Service: `create_incident(db, principal, data: IncidentCreate) -> Incident`; `list_incidents(db, principal, filters: IncidentFilters, page: PageParams) -> Page[IncidentOut]` (filters: `status`, `severity`, `system_name`, `tag`, `created_from`, `created_to`, `q` = `title ILIKE %q%` with `%`/`_` escaped; newest first); `get_incident(db, principal, incident_id) -> Incident` (via `get_owned`); `update_incident(db, principal, incident_id, data: IncidentUpdate) -> Incident` (validates `occurred_from <= occurred_to` on merged values → 422 `validation_error`); `delete_incident(db, principal, incident_id) -> None` (sets `deleted_at`).
  - Routes: `POST /incidents` (EDIT, 201), `GET /incidents` (VIEW), `GET /incidents/{incident_id}` (VIEW), `PATCH /incidents/{incident_id}` (EDIT), `DELETE /incidents/{incident_id}` (ADMIN, 204).
  - Audit: `incident.created`, `incident.updated` (metadata: changed field names), `incident.deleted`.
  - `make_incident(db, tenant, user, **overrides) -> Incident`.

- [ ] **Step 1: Write failing tests**

```python
def test_create_and_get(client_as):
    c = client_as(Role.engineer)
    r = c.post("/api/v1/incidents", json={"title": "Robot comms drop", "description": "AMR-07 offline", "timezone": "Europe/Zagreb"})
    assert r.status_code == 201
    assert c.get(f"/api/v1/incidents/{r.json()['id']}").json()["created_by"] == str(c.user.id)

def test_read_only_cannot_create(client_as):
    assert client_as(Role.read_only).post("/api/v1/incidents", json={...}).status_code == 403

@pytest.mark.parametrize("method", ["get", "patch", "delete"])
def test_other_tenant_gets_404(client_as, db, other_tenant, method): ...

def test_deleted_incident_hidden(client_as, db): ...  # admin DELETE → GET 404 and not in list

def test_invalid_timezone_422(client_as): ...  # "Mars/Base"
def test_patch_range_uses_merged_values(client_as): ...  # create with occurred_to=10:00, PATCH occurred_from=11:00 → 422
def test_filters(client_as, db): ...  # status, severity, tag, q with "%" literal
def test_pagination_limits(client_as): ...  # limit=101 → 422; total correct
def test_audit_written(client_as, db): ...
```

- [ ] **Step 2: Run** `uv run pytest tests/test_incidents_api.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -v` — all PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(incidents): incident crud with filters, soft delete, audit"`

### Task 7: Bootstrap CLI

**Files:**
- Create: `backend/app/cli.py` (typer app; entry point `cogmory = "app.cli:app"` in `pyproject.toml`)
- Test: `backend/tests/test_cli.py`

**Interfaces:**
- Produces: `cogmory create-tenant NAME` → prints tenant id; `cogmory create-user --tenant-id ID --email E --display-name N --role R` → prints a one-time temporary password (`must_change_password=True`). Both use `SessionLocal` through a `session_factory` module variable that tests patch to return the test `db`.

- [ ] **Step 1: Write failing test** — `CliRunner().invoke(app, ["create-tenant", "Demo"])` exits 0 and prints a UUID; `create-user` output's password logs in via `client`.
- [ ] **Step 2: Run** `uv run pytest tests/test_cli.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(cli): bootstrap tenant and user commands"`

### Task 8: Frontend — login, layout, incidents

**Files:**
- Create: `frontend/src/auth/AuthProvider.tsx`, `frontend/src/auth/RequireAuth.tsx`, `frontend/src/pages/LoginPage.tsx`, `frontend/src/pages/ChangePasswordPage.tsx`, `frontend/src/layout/AppLayout.tsx`, `frontend/src/pages/incidents/{IncidentListPage,IncidentCreatePage,IncidentDetailPage}.tsx`, `frontend/src/components/IncidentForm.tsx`, `frontend/src/test/server.ts` (MSW), tests next to each page as `*.test.tsx`
- Modify: `frontend/src/App.tsx` (routes), `frontend/src/api/schema.d.ts` (`pnpm gen:api`)

**Interfaces:**
- Consumes: M1 API via `api`.
- Produces:
  - `useAuth(): { me: MeOut | null; can(p: "view" | "edit" | "approve" | "admin"): boolean; logout(): Promise<void> }` — role → permission mapping duplicated from the backend matrix for display only.
  - Routes: `/login`, `/change-password`, `/` (dashboard placeholder until M5), `/incidents`, `/incidents/new`, `/incidents/:id` (tabs: Overview, Sources, Investigations, Reports — last three placeholders), `/admin/members` placeholder.
  - `RequireAuth` redirects to `/login` on 401 and to `/change-password` when `must_change_password`.
  - List page keeps filters in the URL query string; uses `limit`/`offset` paging.

- [ ] **Step 1: Write failing tests** — login success navigates to `/incidents`; 400 `tenant_selection_required` shows a tenant picker and re-submits with `tenant_id`; 429 shows "Too many attempts, try again later"; `must_change_password` lands on the change page; list renders rows from MSW and changing the severity filter updates the URL and refetches; read_only user does not see "New incident"; edit form shows the server's 422 message for the time range.
- [ ] **Step 2: Run** `pnpm vitest run` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pnpm vitest run && pnpm biome ci . && pnpm tsc --noEmit` — PASS. Manual check: `docker compose up`, create tenant/user with the CLI, log in, create and edit an incident.
- [ ] **Step 5: Commit** `git commit -am "feat(web): login, layout, incident list/create/detail"`
