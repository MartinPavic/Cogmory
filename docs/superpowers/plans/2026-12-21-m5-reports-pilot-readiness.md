# M5 Reports and Pilot Readiness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Engineers draft, edit, approve, and export service reports; admins see a dashboard, the audit log, and members; tenant isolation is proven route by route; tenant data can be exported and deleted; the full §13 demo runs end to end.

**Architecture:** Reports are drafted from a deterministic template over the incident and a succeeded investigation (no LLM call). Exports go Markdown → sanitized HTML → WeasyPrint with a URL fetcher that refuses everything. Isolation is enforced by a test that enumerates every route with an ID parameter and fails when a new one lacks a cross-tenant case.

**Tech Stack:** M4 stack + markdown-it-py, WeasyPrint (system libs in the Docker image), Playwright.

**Spec:** `Cogmory_SPEC.md` v0.2 — §5 Service report/Basic dashboard, §7 Report, §8 Reports/Dashboard/Audit, §11, §12 M5, §13, §15.

**Depends on:** M4.

## Global Constraints

- Report sections, in order: Summary, Investigation, Evidence, Actions taken, Outstanding questions, Resolution.
- Approve: APPROVE permission, report must be `draft`; self-approval allowed, audit metadata `self_approval: true`.
- `PATCH` requires matching `version` → else 409 `version_conflict`; editing an approved report returns it to `draft`, clears `approved_by`/`approved_at`, audit metadata `approval_revoked: true`.
- Draft export banner (exact): `DRAFT — AI-assisted, not approved`. Approved footer (exact): `Approved by {display_name} on {approved_at:%Y-%m-%d %H:%M} UTC`.
- Markdown → HTML with raw HTML disabled; PDF rendering fetches no URLs.
- Export: VIEW; audited `report.exported` with `format`. Other audits: `report.created`, `report.updated`, `report.approved`, `tenant.exported`, `tenant.deleted` (app log only — the tenant's audit rows are deleted with it).
- Open incidents = status `new`, `investigating`, `awaiting_information`.
- Demo data is synthetic only; demo passwords are generated at seed time, never committed.

## Review Focus

- Two engineers edit the same report → second save gets 409 and the UI offers reload, no silent overwrite. Tasks 2, 8.
- Report Markdown containing `![x](http://169.254.169.254/latest/meta-data)` → PDF renders without any network request. Task 3.
- Report Markdown containing `<script>` → escaped in HTML and PDF. Task 3.
- A new route with an `{..._id}` path parameter is added without a cross-tenant test → the isolation test fails. Task 5.
- `delete-tenant` with a mistyped tenant name → refuses, deletes nothing. Task 6.

---

### Task 1: Report model and draft template

**Files:**
- Create: `backend/app/reports/{__init__,models,template}.py`, `backend/alembic/versions/0008_reports.py`
- Test: `backend/tests/test_report_template.py`

**Interfaces:**
- Consumes: `Incident`, `Investigation`, `BriefOutput`, `CitationSnapshot`, `number_citations` (M4 `app/investigations/render.py`).
- Produces:
  - `ReportStatus(StrEnum)`: `draft, approved`; model `Report` per spec §7 (`version: int = 1`), index `(tenant_id, incident_id)`.
  - `render_report_draft(incident: Incident, investigation: Investigation | None) -> str`:
    - `# Service report — {incident.title}`
    - `## Summary` — brief summary, else incident description.
    - `## Investigation` — `### Facts` (statements with `[n]`), `### Unverified hypotheses` (each prefixed `Unverified:` with confidence); "No investigation brief attached." when none.
    - `## Evidence` — `[n] filename — location`.
    - `## Actions taken` — `_To be completed by the engineer._`
    - `## Outstanding questions` — `missing_information` bullets, else `_None recorded._`
    - `## Resolution` — `incident.resolution`, else `_Not resolved yet._`

- [ ] **Step 1: Write failing tests** — with an investigation: all six `##` headings in order, hypotheses only under `### Unverified hypotheses`, evidence numbering matches facts; without: placeholder lines present; Summary never contains hypothesis text.
- [ ] **Step 2: Run** `uv run pytest tests/test_report_template.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(reports): report model and deterministic draft template"`

### Task 2: Report endpoints and approval

**Files:**
- Create: `backend/app/reports/{schemas,service,router}.py`
- Test: `backend/tests/test_reports_api.py`

**Interfaces:**
- Produces:
  - `ReportOut`: `id, incident_id, investigation_id, title, content_markdown, status, version, approved_by, approved_by_name, approved_at, created_by, created_at, updated_at`.
  - `POST /incidents/{incident_id}/reports` (EDIT) `{investigation_id?, title?}` → 201; investigation must belong to this incident (else 404) and be `succeeded` (else 422 `investigation_not_ready`); default title `"Service report — {incident.title}"` (≤ 200).
  - `GET /incidents/{incident_id}/reports` (VIEW), `GET /reports/{report_id}` (VIEW).
  - `PATCH /reports/{report_id}` (EDIT) `{version, title?, content_markdown? ≤ 200_000}` → `ReportOut` with `version + 1`.
  - `POST /reports/{report_id}/approve` (APPROVE) `{version}` → `ReportOut`; 409 `already_approved` / `version_conflict`.

- [ ] **Step 1: Write failing tests** — create from investigation contains its facts; foreign or failed investigation rejected; stale `version` → 409; editing approved → draft and approval cleared, audit `approval_revoked`; engineer approve → 403, reviewer → 200 with `approved_by_name`; author approving own report as reviewer → audit `self_approval: true`; approve twice → 409; other tenant → 404 on every route.
- [ ] **Step 2: Run** `uv run pytest tests/test_reports_api.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(reports): report crud with optimistic locking and approval"`

### Task 3: Markdown and PDF export

**Files:**
- Create: `backend/app/reports/export.py`, `backend/app/reports/report.css`
- Modify: `backend/app/reports/router.py`, `backend/Dockerfile` (add `libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core`)
- Test: `backend/tests/test_report_export.py`

**Interfaces:**
- Produces:
  - `export_markdown(report: Report, approver_name: str | None) -> str` — draft: `> **DRAFT — AI-assisted, not approved**\n\n` + content; approved: content + `\n\n---\n\nApproved by … UTC`.
  - `markdown_to_html(md: str) -> str` — `MarkdownIt("commonmark", {"html": False}).enable("table")`, wrapped in a full HTML document with `report.css` inlined.
  - `deny_fetcher(url: str, timeout: int = 10, ssl_context=None) -> dict` — always raises `ValueError(f"blocked resource: {url}")`.
  - `render_pdf(html: str) -> bytes` — `weasyprint.HTML(string=html, url_fetcher=deny_fetcher).write_pdf()`.
  - `GET /reports/{report_id}/export?format=md|pdf` → attachment `report-{slug(title)[:50]}-{str(id)[:8]}.{md|pdf}`, content types `text/markdown; charset=utf-8` / `application/pdf`; invalid format → 422.

- [ ] **Step 1: Write failing tests**

```python
def test_draft_banner(report_draft): assert export_markdown(report_draft, None).startswith("> **DRAFT — AI-assisted, not approved**")
def test_approved_footer(report_approved): assert "Approved by Rita Reviewer on 2026-12-01 12:00 UTC" in export_markdown(report_approved, "Rita Reviewer")
def test_raw_html_escaped(): assert "<script>" not in markdown_to_html("<script>alert(1)</script>")
def test_pdf_never_fetches(monkeypatch):
    calls = []
    monkeypatch.setattr(export, "deny_fetcher", lambda url, *a, **k: (calls.append(url), (_ for _ in ()).throw(ValueError()))[1])
    pdf = render_pdf(markdown_to_html("![x](http://169.254.169.254/latest)"))
    assert pdf.startswith(b"%PDF") and calls == ["http://169.254.169.254/latest"]
def test_export_endpoint_audits(client_as, report): ...   # read_only can export md + pdf; audit report.exported
```

- [ ] **Step 2: Run** `uv run pytest tests/test_report_export.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS; also `docker compose build api` succeeds.
- [ ] **Step 5: Commit** `git commit -am "feat(reports): markdown and pdf export with ssrf-safe rendering"`

### Task 4: Dashboard summary

**Files:**
- Create: `backend/app/dashboard/{__init__,router,schemas}.py`
- Test: `backend/tests/test_dashboard_api.py`

**Interfaces:**
- Produces: `GET /dashboard/summary` (VIEW) → `{open_incidents: int, high_severity_open: int, ingestion: {queued, processing, ready, failed: int}, recent_incidents: list[IncidentOut] (5), recent_investigations: list[{id, incident_id, incident_title, version, generation_status, created_at}] (5), recent_reports: list[{id, incident_id, title, status, updated_at}] (5)}` — soft-deleted incidents excluded everywhere.

- [ ] **Step 1: Write failing tests** — counts match fixtures (high = `high` or `critical` and open); other tenant's data never counted; deleted incidents excluded.
- [ ] **Step 2: Run** `uv run pytest tests/test_dashboard_api.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(dashboard): tenant summary endpoint"`

### Task 5: Tenant isolation test matrix

**Files:**
- Create: `backend/tests/test_tenant_isolation.py`

**Interfaces:**
- Consumes: every router.
- Produces:
  - Fixture `tenant_a_resources` → dataclass with `incident_id, source_id, investigation_id, report_id, membership_id` created in tenant A (demo corpus file, succeeded investigation via `CitingFakeProvider`, report).
  - `ROUTE_CASES: dict[tuple[str, str], tuple[Callable[[Res], str], dict | None]]` — `(METHOD, path template)` → (URL builder, JSON body or `None`); multipart upload to `/incidents/{incident_id}/sources` handled as a special case.
  - Attacker: `client_as(Role.tenant_admin, other_tenant)` (highest role, so 404 cannot be a permission artefact).

- [ ] **Step 1: Write the tests**

```python
def id_routes(app):
    return {(m, r.path) for r in app.routes if isinstance(r, APIRoute) and "{" in r.path for m in r.methods}

def test_every_id_route_is_covered(app):
    assert id_routes(app) - set(ROUTE_CASES) == set()

@pytest.mark.parametrize("case", sorted(ROUTE_CASES))
def test_cross_tenant_returns_404(case, attacker, tenant_a_resources):
    url, body = ROUTE_CASES[case][0](tenant_a_resources), ROUTE_CASES[case][1]
    r = attacker.request(case[0], url, json=body)
    assert r.status_code == 404, (case, r.status_code, r.text)

def test_lists_and_search_leak_nothing(attacker, tenant_a_resources): ...
    # GET /incidents, /sources, /audit-events, /dashboard/summary, /tenants/current/members,
    # POST /search {"query": "heartbeat"} → none of tenant A's IDs or filenames in any response
```

- [ ] **Step 2: Run** `uv run pytest tests/test_tenant_isolation.py -v` — expected: PASS if earlier milestones were correct; any failure is a real isolation bug — fix it in the owning module, then re-run.
- [ ] **Step 3: Commit** `git commit -am "test: route-by-route tenant isolation matrix"`

### Task 6: Tenant data export and deletion

**Files:**
- Modify: `backend/app/cli.py`, `backend/app/sources/storage.py` (add `list_keys(prefix: str) -> list[str]`, `delete_prefix(prefix: str) -> int` to the protocol and both implementations)
- Test: `backend/tests/test_tenant_lifecycle.py`

**Interfaces:**
- Produces:
  - `cogmory export-tenant --tenant-id ID --out PATH.zip` — zip with `tenant.json`, one `<table>.json` per tenant-owned table (incidents, source_documents, document_chunks without embeddings, investigations, investigation_feedback, reports, audit_events, llm_calls, memberships with user email/display name, no password hashes) and `files/{document_id}/{filename}` originals; audit `tenant.exported`.
  - `cogmory delete-tenant --tenant-id ID --confirm-name NAME` — exits 1 without changes unless `NAME` equals the tenant name; deletes rows in FK-safe order in one transaction (sessions and memberships of this tenant; users left with no memberships are deleted too), commits, then `storage.delete_prefix(f"{tenant_id}/")`; logs `tenant.deleted` with counts.

- [ ] **Step 1: Write failing tests** — export zip contains `incidents.json` with the incident and the original file bytes, and no `password_hash` anywhere; wrong confirm name → exit 1, row counts unchanged; correct → tenant A rows gone in every table, storage prefix empty, tenant B untouched, a user with memberships in both tenants still exists.
- [ ] **Step 2: Run** `uv run pytest tests/test_tenant_lifecycle.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(cli): tenant data export and deletion"`

### Task 7: Demo seed

**Files:**
- Modify: `backend/app/cli.py`
- Test: `backend/tests/test_seed_demo.py`

**Interfaces:**
- Produces: `cogmory seed-demo [--inline/--no-inline]` (idempotent):
  - Tenant "Northwind Logistics (demo)": `admin@demo.cogmory.test` (tenant_admin), `engineer@…` (engineer), `reviewer@…` (reviewer), `viewer@…` (read_only). Tenant "Other Co (demo)": `admin@other.cogmory.test`.
  - Passwords: `COGMORY_DEMO_PASSWORD` if set (required for e2e), else random per user; printed once; `must_change_password=False` for demo users.
  - Incident from `incident_2026_0142.md`: title "Intermittent robot-to-fleet communication after service deployment", severity `high`, status `investigating`, system `fleet-gateway`, assets `["AMR-03","AMR-07","AMR-15"]`, versions `{"fleet-gateway": "2.8.4"}`, timezone `Europe/Amsterdam`.
  - Uploads the five `seed/demo` files through `upload_source` (types: manual → `manual`, incident files → `incident`, deployment → `deployment`, events → `log`; `incident_2026_0142.md` linked to the incident); `--inline` (default) runs `run_ingestion` directly, else enqueues.
  - Re-running finds existing tenants/users/documents (by name, email, sha256) and changes nothing.

- [ ] **Step 1: Write failing test** — run twice via `CliRunner` → exactly 2 tenants, 5 users, 5 documents all `ready`, 1 incident.
- [ ] **Step 2: Run** `uv run pytest tests/test_seed_demo.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(cli): idempotent demo seed"`

### Task 8: Frontend — reports, dashboard, audit log, members

**Files:**
- Create: `frontend/src/pages/reports/ReportPage.tsx`, `frontend/src/components/reports/{ReportsTab,ReportEditor,ApprovalBar,ExportButtons}.tsx`, `frontend/src/pages/DashboardPage.tsx`, `frontend/src/pages/admin/{AuditLogPage,MembersPage}.tsx`, tests alongside
- Modify: `frontend/src/App.tsx` (`/`, `/reports/:id`, `/admin/audit`, `/admin/members`), `frontend/src/pages/incidents/IncidentDetailPage.tsx` (Reports tab), `frontend/src/api/schema.d.ts`

**Interfaces:**
- Produces:
  - Reports tab: list + "Create report" with an investigation picker (succeeded versions only) or none.
  - `ReportEditor`: Markdown textarea + live preview (`react-markdown`, no raw HTML); persistent "DRAFT — AI-assisted, not approved" banner while draft; Save sends `version`; 409 → dialog "This report changed since you opened it" with Reload; editing an approved report first asks "Editing will remove the approval. Continue?".
  - `ApprovalBar`: Approve (APPROVE only, draft only), shows approver and time when approved.
  - `ExportButtons`: Markdown, PDF (download via `GET …/export`).
  - Dashboard: cards for open and high-severity counts, ingestion status counts (failed links to `/sources?ingestion_status=failed`), recent incidents/briefs/reports.
  - Audit log (ADMIN): filterable, paged table.
  - Members (ADMIN): table; add member dialog showing the one-time temporary password with a copy button and "shown only once"; role select; deactivate toggle; server 409 `last_admin` message shown.

- [ ] **Step 1: Write failing tests** — 409 on save shows the reload dialog; approved report edit asks for confirmation first; Approve hidden for engineer; draft banner visible only while draft; members dialog shows the temporary password once; dashboard renders counts from MSW.
- [ ] **Step 2: Run** `pnpm vitest run` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pnpm vitest run && pnpm biome ci . && pnpm tsc --noEmit` — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(web): reports, dashboard, audit log, members"`

### Task 9: End-to-end demo, pilot documents

**Files:**
- Create: `frontend/e2e/demo.spec.ts`, `frontend/playwright.config.ts`, `docs/pilot-onboarding.md`, `docs/security-review.md`
- Modify: `.github/workflows/ci.yml` (job `e2e`: `docker compose up -d --build`, `docker compose exec api cogmory seed-demo`, `pnpm playwright test`, upload trace on failure)

**Interfaces:**
- E2E (fake providers, `COGMORY_DEMO_PASSWORD` set) covers spec §13 items 1–9:
  1. Engineer logs in.
  2. Creates incident "Robot comms drop — e2e".
  3. Uploads `incident_2026_0081.md`, `manual_communication_troubleshooting.md`, `robot_events.csv`, `deployment_2_8_4.json` to it.
  4. Waits until all four chips read "ready".
  5. Searches "heartbeat timeout" → a result from the manual is visible with a location.
  6. Builds a brief → status succeeded, at least one `[1]` chip resolves in the source panel.
  7. Facts and "Unverified hypotheses" are separate sections.
  8. Creates a report, edits "Actions taken", saves, logs in as reviewer, approves, exports Markdown — downloaded file contains "Approved by".
  9. Admin opens the audit log and sees `investigation.generated` and `report.approved`.
  (Item 10 is Task 5's pytest suite.)
- `docs/pilot-onboarding.md`: data-intake checklist (customer approval, sanitization of names/credentials/IPs, synthetic-first rehearsal), account setup with the CLI, baseline measurement template (per incident: minutes to find relevant information, minutes to write the report, engineer-rated relevance of top-5 results; before vs. with Cogmory), evaluation-case collection for hit@5, feedback review cadence.
- `docs/security-review.md`: one row per spec §11 bullet with status (done / pilot blocker / accepted risk) and evidence (test name or config); pilot blockers at minimum: malware scanner, vendor DPA/subprocessor list, EU region confirmation, TLS and encryption at rest in the target cloud.

- [ ] **Step 1: Write** `demo.spec.ts`.
- [ ] **Step 2: Run** `docker compose up -d --build && docker compose exec api cogmory seed-demo && cd frontend && pnpm playwright test` — expected: PASS (fix real bugs found, in their owning module).
- [ ] **Step 3: Write** the two documents.
- [ ] **Step 4: Verify** CI `e2e` job is green on a pushed branch.
- [ ] **Step 5: Commit** `git add frontend/e2e frontend/playwright.config.ts docs .github && git commit -m "test(e2e): demo flow; docs: pilot onboarding and security review"`
