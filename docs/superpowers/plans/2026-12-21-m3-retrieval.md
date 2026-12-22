# M3 Retrieval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tenant-scoped hybrid search (full-text + pgvector, fused with RRF) with filters and exact citation metadata, a synthetic demo corpus, and a hit@5 evaluation script.

**Architecture:** Two candidate retrievers share one filtered base query; a pure fusion function merges their rankings; a service assembles results with snippets and locations. The same `hybrid_search` is reused by M4 to build LLM context.

**Tech Stack:** M2 stack; PyYAML for evaluation cases.

**Spec:** `Cogmory_SPEC.md` v0.2 — §5 Search and retrieval, §2 success criteria (top-5), §7 DocumentChunk + vector index, §8 Search, §14 demo scenario.

**Depends on:** M2.

## Global Constraints

- Full-text: `english` config, `websearch_to_tsquery`, rank `ts_rank_cd`; top 50 candidates.
- Vector: cosine distance `<=>` on `embedding`; top 50 candidates; HNSW `vector_cosine_ops`.
- Fusion: Reciprocal Rank Fusion, `k = 60`, ranks 1-based; one result per chunk.
- Only documents with `ingestion_status = ready`; documents linked to an incident with `deleted_at` set are excluded; unlinked documents included.
- Filters: `source_types` (any of), `incident_id`, `system_name` (exact), `version` (exact), `uploaded_from`/`uploaded_to` (on `SourceDocument.created_at`), `tags` (any of, on the linked incident's tags).
- Query 1–1,000 chars after trimming; `limit` default 10, max 50.
- Snippet: plain text ≤ 300 chars; no HTML markup.
- Search permission: VIEW (includes `read_only`). Searches are not audited.
- Demo corpus is synthetic; it correlates the deployment with the errors but must **not** establish causation (spec §14).

## Review Focus

- Query of only stop words ("the and of") → keyword list empty, vector results still returned; no SQL error. Task 4.
- Query with tsquery syntax characters (`"E-4012" OR -AMR & |`) → no 500 (`websearch_to_tsquery` never raises). Task 2.
- Document still `processing` with some chunks embedded → never returned. Task 2.
- Chunk whose `embedding` is NULL in a `ready` document (should not happen) → excluded from vector list, still keyword-searchable. Task 2.
- Tenant B's chunk that matches the query better than everything in A → never returned to A. Task 2.

---

### Task 1: Vector index

**Files:**
- Create: `backend/alembic/versions/0005_chunk_vector_index.py`
- Test: `backend/tests/test_search_indexes.py`

**Interfaces:**
- Produces: index `ix_document_chunks_embedding_hnsw` = `CREATE INDEX ... ON document_chunks USING hnsw (embedding vector_cosine_ops)`; index `(tenant_id, document_id)` on `document_chunks`.

- [ ] **Step 1: Write failing test** — `select indexdef from pg_indexes where indexname='ix_document_chunks_embedding_hnsw'` contains `hnsw` and `vector_cosine_ops`.
- [ ] **Step 2: Run** `uv run pytest tests/test_search_indexes.py -v` — FAIL.
- [ ] **Step 3: Implement** the migration (`op.execute`, with downgrade).
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(search): hnsw vector index"`

### Task 2: Keyword and vector retrievers

**Files:**
- Create: `backend/app/search/{__init__,schemas,retrieval}.py`
- Test: `backend/tests/test_retrieval.py`

**Interfaces:**
- Produces:
  - `SearchFilters(BaseModel)`: fields per Global Constraints, all optional.
  - `SearchRequest(BaseModel)`: `query: str` (stripped, 1..1000), `filters: SearchFilters = SearchFilters()`, `limit: int = 10` (1..50).
  - `keyword_search(db, tenant_id: UUID, query: str, filters: SearchFilters, limit: int = 50) -> list[UUID]` — chunk IDs best first; ties broken by `chunk_id`.
  - `vector_search(db, tenant_id: UUID, vector: list[float], filters: SearchFilters, limit: int = 50) -> list[UUID]` — `embedding IS NOT NULL`, ordered by `embedding <=> :v`.
  - Private `_candidates(tenant_id, filters) -> Select` — joins `SourceDocument` (tenant + ready) and outer-joins `Incident` (exclude when `incident.deleted_at` is set).

- [ ] **Step 1: Write failing tests**

```python
def test_keyword_finds_error_code(db, tenant, user):
    doc = make_document(db, tenant, user, "manual.md", b"# Comms\n\nE-4012 means heartbeat timeout.\n")
    ids = keyword_search(db, tenant.id, "heartbeat timeout", SearchFilters())
    assert ids and db.get(DocumentChunk, ids[0]).document_id == doc.id

def test_tenant_isolation(db, tenant, other_tenant, user, other_user):
    make_document(db, other_tenant, other_user, "b.md", b"heartbeat timeout heartbeat timeout")
    assert keyword_search(db, tenant.id, "heartbeat", SearchFilters()) == []
    assert vector_search(db, tenant.id, FakeEmbedder().embed(["heartbeat"]).vectors[0], SearchFilters()) == []

def test_not_ready_excluded(...): ...           # make_document(ingest=False)
def test_deleted_incident_excluded(...): ...
@pytest.mark.parametrize("filters,expected", [...])   # each filter: source_types, incident_id, system_name, version, dates, tags
def test_filters(...): ...
def test_tsquery_syntax_does_not_raise(...): ...  # '"E-4012" OR -AMR & |'
def test_null_embedding_excluded_from_vector(...): ...
```

(`other_user` fixture = engineer in `other_tenant`; add to conftest.)

- [ ] **Step 2: Run** `uv run pytest tests/test_retrieval.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(search): keyword and vector retrievers with filters"`

### Task 3: Reciprocal Rank Fusion

**Files:**
- Create: `backend/app/search/fusion.py`
- Test: `backend/tests/test_fusion.py`

**Interfaces:**
- Produces: `rrf(rankings: Sequence[Sequence[UUID]], k: int = 60) -> list[tuple[UUID, float]]` — score = Σ 1/(k + rank); sorted by score desc, ties by first appearance across the inputs in order.

- [ ] **Step 1: Write failing test**

```python
def test_rrf_scores():
    a, b, c = uuid4(), uuid4(), uuid4()
    out = dict(rrf([[a, b], [b, c]]))
    assert out[b] == pytest.approx(1/62 + 1/61)
    assert out[a] == pytest.approx(1/61) and out[c] == pytest.approx(1/62)
    assert [x for x, _ in rrf([[a, b], [b, c]])] == [b, a, c]

def test_rrf_empty(): assert rrf([[], []]) == []
```

- [ ] **Step 2: Run** `uv run pytest tests/test_fusion.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(search): reciprocal rank fusion"`

### Task 4: Hybrid search service and endpoint

**Files:**
- Create: `backend/app/search/{service,router}.py`
- Test: `backend/tests/test_search_api.py`

**Interfaces:**
- Consumes: Tasks 2–3, `Embedder`.
- Produces:
  - `SearchResult(BaseModel)`: `chunk_id, document_id, filename, source_type, snippet, page_number, line_start, line_end, json_pointer, keyword_rank: int | None, vector_rank: int | None, score: float`.
  - `hybrid_search(db, tenant_id: UUID, request: SearchRequest, embedder: Embedder) -> list[SearchResult]` — embeds the query once; runs both retrievers; fuses; loads the top `limit` chunks with their documents in one query; snippet = `ts_headline('english', content, websearch_to_tsquery(...), 'StartSel="",StopSel="",MaxWords=45,MinWords=20')` when the chunk was a keyword hit, else the first 300 chars; collapse whitespace and cut to 300 chars.
  - `POST /search` (VIEW) body `SearchRequest` → `{"results": list[SearchResult]}`.

- [ ] **Step 1: Write failing tests** — result carries `filename`, `line_start`/`line_end` for Markdown and `page_number` for PDF; both ranks set for a chunk found by both; `limit=1` returns one; empty query and 1,001-char query → 422; `read_only` → 200; stop-word query still returns vector results; snippet contains no `<b>`.
- [ ] **Step 2: Run** `uv run pytest tests/test_search_api.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(search): hybrid search endpoint"`

### Task 5: Synthetic demo corpus and hit@5 evaluation

**Files:**
- Create: `seed/demo/manual_communication_troubleshooting.md`, `seed/demo/incident_2026_0081.md`, `seed/demo/deployment_2_8_4.json`, `seed/demo/robot_events.csv`, `seed/demo/incident_2026_0142.md`, `backend/eval/demo_cases.yaml`, `backend/app/search/eval.py`
- Test: `backend/tests/test_search_eval.py`

**Interfaces:**
- Produces:
  - Corpus content requirements (all fictional; company "Northwind Logistics", site "Hall B"):
    - **manual** (~120 lines, Markdown): fleet-gateway architecture; event codes table (`E-4012 COMM_HB_TIMEOUT`, `E-4013 COMM_TLS_HANDSHAKE_FAILED`, `E-2201 WIFI_ROAM_FAILED`); troubleshooting sections for Wi-Fi roaming, heartbeat timeouts, TLS certificates; read-only checks only (e.g. `fleetctl status --read-only`, reviewing AP roaming logs, comparing heartbeat settings).
    - **incident_2026_0081** (resolved, Markdown): AMR-07 and AMR-12 dropped intermittently after an access-point firmware update; `E-2201` and `E-4012`; resolved by restoring the AP roaming threshold; root cause confirmed by the AP vendor.
    - **deployment_2_8_4.json**: `{service: "fleet-gateway", version: "2.8.4", previous_version: "2.8.3", deployed_at: "2026-11-30T21:00:00Z", changes: ["heartbeat interval 5s -> 2s", "TLS library upgrade", "metrics endpoint added"], rollback_plan: "...", approved_by: "change board"}`.
    - **robot_events.csv** (~200 rows): `timestamp,robot_id,service_version,event_code,detail` from 2026-11-28 to 2026-12-03; `E-4012` events on AMR-03, AMR-07, AMR-15 both before (a few, on 2.8.3) and after (more, on 2.8.4) the deployment — correlation, not proof.
    - **incident_2026_0142** (current, open, Markdown): intermittent robot-to-fleet communication since 2026-12-01; affected robots; impact on picking throughput; no root cause known.
  - `demo_cases.yaml`: 8 cases `{query: str, relevant: [filename, ...]}` — e.g. `"heartbeat timeout E-4012"` → manual, events; `"robots disconnect after access point update"` → incident_2026_0081; `"what changed in fleet-gateway 2.8.4"` → deployment; `"AMR-07 communication errors December"` → events, incident_2026_0142; plus 4 more paraphrased cases.
  - `hit_at_k(results: list[list[str]], relevant: list[set[str]], k: int = 5) -> float` — fraction of cases where any of the top-k filenames is relevant.
  - CLI: `uv run python -m app.search.eval --tenant-id UUID --cases eval/demo_cases.yaml [--k 5]` — prints per-case hit/miss and the overall score; exit code 1 if below `--min` (default 0.8).

- [ ] **Step 1: Write failing tests**

```python
def test_hit_at_k():
    assert hit_at_k([["a", "b"], ["c"]], [{"b"}, {"x"}], k=5) == 0.5

def test_demo_corpus_meets_target(db, tenant, user):
    for p in sorted(Path("../seed/demo").iterdir()):
        make_document(db, tenant, user, p.name, p.read_bytes())
    cases = yaml.safe_load(Path("eval/demo_cases.yaml").read_text())
    results = [[r.filename for r in hybrid_search(db, tenant.id, SearchRequest(query=c["query"], limit=5), FakeEmbedder())] for c in cases]
    assert hit_at_k(results, [set(c["relevant"]) for c in cases]) >= 0.8

def test_corpus_does_not_state_causation():
    text = " ".join(p.read_text().lower() for p in Path("../seed/demo").iterdir())
    assert "caused by the 2.8.4" not in text and "root cause: deployment" not in text
```

- [ ] **Step 2: Run** `uv run pytest tests/test_search_eval.py -v` — FAIL.
- [ ] **Step 3: Write** the corpus, cases, and `eval.py`.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git add seed backend/eval backend/app/search/eval.py backend/tests/test_search_eval.py && git commit -m "feat(search): synthetic demo corpus and hit@5 evaluation"`

### Task 6: Frontend — search page

**Files:**
- Create: `frontend/src/pages/SearchPage.tsx`, `frontend/src/components/search/{SearchFilters,SearchResultItem}.tsx`, `frontend/src/lib/location.ts`, `frontend/src/lib/highlight.tsx`, tests alongside
- Modify: `frontend/src/App.tsx` (`/search`), `frontend/src/api/schema.d.ts`

**Interfaces:**
- Produces:
  - `formatLocation(r: { page_number?: number | null; line_start?: number | null; line_end?: number | null; json_pointer?: string | null }): string` → `"page 4"`, `"lines 20–59"`, `"line 7"`, `"JSON /changes/1"`, or `"whole document"`.
  - `<Highlight text query />` — splits `text` on case-insensitive query terms (regex-escaped) and wraps matches in `<mark>`; never uses `dangerouslySetInnerHTML`.
  - Search page: query box, filters (source types, system, version, date range, incident picker, tags), results with filename, type, location, snippet, Download link; state in URL.

- [ ] **Step 1: Write failing tests** — `formatLocation` cases above; `<Highlight text="<script>x</script> E-4012" query="e-4012" />` renders the script tag as literal text and one `<mark>`; submitting the form calls `POST /api/v1/search` with filters (MSW assertion).
- [ ] **Step 2: Run** `pnpm vitest run` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pnpm vitest run && pnpm biome ci . && pnpm tsc --noEmit` — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(web): search page with filters and citations"`
