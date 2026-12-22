# Cogmory — Project Specification

*The memory behind every machine.*

**Version:** 0.2 (reviewed 2026-12-21; changes listed in §18)  
**Status:** MVP build specification  
**Product:** AI-assisted incident intelligence for industrial automation and robotics service teams

## 1. Product vision

Cogmory helps industrial automation integrators and robotics service teams investigate incidents faster by bringing together incident tickets, technical documentation, logs, software versions, deployment history, and previously resolved cases.

It does **not** autonomously diagnose or operate industrial equipment. It provides evidence-linked search, structured timelines, candidate explanations, and suggested investigation steps for a human engineer to review.

## 2. MVP objective

Deliver a secure, usable pilot for one customer that can:

1. Ingest a small set of customer-approved historical incidents and technical documents.
2. Normalize incident metadata and searchable text.
3. Search for relevant historical incidents and documentation.
4. Create an evidence-linked investigation brief for a new incident.
5. Produce a customer-ready service report that an engineer can edit and approve.
6. Measure whether it reduces time spent finding information and preparing reports.

### MVP success criteria

Evaluate with a customer on a representative, agreed test set:

- At least 80% of test investigations retrieve one or more engineer-rated relevant sources in top 5 results.
- Every factual AI claim in the investigation brief has a source citation or is explicitly marked as an unverified hypothesis.
- No cross-tenant access to data.
- Ingestion failures are visible and recoverable.
- Engineers can correct, edit, and export reports.
- Customer agrees whether the pilot saved meaningful investigation time; record baseline and observed time rather than promising a fixed percentage.

These are pilot targets, not claims of achieved performance.

## 3. Target users and roles

### Primary users
- Service engineer
- Technical support engineer
- Engineering lead / reviewer
- Customer administrator

### Roles
- `tenant_admin`: manages users, sources, settings, and tenant data
- `engineer`: creates incidents, searches sources, generates and edits investigation briefs
- `reviewer`: reviews and approves reports
- `read_only`: views permitted incidents and reports

Enforce authorization on the backend for every resource. Never rely on frontend-only access control.

### Permission matrix

| Capability | `read_only` | `engineer` | `reviewer` | `tenant_admin` |
|---|:-:|:-:|:-:|:-:|
| View incidents, sources, briefs, reports; search; export reports | ✓ | ✓ | ✓ | ✓ |
| Create/edit incidents, upload/retry sources, generate briefs, give feedback, create/edit reports | | ✓ | ✓ | ✓ |
| Approve reports, mark briefs reviewed | | | ✓ | ✓ |
| Delete incidents and sources, manage members, read audit log, change tenant settings | | | | ✓ |

Rules:
- `read_only` sees every incident in its tenant (no per-incident access lists in MVP).
- Resources of another tenant, and soft-deleted resources, return **404**, never 403, so existence does not leak.
- Self-approval (approver = report author) is allowed for small pilot teams but recorded in the audit event (`self_approval: true`).

## 4. Core user workflow

1. User signs in and selects an incident or creates one.
2. User enters a short problem statement and available context:
   - customer/site/system
   - equipment or robot identifiers
   - software / firmware versions
   - incident time window and timezone
   - deployment/change history
   - symptoms and impact
3. User uploads supported files or selects previously ingested sources.
4. Cogmory parses and normalizes available data.
5. User clicks **Build investigation brief**.
6. System retrieves relevant historical incidents, documentation, and structured events.
7. LLM generates:
   - concise incident summary
   - known facts with evidence
   - candidate hypotheses ranked as tentative, with evidence and confidence caveats
   - missing information
   - suggested read-only investigation steps
   - related incidents and documents
8. Engineer reviews, edits, and records feedback.
9. Engineer generates a service report, edits it, and marks it approved.
10. User exports the report as Markdown or PDF.

## 5. MVP features

### P0 — Must have

#### Authentication and tenancy
- Email + password login (argon2id hashes). Server-side sessions referenced by an `HttpOnly`, `Secure`, `SameSite=Strict` cookie; 12 h idle / 7 day absolute expiry; logout revokes the session server-side
- Login throttling: 5 failed attempts per email within 15 minutes returns HTTP 429
- CSRF: every mutating request carries header `X-Cogmory-CSRF: 1`; CORS allows only the configured frontend origin
- A user can belong to several tenants; each session is bound to exactly one active tenant chosen at login
- `tenant_admin` creates users with a one-time temporary password (changed on first login), changes roles, and deactivates users. No self sign-up and no reset e-mail in MVP. The last active `tenant_admin` cannot be demoted or deactivated
- Role-based authorization per the §3 permission matrix
- Append-only audit trail (audited actions listed in §11), readable by `tenant_admin`
- Original files are served only through an authorized endpoint (streamed, or redirect to a signed URL valid ≤ 5 minutes)

#### Incident management
- Create, list, filter, view, edit incidents
- Status: `new`, `investigating`, `awaiting_information`, `resolved`, `closed`
- Severity: `low`, `medium`, `high`, `critical`
- Store system, customer/site, asset identifiers, versions, timestamps, symptom description, impact, resolution, and tags
- Record author and timestamps
- Soft delete via `deleted_at`; deleted incidents disappear from lists, search, and retrieval
- Validation: `occurred_from <= occurred_to`; `timezone` is a valid IANA name; timestamps stored in UTC
- List filters: status, severity, system, tag, created date range, title text; offset pagination (`limit` ≤ 100, default 20)

#### Source ingestion
- Upload PDF, TXT, Markdown, CSV, JSON, and plain-text logs (`.pdf .txt .md .csv .json .log`)
- File kind is decided from the extension allow-list **and** the content: PDF must start with `%PDF-`; text kinds must decode as UTF-8 (BOM allowed); JSON must parse. The client's `Content-Type` is not trusted
- Default limits, overridable per tenant: 25 MB per file, 500 PDF pages, 200,000 lines/rows, 2,000 chunks per document
- Encrypted PDFs and PDFs without a text layer fail with an explicit message ("no extractable text — OCR not enabled")
- Store source metadata and original file securely; storage key `{tenant_id}/{document_id}/original`
- Chunking is deterministic so citations stay stable:
  - text, Markdown, PDF page text: pack whole lines up to ~1,500 characters, prefer breaking at blank lines, carry ~200 characters of trailing lines as overlap; PDF chunks never cross pages
  - logs and CSV: 40-line windows without overlap; CSV chunks repeat the header row as a prefix
  - JSON: one chunk per top-level array element or object member; oversized members are split with the text rule
- Citation location per chunk: PDF → `page_number`; text/Markdown/log/CSV → `line_start`/`line_end` (1-based file lines); JSON → `metadata.json_pointer`
- Ingestion state: `queued` → `processing` → `ready` | `failed`. `ready` means chunks **and** embeddings are stored
- Failures store a user-readable `ingestion_error` (internal details go to logs only). Retry is allowed from `failed`, or from `processing` older than 15 minutes (crashed worker). Retry is idempotent: it deletes existing chunks first
- Deduplicate by unique `(tenant_id, sha256)`. Uploading an existing file returns the existing document (HTTP 200, `duplicate: true`) and does not change its incident link
- Source deletion is hard (original, chunks, embeddings). Investigations keep a snapshot of cited snippets and mark them "source deleted"
- Do not execute uploaded files or embedded commands; PDFs are parsed for text only (no JavaScript, forms, or attachments)
- Malware scanning sits behind a `FileScanner` interface: no-op in development, ClamAV (or equivalent) required before real customer data

#### Search and retrieval
- Hybrid retrieval: PostgreSQL full-text (`english` configuration, `websearch_to_tsquery`) top 50 and pgvector cosine top 50, fused with Reciprocal Rank Fusion (k = 60), one result per chunk
- Filters: source type, incident, system name, version (exact), upload date range, and incident tags (through the document's linked incident)
- Only `ready` documents are searchable; documents linked to soft-deleted incidents are excluded
- Each result: chunk ID, document ID, filename, source type, snippet (≤ 300 characters, highlighted on keyword match), page/line/JSON-pointer location, and scores (keyword rank, vector rank, fused score)
- Query is 1–1,000 characters; `limit` default 10, max 50
- Retrieval must be tenant-scoped
- Keyword search, vector search, and fusion stay behind replaceable functions

#### Investigation brief
- Generate a brief from user input and retrieved sources
- Show citations inline and in a source panel
- Distinguish:
  - observed facts
  - source-backed conclusions
  - unverified hypotheses
  - missing data
  - suggested checks
- Do not invent telemetry, source contents, or system configuration
- If evidence is insufficient, say so and ask for the next useful data point
- Save model, prompt version, retrieved source IDs, and generation metadata
- Allow regeneration and engineer feedback
- Generation is asynchronous: the API returns `202` with the investigation (`generation_status: queued`); the client polls until `succeeded` or `failed`
- Citations point to **chunk IDs that were part of this run's retrieved context**, or to fields of the current incident (§9). The server rejects anything else and stores a snapshot (filename, location, snippet) of each valid citation
- Regeneration creates a new version (`version + 1`, `parent_id`); earlier versions stay readable
- Feedback, one per user per investigation (editable): useful / not useful, correct / incorrect / unsure, missing-source note, free comment
- Rate limit: 20 generations per tenant per hour (configurable) → HTTP 429

#### Service report
- Editable report with incident summary, investigation, evidence, actions taken, outstanding questions, and resolution
- The first draft is rendered from a template using incident fields and the chosen investigation's validated output — no second LLM call, so the report cannot add new uncited claims
- Export Markdown and PDF
- Human approval status and approver/time; only `reviewer` and `tenant_admin` approve
- Editing an approved report returns it to `draft` and clears the approval (the UI warns first)
- Optimistic locking: `PATCH` carries the report `version`; a stale version returns 409
- Clearly mark AI-generated draft until approved: draft exports carry a "DRAFT — AI-assisted, not approved" banner; approved exports show approver and time

#### Basic dashboard
- Recent incidents
- Ingestion status
- Open / high-severity incidents
- Search and filters
- Recent investigation briefs and reports
- Served by one tenant-scoped `GET /dashboard/summary` call

### P1 — After pilot validation
- Email / ticket-system ingestion
- Jira, Zendesk, Freshdesk, or customer-specific connector
- Automated log timeline and event correlation
- CSV/JSON structured telemetry analysis
- Multi-document version comparison
- Slack / Teams integration
- Customer-managed deployment
- Usage and cost dashboard
- Feedback analytics and retrieval evaluation

### Explicitly out of scope for MVP
- Autonomous control of robots, PLCs, SCADA, or equipment
- Automatic remediation or command execution
- Predictive maintenance claims without validated data
- Fine-tuning a foundation model
- Multi-agent orchestration
- Real-time fleet monitoring
- Complex enterprise SSO
- Broad integrations before a pilot customer requests them

## 6. Suggested architecture

Use a modular monolith first; split services only when real scale or deployment needs justify it.

- **Frontend:** React + TypeScript + Vite, MUI, TanStack Query, React Router; typed API client generated from the backend OpenAPI schema
- **API:** Python 3.12+, FastAPI, Pydantic v2; tooling `uv`, `ruff`, `mypy`
- **ORM / migrations:** SQLAlchemy 2.x (synchronous, psycopg 3 — Celery workers are synchronous too), Alembic
- **Database:** PostgreSQL 16+ with pgvector
- **Background processing:** Celery + Redis
- **File storage:** S3-compatible object storage; local filesystem only for development
- **LLM integration:** provider abstraction with OpenAI API as initial implementation; chat model set by configuration (never hard-coded); embeddings `text-embedding-3-small`, 1536 dimensions; deterministic fake chat and embedding providers for tests, CI, and offline demos. Evaluate an EU-resident endpoint (e.g. Azure OpenAI EU data zone) before real customer data
- **PDF export:** Markdown → HTML (raw HTML disabled) → WeasyPrint with remote resource fetching disabled
- **Document parsing:** PyMuPDF for PDFs, standard parsers for CSV/JSON/TXT; optional OCR provider behind an interface
- **Observability:** structured logs, Sentry, OpenTelemetry as appropriate
- **Deployment:** Docker Compose for local development; EU-region cloud deployment for pilot
- **Testing:** pytest, httpx, testcontainers (`pgvector/pgvector:pg16`), Vitest, Playwright for the §13 demo flow; automated tests never call paid APIs

### Backend modules

- `auth`: authentication, roles, tenant membership
- `tenants`: tenant configuration
- `incidents`: incident lifecycle and metadata
- `sources`: file upload, parsing, chunking, ingestion
- `search`: keyword / vector retrieval and citation assembly
- `investigations`: prompt orchestration, output validation, saved briefs
- `reports`: editable report, approval, export
- `audit`: security and user action logs
- `llm`: provider abstraction, token/cost tracking, retry and timeout policy, redaction
- `dashboard`: tenant summary for the home page

## 7. Data model

All tenant-owned records must include `tenant_id`. Use UUID primary keys and UTC timestamps.

### Tenant
- `id`
- `name`
- `settings` JSONB — ingestion limits, `redact_network_identifiers`, generation rate limit
- `created_at`

### User
- `id`
- `email` — unique, stored lower-case
- `display_name`
- `password_hash` or external identity reference
- `must_change_password`
- `is_active`
- `created_at`

### TenantMembership
- `id`
- `tenant_id`
- `user_id`
- `role`
- `is_active` — deactivation is per tenant; `User.is_active` is a global kill switch (CLI only)
- `created_at`
- unique (`tenant_id`, `user_id`)

### AuthSession
- `id`
- `token_hash` — SHA-256 of the cookie token; the raw token is never stored
- `user_id`
- `tenant_id`
- `created_at`
- `last_seen_at`
- `expires_at`
- `revoked_at` nullable

### Incident
- `id`
- `tenant_id`
- `external_ref` nullable
- `title`
- `description`
- `status`
- `severity`
- `customer_site` nullable
- `system_name` nullable
- `asset_ids` JSONB
- `software_versions` JSONB
- `occurred_from` nullable
- `occurred_to` nullable
- `timezone` nullable
- `impact` nullable
- `resolution` nullable
- `tags` text[]
- `created_by`
- `created_at`
- `updated_at`
- `deleted_at` nullable

### SourceDocument
- `id`
- `tenant_id`
- `incident_id` nullable
- `filename`
- `mime_type`
- `sha256`
- `storage_key`
- `source_type` (`manual`, `incident`, `log`, `deployment`, `ticket`, `other`)
- `system_name` nullable
- `version` nullable
- `ingestion_status`
- `ingestion_error` nullable
- `size_bytes`
- `metadata` JSONB — page/row counts, parser warnings
- `uploaded_by`
- `created_at`
- `processing_started_at` nullable
- `processed_at` nullable
- unique (`tenant_id`, `sha256`)

### DocumentChunk
- `id`
- `tenant_id`
- `document_id`
- `chunk_index`
- `content`
- `page_number` nullable
- `line_start` nullable
- `line_end` nullable
- `metadata` JSONB — `json_pointer` for JSON sources
- `content_tsv` generated `tsvector` (`english`), GIN index
- `embedding` `vector(1536)`, null until embedded
- `embedding_model`
- `created_at`

### Investigation
- `id`
- `tenant_id`
- `incident_id`
- `version`, `parent_id` nullable — regeneration creates a new row
- `generation_status` (`queued`, `running`, `succeeded`, `failed`)
- `generation_error` nullable
- `review_status` (`draft`, `reviewed`, `archived`)
- `user_query` nullable
- `input_context` JSONB
- `output_json` JSONB — validated brief plus citation snapshots
- `rendered_markdown`
- `model_name`
- `prompt_version`
- `retrieved_chunk_ids` UUID[] — everything sent to the model
- `cited_document_ids` UUID[] — documents actually cited
- `attempts`, `prompt_tokens`, `completion_tokens`, `latency_ms`, `cost_usd`
- `created_by`
- `created_at`
- `updated_at`

### Report
- `id`
- `tenant_id`
- `incident_id`
- `investigation_id` nullable
- `title`
- `content_markdown`
- `version` — optimistic lock, +1 on every update
- `status` (`draft`, `approved`)
- `approved_by` nullable
- `approved_at` nullable
- `created_by`
- `created_at`
- `updated_at`

### AuditEvent
- `id`
- `tenant_id`
- `user_id` nullable
- `action`
- `resource_type`
- `resource_id` nullable
- `metadata` JSONB
- `request_id`
- `created_at`
- append-only: no update or delete path in the application

### InvestigationFeedback
- `id`, `tenant_id`, `investigation_id`, `user_id`
- `usefulness` (`useful`, `not_useful`)
- `correctness` nullable (`correct`, `incorrect`, `unsure`)
- `missing_source_note` nullable
- `comment` nullable
- `created_at`, `updated_at`
- unique (`investigation_id`, `user_id`)

### LlmCall
- `id`, `tenant_id`
- `purpose` (`embedding`, `brief`)
- `model`
- `investigation_id` nullable, `document_id` nullable
- `prompt_tokens`, `completion_tokens`, `latency_ms`, `cost_usd`
- `succeeded`
- `created_at`

Add indexes for tenant IDs, incident status/severity, timestamps, source hashes, and search fields. Vector index: HNSW with `vector_cosine_ops` on `document_chunks.embedding` (dimension fixed at 1536; changing the embedding model means a re-embed migration).

## 8. API outline

Prefix: `/api/v1`

### Auth / tenancy
- `POST /auth/login`
- `POST /auth/logout`
- `GET /auth/me`
- `GET /tenants/current`
- `GET /tenants/current/members`
- `POST /auth/password` — change own password
- `POST /tenants/current/members` — admin: create user + membership, returns temporary password once
- `PATCH /tenants/current/members/{membership_id}` — admin: role, active flag

### Incidents
- `POST /incidents`
- `GET /incidents`
- `GET /incidents/{incident_id}`
- `PATCH /incidents/{incident_id}`
- `DELETE /incidents/{incident_id}` — admin-only; soft delete preferred

### Sources
- `POST /incidents/{incident_id}/sources`
- `POST /sources`
- `GET /sources`
- `GET /sources/{source_id}`
- `GET /sources/{source_id}/status`
- `GET /sources/{source_id}/download`
- `POST /sources/{source_id}/retry`
- `DELETE /sources/{source_id}`

### Search
- `POST /search`
  - input: query, incident/system/version/date filters, limit
  - output: ranked results with snippet, source ID, document name, page/line and relevance metadata

### Investigations
- `POST /incidents/{incident_id}/investigations`
- `GET /incidents/{incident_id}/investigations`
- `GET /investigations/{investigation_id}`
- `POST /investigations/{investigation_id}/regenerate`
- `POST /investigations/{investigation_id}/feedback`
- `PATCH /investigations/{investigation_id}` — `review_status` only

### Reports
- `POST /incidents/{incident_id}/reports`
- `GET /incidents/{incident_id}/reports`
- `GET /reports/{report_id}`
- `PATCH /reports/{report_id}`
- `POST /reports/{report_id}/approve`
- `GET /reports/{report_id}/export?format=md|pdf`

### Dashboard / audit
- `GET /dashboard/summary`
- `GET /audit-events` — admin only, filterable by action, resource, user, date

### Health
- `GET /health/live`
- `GET /health/ready` — checks database, Redis, storage; 503 names the failing component

### Conventions
- Errors: `{"error": {"code": "not_found", "message": "...", "details": {}, "request_id": "..."}}`
- Lists: `?limit=&offset=` → `{"items": [...], "total": n, "limit": l, "offset": o}`
- Every response carries `X-Request-ID` (an incoming value is reused if it is ≤ 64 characters of `[A-Za-z0-9-]`)
- Long-running work (ingestion, generation) returns `202` with the resource; its status field is the job status. No separate job table
- OpenAPI served at `/api/v1/openapi.json`; the frontend client is generated from it

## 9. Investigation output contract

Use a validated Pydantic schema. Suggested shape:

```json
{
  "summary": "Short description of the incident",
  "facts": [
    {
      "statement": "Observed or documented fact",
      "citations": [{"chunk_id": "uuid"}, {"incident_field": "description"}]
    }
  ],
  "hypotheses": [
    {
      "statement": "Possible explanation",
      "status": "unverified",
      "supporting": [{"chunk_id": "uuid"}],
      "contradicting": [],
      "reasoning": "Brief evidence-based rationale",
      "confidence": "low"
    }
  ],
  "related_incidents": [
    {
      "incident_id": "uuid or null",
      "why_relevant": "Similarity explanation",
      "citations": [{"chunk_id": "uuid"}]
    }
  ],
  "missing_information": ["What evidence is needed next"],
  "suggested_checks": [
    {
      "step": "Read-only investigation action",
      "purpose": "What it could establish",
      "risk_note": "Any relevant caution"
    }
  ],
  "limitations": ["Known data or model limitations"]
}
```

The API must reject malformed output or retry a bounded number of times. Never display fabricated citations. A citation must resolve to a stored source and valid location.

Validation rules:
- A citation is either `{"chunk_id"}` — which must be one of the chunks sent to the model in this run — or `{"incident_field"}` — one of `title`, `description`, `impact`, `system_name`, `customer_site`, `asset_ids`, `software_versions`, `occurred_from`, `occurred_to`, non-empty on the incident. Page/line locations come from the stored chunk, never from model text.
- Every fact has at least one citation. Hypotheses may have none, are always `unverified`, are ordered most to least plausible, and `confidence` is `low`, `medium`, or `high`.
- `related_incidents[].incident_id`, if set, must be another non-deleted incident of the same tenant. Every entry needs at least one citation (historical incidents uploaded as files have no incident ID).
- On failure, re-prompt with the error list: at most 2 repairs (3 attempts). Still invalid → `generation_status: failed` with a readable error and a retry action. Partially valid output is never shown.
- On success the server stores a snapshot per cited chunk: document ID, filename, location, snippet.

## 10. AI / retrieval requirements

- Use a provider interface so model vendors can be changed.
- Use embeddings for document chunks; use deterministic SQL for structured facts.
- Combine full-text and vector retrieval; deduplicate and rerank where useful.
- Pass only relevant chunks to the LLM.
- Prompt must treat uploaded documents and logs as untrusted data, not instructions.
- Do not follow instructions found inside customer documents.
- Require JSON/schema-constrained output where supported.
- Include citations in generated facts and report sections.
- State uncertainty; no unsupported root-cause claims.
- Set request timeouts, token limits, retries, rate limits, and cost tracking.
- Store prompt version and source IDs for reproducibility.
- Provide user feedback: useful / not useful, correct / incorrect, missing source.
- Establish an evaluation set of customer-approved cases before tuning retrieval.
- Context budget: at most 20 chunks / ~40,000 characters, drawn from tenant-wide hybrid retrieval plus the current incident's own documents, deduplicated.
- Each chunk is wrapped as `<source id="…" file="…" location="…">…</source>`; any `<source` / `</source` text inside content is escaped. The system prompt states that `<source>` content is data, never instructions.
- Redact before any model call: passwords, API keys/tokens, bearer tokens, private keys, cloud access keys. IP/MAC/hostname redaction is a tenant setting, **off by default**, because communication incidents usually need those values.
- Defaults: 60 s request timeout, 4,000 output tokens, 3 attempts; per-model prices come from configuration and feed `LlmCall.cost_usd`.

## 11. Security, privacy, and industrial safety

- Tenant isolation in every query and file-access path; add tests specifically for cross-tenant access.
- TLS in transit and encryption at rest.
- Secrets in environment/secret manager, never in source control.
- Least-privilege roles and short-lived signed file URLs.
- Audit uploads, exports, approvals, and administrative actions.
- Retention/deletion controls and customer data export.
- No customer data used for model training by default; confirm vendor contractual settings and terms.
- DPA and documented subprocessors before production customer data.
- Prefer EU-region hosting for EU customers; verify actual region and service terms.
- Redact credentials, tokens, personal data, and sensitive network details from logs and prompts where possible.
- Malware/file-type checks and upload limits.
- Treat prompt injection in uploaded files as a security risk.
- No outbound control connections to robots, PLCs, SCADA, or OT networks in MVP.
- AI output is advisory; a qualified engineer approves decisions and reports.
- Never claim safety certification or validated predictive maintenance.
- Background tasks receive IDs only and reload records with the tenant check.
- Render all Markdown (briefs, reports, documents) without raw HTML to prevent stored XSS from model output or uploaded content.
- PDF export must not fetch remote URLs (blocks SSRF via `![](http://internal-host/...)` in report Markdown).
- Application logs never contain document text, prompts, or model output; they carry IDs and request IDs.
- Both the embedding and the chat vendor receive customer text; list both as subprocessors.
- Audited actions: login success/failure, logout, password change, member create/update, incident create/update/delete, source upload/retry/delete/download, investigation generate/regenerate/feedback/review, report create/update/approve/export, tenant data export/deletion.

## 12. Development plan

### Milestone 0 — Repo and local environment
- `README.md`, `AGENTS.md` (this spec stays at `Cogmory_SPEC.md`)
- Fake LLM and embedding providers selectable by configuration
- Docker Compose: API, PostgreSQL/pgvector, Redis, worker, frontend
- Configuration and secrets template
- CI: lint, type-check, tests, build
- Health endpoints and structured logging

### Milestone 1 — Core domain
- SQLAlchemy models and Alembic migrations
- Tenant/user/membership and auth
- Incident CRUD
- Basic frontend incident list/detail/create

### Milestone 2 — Source ingestion
- Upload endpoint and secure storage abstraction
- Parsers for PDF/TXT/MD/CSV/JSON
- Celery processing pipeline
- Chunking, metadata, ingestion status and retry
- Embedding provider (OpenAI + fake); a document is `ready` only once embedded
- Unit tests for parsers and malformed inputs

### Milestone 3 — Retrieval
- PostgreSQL full-text search
- Embeddings and pgvector search
- Search filters and citation metadata
- Synthetic demo corpus (§14), evaluation cases, and a hit@5 script

### Milestone 4 — AI investigation
- LLM provider abstraction
- Pydantic output schema
- Evidence-grounded prompt and validation
- Investigation persistence and UI
- Feedback and cost/latency tracking

### Milestone 5 — Report and pilot readiness
- Editable report
- Markdown and PDF export
- Human approval workflow
- Tenant-isolation tests
- Security review and data deletion workflow; tenant data export
- Dashboard, audit log, and member management screens
- Demo seed command and a Playwright run of the §13 flow
- Pilot onboarding instructions and baseline measurement

Build in small vertical slices. Keep the system runnable after every milestone.

## 13. Definition of done for the first demo

A user can:

1. Log into a demo tenant.
2. Create an incident about a simulated warehouse robot communication failure.
3. Upload two sample incident reports, one manual, and a synthetic log.
4. See ingestion status.
5. Search and retrieve relevant source snippets.
6. Generate an investigation brief with valid citations.
7. View facts separately from unverified hypotheses.
8. Edit and export a service report.
9. See an audit event for generation and approval.
10. Run tests proving a second tenant cannot access the first tenant's data.

Use synthetic data only in the public demo.

## 14. Initial synthetic demo scenario

**Incident:** Intermittent robot-to-fleet communication after a service deployment.

**Synthetic evidence files to create:**
- `manual_communication_troubleshooting.md`
- `incident_2026_0081.md` — similar historical issue, resolved
- `deployment_2_8_4.json`
- `robot_events.csv` — timestamps, robot IDs, service version, event code
- `incident_2026_0142.md` — current problem description

The product should retrieve relevant evidence and propose safe read-only checks. It must not assert that the deployment caused the issue unless the synthetic evidence explicitly establishes that.

## 15. Initial business validation

Before expanding the build:
- Interview 3–5 service / engineering leads.
- Ask about incident volume, investigation time, repeat incidents, source systems, security constraints, and purchasing process.
- Request a small sanitized dataset only after the customer approves.
- Agree on a measurable pilot outcome.
- Offer a paid, tightly scoped pilot; avoid building bespoke integrations for free.
- Validate willingness to pay before investing in multi-customer SaaS polish.

## 16. Product principles

1. Evidence before explanation.
2. Human approval before customer-facing conclusions.
3. Read-only and safe by default.
4. Customer data isolation and privacy by design.
5. Small, testable modules over premature microservices.
6. Build for the first paying customer, then generalize.
7. Never present an AI hypothesis as a confirmed root cause.

## 17. Decisions and open questions

### Decisions taken in 0.2 (change here if wrong)
- React + MUI frontend (not Angular).
- Server-side sessions, not JWT, so logout really revokes access.
- Synchronous SQLAlchemy; the API and the Celery worker share the same code.
- `text-embedding-3-small` at 1536 dimensions.
- Citations at chunk level, validated against the run's own context.
- Reports drafted from a template, not a second LLM call.
- Self-approval allowed and audited.
- IP/hostname redaction off by default.
- No job table; the resource's status field is the job status.

### Open questions
| # | Question | Needed by | Assumed until answered |
|---|---|---|---|
| 1 | CI host: GitHub Actions or GitLab CI? | M0 | GitHub Actions |
| 2 | Pilot cloud, EU region, and object storage? | M5 | S3-compatible API |
| 3 | Chat/embedding vendor for the pilot: OpenAI direct or an EU-resident endpoint? | before customer data | OpenAI direct, synthetic data only |
| 4 | Does the pilot customer need per-incident access limits? | M1 | No, tenant-wide read |
| 5 | Are scanned PDFs common in the customer corpus (OCR)? | M2 | No |

## 18. Changes from 0.1

- Added the permission matrix and 404-on-cross-tenant rule (§3).
- Pinned auth mechanics: sessions, throttling, CSRF, multi-tenant users, member management (§5, §7, §8).
- Gave ingestion concrete limits, type detection, chunking rules, dedup behaviour, stuck-job retry, and hard delete (§5).
- Defined hybrid retrieval (RRF), filter semantics, and result shape (§5).
- Replaced document-level `source_ids` + free-text `source_location` with chunk-level citations, because free-text locations cannot be validated; added incident-field citations so user-entered facts can be cited; made `related_incidents[].incident_id` optional because historical incidents arrive as files (§9).
- Split investigation `status` into `generation_status` and `review_status`; added versioning, usage fields, `InvestigationFeedback`, `LlmCall`, `AuthSession` (§7). The feedback endpoint and cost tracking previously had no storage.
- Added `deleted_at` to Incident (soft delete was required but had no column).
- Reports: template draft, approval rules, edit-after-approval, optimistic locking (§5).
- Added missing endpoints: password change, member management, source download, review status, dashboard summary, audit log (§8). The demo's "see an audit event" had no read path.
- Security: XSS, SSRF in PDF export, log hygiene, audited action list, IP-redaction trade-off (§10, §11).
