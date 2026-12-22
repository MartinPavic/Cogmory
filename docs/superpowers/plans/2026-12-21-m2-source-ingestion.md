# M2 Source Ingestion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Engineers upload PDF/TXT/MD/CSV/JSON/log files; a Celery worker extracts text into citable chunks with embeddings; ingestion status, errors, retry, download, and deletion are visible in the UI.

**Architecture:** Upload validates kind and size, stores the original under `{tenant_id}/{document_id}/original`, inserts a `queued` row, commits, then enqueues `sources.ingest`. The worker runs a pure pipeline (`extract` → chunks → embeddings) and writes status. Storage, embedder, and task queue are protocols with real and fake implementations.

**Tech Stack:** M1 stack + PyMuPDF, boto3 (moto in tests), pgvector (SQLAlchemy type), openai SDK.

**Spec:** `Cogmory_SPEC.md` v0.2 — §5 Source ingestion, §7 Tenant.settings/SourceDocument/DocumentChunk, §8 Sources, §11.

**Depends on:** M1.

## Global Constraints

- Allowed extensions: `.pdf .txt .md .csv .json .log`. PDF head must start with `%PDF-`; text kinds must not contain NUL in the first 1024 bytes; full text must decode as UTF-8 (BOM allowed).
- Default limits (overridable in `Tenant.settings`): `max_file_bytes=26_214_400`, `max_pdf_pages=500`, `max_lines=200_000`, `max_chunks=2_000`.
- Chunking: prose = whole lines up to 1,500 chars, prefer cutting at a blank line, ~200 chars of trailing lines as overlap, PDF chunks never cross pages; logs/CSV = 40-line windows, CSV header prefixed to every chunk; JSON = one chunk per top-level element/member, oversized ones split with the prose rule.
- Locations: PDF → `page_number`; text/md/log/csv → 1-based `line_start`/`line_end` of the physical file; JSON → `metadata["json_pointer"]` (RFC 6901).
- Status: `queued → processing → ready | failed`; `ready` requires every chunk embedded.
- Retry allowed when `failed`, or `processing` with `processing_started_at` older than 15 min; else 409 `not_retryable`.
- Dedup: unique `(tenant_id, sha256)`; duplicate upload → 200 with existing document and `duplicate: true`; incident link unchanged.
- Upload/retry: EDIT. Delete: ADMIN (hard delete of object, chunks, row). Download: VIEW, served as `application/octet-stream` attachment with `X-Content-Type-Options: nosniff`.
- Embeddings: `text-embedding-3-small`, 1536 dimensions; batches of 64.
- User-visible `ingestion_error` never contains stack traces or internal paths.
- Audit: `source.uploaded`, `source.retried`, `source.deleted`, `source.downloaded`.

## Review Focus

- File named `.pdf` that is actually text → 422 `unsupported_file` at upload. Task 3.
- Same file uploaded twice at the same moment → one row; the loser of the unique-constraint race returns the winner's document. Task 6.
- Windows-1252 log file → `failed` with "file is not valid UTF-8 text", worker does not crash. Task 4.
- Retry while still `processing` and fresh → 409; after 15 min → accepted. Task 6.
- CSV row whose quoted field spans two physical lines → chunk line numbers still match physical file lines (CSV is windowed by physical lines, not parsed records). Task 4.

---

### Task 1: Storage abstraction

**Files:**
- Create: `backend/app/sources/storage.py`
- Modify: `backend/app/health/router.py` (add `storage` readiness check)
- Test: `backend/tests/test_storage.py`

**Interfaces:**
- Produces:
  - `class Storage(Protocol)`: `put(key: str, fileobj: BinaryIO) -> None`; `open(key: str) -> BinaryIO`; `delete(key: str) -> None` (missing key is not an error); `presigned_url(key: str, filename: str, ttl_s: int = 300) -> str | None`; `check() -> None`.
  - `LocalStorage(root: Path)` — raises `ValueError` for keys that are absolute or contain `..`; `presigned_url` returns `None`.
  - `S3Storage(bucket: str, client)` — presigned GET with `ResponseContentDisposition=attachment; filename*=UTF-8''<quoted>` and `ResponseContentType=application/octet-stream`.
  - `storage_key(tenant_id: UUID, document_id: UUID) -> str` → `f"{tenant_id}/{document_id}/original"`.
  - `get_storage() -> Storage` (from settings; dependency).

- [ ] **Step 1: Write failing tests** — local round trip; `put("../x", ...)` raises `ValueError`; delete missing key is a no-op; S3 round trip and presigned URL contain the bucket key (moto `mock_aws`).
- [ ] **Step 2: Run** `uv run pytest tests/test_storage.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(sources): storage abstraction (local, s3)"`

### Task 2: Source models, tenant settings

**Files:**
- Create: `backend/app/sources/models.py`, `backend/app/tenants/settings.py`, `backend/alembic/versions/0004_sources.py`
- Test: `backend/tests/test_source_models.py`

**Interfaces:**
- Produces:
  - `SourceType(StrEnum)`: `manual, incident, log, deployment, ticket, other`; `IngestionStatus(StrEnum)`: `queued, processing, ready, failed`.
  - `SourceDocument` per spec §7 (attribute `doc_metadata` for the `metadata` column), unique `(tenant_id, sha256)`, index `(tenant_id, ingestion_status)`.
  - `DocumentChunk` per spec §7: `content_tsv` = `Computed("to_tsvector('english', content)", persisted=True)` with GIN index; `embedding: Mapped[list[float] | None] = mapped_column(Vector(1536))`; `embedding_model: str | None`; `chunk_metadata` JSONB; unique `(document_id, chunk_index)`; FK `document_id` `ON DELETE CASCADE`.
  - `class TenantSettings(BaseModel)`: the four limits, `redact_network_identifiers: bool = False`, `generations_per_hour: int = 20`; `get_tenant_settings(db, tenant_id) -> TenantSettings` (stored JSONB merged over defaults; unknown keys ignored).

- [ ] **Step 1: Write failing tests** — same sha256 in one tenant → `IntegrityError`; same sha256 in two tenants OK; inserted chunk has non-null `content_tsv`; `get_tenant_settings` merges `{"max_chunks": 10}` and keeps other defaults.
- [ ] **Step 2: Run** `uv run pytest tests/test_source_models.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(sources): document and chunk models, tenant settings"`

### Task 3: File kind detection

**Files:**
- Create: `backend/app/sources/filetypes.py`
- Test: `backend/tests/test_filetypes.py`

**Interfaces:**
- Produces: `FileKind(StrEnum)`: `pdf, text, markdown, log, csv, json`; `class UnsupportedFile(Exception)` (user-readable message); `detect_kind(filename: str, head: bytes) -> FileKind`; `class ExtractionError(Exception)`; `decode_utf8(data: bytes) -> str` (strips BOM, raises `ExtractionError("file is not valid UTF-8 text")`).

- [ ] **Step 1: Write failing tests**

```python
@pytest.mark.parametrize("name,head,kind", [
    ("a.pdf", b"%PDF-1.7\n", FileKind.pdf), ("a.MD", b"# t", FileKind.markdown),
    ("a.log", b"2026-12-01 x", FileKind.log), ("a.csv", b"ts,id\n", FileKind.csv),
    ("a.json", b"{", FileKind.json), ("a.txt", b"hi", FileKind.text)])
def test_detects(name, head, kind): assert detect_kind(name, head) == kind

@pytest.mark.parametrize("name,head", [("a.pdf", b"hello"), ("a.exe", b"MZ"), ("a.txt", b"\x00\x01"), ("noext", b"x")])
def test_rejects(name, head):
    with pytest.raises(UnsupportedFile): detect_kind(name, head)

def test_decode_rejects_cp1252():
    with pytest.raises(ExtractionError, match="UTF-8"): decode_utf8("café".encode("cp1252"))

def test_decode_strips_bom(): assert decode_utf8(b"\xef\xbb\xbfhi") == "hi"
```

- [ ] **Step 2: Run** `uv run pytest tests/test_filetypes.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(sources): file kind detection"`

### Task 4: Extraction and chunking

**Files:**
- Create: `backend/app/sources/chunking.py`, `backend/app/sources/extract.py`
- Test: `backend/tests/test_chunking.py`, `backend/tests/test_extract.py`

**Interfaces:**
- Consumes: `FileKind`, `ExtractionError`, `decode_utf8`, `TenantSettings`.
- Produces:
  - `@dataclass ChunkDraft`: `content: str`, `page_number: int | None = None`, `line_start: int | None = None`, `line_end: int | None = None`, `metadata: dict = field(default_factory=dict)`.
  - `pack_lines(lines: list[str], first_line_no: int = 1, max_chars: int = 1500, overlap_chars: int = 200) -> list[ChunkDraft]`.
  - `window_lines(lines: list[str], first_line_no: int = 1, size: int = 40, prefix: str | None = None) -> list[ChunkDraft]` — `prefix` + `"\n"` prepended to content but not counted in line numbers.
  - `extract(kind: FileKind, data: bytes, limits: TenantSettings) -> list[ChunkDraft]`; raises `ExtractionError` with these exact messages: `"encrypted PDFs are not supported"`, `"PDF has {n} pages; limit is {max}"`, `"no extractable text — OCR not enabled"`, `"file has {n} lines; limit is {max}"`, `"document produces {n} chunks; limit is {max}"`, `"invalid JSON: {msg}"`, `"file is not valid UTF-8 text"`.

`pack_lines` algorithm (the signature does not determine it):
1. Accumulate lines into a buffer. If adding the next line would push the buffer past `max_chars`, emit the buffer — but if the buffer's second half contains a blank line, emit only up to and including the last blank line and keep the rest.
2. The next buffer starts with the emitted chunk's trailing lines whose combined length ≤ `overlap_chars`, never all of it (guarantees progress).
3. A single line longer than `max_chars` is hard-split into `max_chars` pieces that share its line number.
4. Whitespace-only chunks are dropped. `line_start`/`line_end` are physical line numbers.

Per kind: PDF via `pymupdf.open(stream=data, filetype="pdf")` — check `needs_pass`, page count, then `page.get_text("text")` per page → `pack_lines` with `page_number` set and line numbers `None`; all pages empty → no-text error. Text/markdown → `pack_lines`. Log → `window_lines`. CSV → `window_lines(lines[1:], first_line_no=2, prefix=lines[0])`. JSON → list: pointer `/{i}`; object: pointer `/{escaped key}`; scalar: pointer `""`; content `json.dumps(value, indent=2, ensure_ascii=False)`; content > 1,500 chars → `pack_lines` over its lines, each piece keeps the pointer, line numbers `None`. Check line limit before chunking, chunk limit after.

- [ ] **Step 1: Write failing tests**

```python
def test_pack_lines_numbers_and_overlap():
    lines = [f"line {i} " + "x" * 90 for i in range(1, 41)]   # ~100 chars each
    chunks = pack_lines(lines)
    assert chunks[0].line_start == 1 and len(chunks[0].content) <= 1500
    assert chunks[1].line_start <= chunks[0].line_end           # overlap
    assert chunks[-1].line_end == 40

def test_pack_lines_prefers_blank_line(): ...
def test_pack_lines_splits_giant_line(): ...  # one 4000-char line → 3 chunks, all line_start == line_end == 1

def test_csv_header_prefixed_and_line_numbers():
    data = ("ts,robot,code\n" + "".join(f"2026-12-01T00:{i:02d},AMR-{i},E-4012\n" for i in range(60))).encode()
    chunks = extract(FileKind.csv, data, TenantSettings())
    assert chunks[0].content.startswith("ts,robot,code\n")
    assert (chunks[0].line_start, chunks[0].line_end) == (2, 41)
    assert (chunks[1].line_start, chunks[1].line_end) == (42, 61)

def test_json_pointers():
    chunks = extract(FileKind.json, b'{"service": "fleet-gateway", "a/b": [1]}', TenantSettings())
    assert [c.metadata["json_pointer"] for c in chunks] == ["/service", "/a~1b"]

def test_pdf_pages(tmp_path):
    doc = pymupdf.open(); doc.new_page().insert_text((72, 72), "Heartbeat timeout E-4012"); doc.new_page().insert_text((72, 72), "Roaming")
    chunks = extract(FileKind.pdf, doc.tobytes(), TenantSettings())
    assert [c.page_number for c in chunks] == [1, 2]

def test_encrypted_pdf_rejected(): ...      # doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
def test_textless_pdf_rejected(): ...       # blank page → "no extractable text — OCR not enabled"
def test_page_limit(): ...                  # 3 pages, max_pdf_pages=2
def test_line_limit(): ...
def test_chunk_limit(): ...                 # max_chunks=1
def test_invalid_utf8_log(): ...            # cp1252 bytes → "file is not valid UTF-8 text"
def test_csv_multiline_quoted_field_keeps_physical_lines(): ...
```

- [ ] **Step 2: Run** `uv run pytest tests/test_chunking.py tests/test_extract.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(sources): text extraction and deterministic chunking"`

### Task 5: Embedding providers

**Files:**
- Create: `backend/app/llm/__init__.py`, `backend/app/llm/embeddings.py`
- Test: `backend/tests/test_embeddings.py`

**Interfaces:**
- Produces:
  - `@dataclass EmbeddingResult`: `vectors: list[list[float]]`, `prompt_tokens: int`.
  - `class EmbeddingError(Exception)`.
  - `class Embedder(Protocol)`: `model: str`; `dim: int`; `embed(texts: list[str]) -> EmbeddingResult`.
  - `FakeEmbedder(dim: int = 1536)` — tokens = `re.findall(r"\w+", text.lower())`; each adds 1.0 at `int(sha256(token).hexdigest()[:8], 16) % dim`; L2-normalized; empty text → unit vector at index 0; `prompt_tokens` = token count; `model = "fake-embedding"`.
  - `OpenAIEmbedder(client: openai.OpenAI, model: str = "text-embedding-3-small")` — batches of 64, 60 s timeout, SDK errors re-raised as `EmbeddingError`.
  - `get_embedder() -> Embedder` (settings-driven).

- [ ] **Step 1: Write failing tests** — fake is deterministic and unit length; cosine("heartbeat timeout robot", "robot heartbeat timeout error") > cosine(same, "invoice payment"); `OpenAIEmbedder` with a stub client splits 130 texts into calls of 64, 64, 2 and sums tokens; stub raising `openai.APIConnectionError` → `EmbeddingError`.
- [ ] **Step 2: Run** `uv run pytest tests/test_embeddings.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(llm): embedding providers (openai, fake)"`

### Task 6: Upload, list, status, download, retry, delete

**Files:**
- Create: `backend/app/core/tasks.py`, `backend/app/sources/{schemas,service,router,scanner}.py`, `backend/tests/fakes.py`
- Test: `backend/tests/test_sources_api.py`

**Interfaces:**
- Consumes: Tasks 1–3, `get_owned`, `record_audit`, `Principal`/`require`.
- Produces:
  - `class TaskQueue(Protocol)`: `enqueue_ingestion(document_id: UUID) -> None`; `enqueue_investigation(investigation_id: UUID) -> None`. `CeleryTaskQueue` uses `celery_app.send_task("sources.ingest" | "investigations.generate", args=[str(id)])`. `get_task_queue() -> TaskQueue`. `tests/fakes.py`: `RecordingQueue` with lists `ingestions`, `investigations`; conftest overrides `get_task_queue` with it and exposes fixture `queue`.
  - `class FileScanner(Protocol)`: `scan(fileobj: BinaryIO, filename: str) -> None`, raising `InfectedFile(message)`; `NoopScanner`; `get_file_scanner()` dependency (settings `file_scanner: Literal["noop"] = "noop"`; ClamAV is a pilot blocker tracked in M5's security review). Upload calls it before storing; `InfectedFile` → 422 `file_rejected`. Lives in `backend/app/sources/scanner.py`.
  - `SourceMeta(BaseModel)`: `source_type: SourceType = "other"`, `system_name: str | None` (≤ 200), `version: str | None` (≤ 100), `incident_id: UUID | None`.
  - `SourceOut`: `id, filename, mime_type, sha256, size_bytes, source_type, system_name, version, incident_id, ingestion_status, ingestion_error, uploaded_by, created_at, processed_at, chunk_count`; `UploadOut(SourceOut)` + `duplicate: bool`.
  - `upload_source(db, principal, file: UploadFile, meta: SourceMeta, storage: Storage) -> tuple[SourceDocument, bool]` — stream into `SpooledTemporaryFile` while hashing; over limit → 413 `file_too_large`; 0 bytes → 422 `empty_file`; `UnsupportedFile` → 422 `unsupported_file`; `meta.incident_id` checked with `get_owned`; existing `(tenant, sha256)` → `(existing, True)`; else insert, `storage.put`, flush; `IntegrityError` → rollback to savepoint and return the existing row. `filename` stored as the basename only, ≤ 255 chars.
  - Routes: `POST /sources` (multipart `file` + form fields of `SourceMeta`; 201 new / 200 duplicate), `POST /incidents/{incident_id}/sources` (same, incident forced), `GET /sources` (VIEW; filters `ingestion_status`, `source_type`, `incident_id`, `q` on filename; paged), `GET /sources/{source_id}`, `GET /sources/{source_id}/status` → `{ingestion_status, ingestion_error, processed_at}`, `GET /sources/{source_id}/download` (302 to presigned URL, else streamed), `POST /sources/{source_id}/retry` (EDIT; resets to `queued`, clears error, enqueues), `DELETE /sources/{source_id}` (ADMIN; 204; storage delete after commit).
  - Routers: commit, then `queue.enqueue_ingestion(doc.id)` only for new documents and retries.

- [ ] **Step 1: Write failing tests**

```python
def test_upload_queues_ingestion(client_as, queue):
    r = client_as(Role.engineer).post("/api/v1/sources", files={"file": ("m.md", b"# Manual\nE-4012")}, data={"source_type": "manual"})
    assert r.status_code == 201 and r.json()["ingestion_status"] == "queued"
    assert queue.ingestions == [UUID(r.json()["id"])]

def test_duplicate_returns_existing(client_as, queue): ...   # second upload → 200, duplicate true, same id, 1 queued
def test_pdf_extension_with_text_rejected(client_as): ...    # 422 unsupported_file
def test_too_large(client_as, db, tenant): ...               # tenant settings max_file_bytes=10 → 413
def test_empty_file(client_as): ...                          # 422 empty_file
def test_incident_of_other_tenant_404(client_as, db, other_tenant): ...
def test_read_only_cannot_upload(client_as): ...             # 403
def test_retry_rules(client_as, db, now): ...                # failed → 202/200; fresh processing → 409; stale processing → ok
def test_delete_admin_only_and_removes_object(client_as, db): ...
def test_download_headers(client_as): ...                    # octet-stream, attachment, nosniff; audit source.downloaded
def test_other_tenant_source_404(client_as, other_tenant): ...  # get/status/download/retry/delete
def test_concurrent_duplicate_race(db, tenant): ...          # pre-insert row after lookup via monkeypatch → returns existing
def test_scanner_rejection(client_as, app): ...              # override get_file_scanner with one raising InfectedFile → 422 file_rejected, nothing stored
```

- [ ] **Step 2: Run** `uv run pytest tests/test_sources_api.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(sources): upload, dedup, status, download, retry, delete endpoints"`

### Task 7: Ingestion pipeline and Celery task

**Files:**
- Create: `backend/app/sources/ingest.py`, `backend/app/sources/tasks.py`
- Modify: `backend/app/worker.py` (`include` += `"app.sources.tasks"`)
- Test: `backend/tests/test_ingest.py`

**Interfaces:**
- Consumes: `extract`, `detect_kind`, `Storage`, `Embedder`, `get_tenant_settings`.
- Produces:
  - `run_ingestion(db: Session, document_id: UUID, storage: Storage, embedder: Embedder, now: datetime | None = None) -> None`:
    1. Load the document; return unless status is `queued` or `processing` (duplicate deliveries are no-ops).
    2. Set `processing`, `processing_started_at=now`, clear error; commit.
    3. Read bytes, `detect_kind`, `extract`; delete existing chunks; insert `DocumentChunk` rows (`chunk_index` from 0); embed in batches of 64 and set `embedding`, `embedding_model`.
    4. Set `ready`, `processed_at`, `doc_metadata={"chunk_count": n, "page_count": p?}`; commit.
    5. `ExtractionError`/`UnsupportedFile` → rollback, `failed` with the exception's message. `EmbeddingError` → `failed`, `"embedding service unavailable — retry later"`. Any other exception → `logger.exception(..., document_id=...)`, `failed`, `"internal processing error"`. Always commit the failure state.
  - `@celery_app.task(name="sources.ingest") ingest_document(document_id: str) -> None` — opens `SessionLocal()`, calls `run_ingestion(db, UUID(document_id), get_storage(), get_embedder())`.
  - `tests/factories.py`: `make_document(db, tenant, user, filename: str, content: bytes, *, ingest: bool = True, **meta) -> SourceDocument` — stores via `LocalStorage(tmp)` and runs `run_ingestion` with `FakeEmbedder` when `ingest`.
  - Fixtures in `conftest.py`: `user` (engineer in `tenant`), `storage` (`LocalStorage(tmp_path)`, also overrides `get_storage`), `embedder` (`FakeEmbedder()`, also overrides `get_embedder`).

- [ ] **Step 1: Write failing tests**

```python
def test_ready_with_embedded_chunks(db, tenant, user, storage):
    doc = make_document(db, tenant, user, "m.md", b"# Manual\n\nE-4012 heartbeat timeout\n")
    assert doc.ingestion_status == "ready" and doc.processed_at
    chunks = db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == doc.id)).all()
    assert chunks and all(c.embedding is not None for c in chunks)

def test_bad_pdf_fails_readably(...): ...       # "%PDF-garbage" → failed, error has no "Traceback"
def test_rerun_replaces_chunks(...): ...        # set queued, run again → same chunk count
def test_embedder_down(...): ...                # embedder raising EmbeddingError → message as specified
def test_ready_document_not_reprocessed(...): ...
```

- [ ] **Step 2: Run** `uv run pytest tests/test_ingest.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -v` — PASS. Manual: with compose running, upload a Markdown file via `curl` and watch it reach `ready` in the worker log.
- [ ] **Step 5: Commit** `git commit -am "feat(sources): ingestion pipeline and celery task"`

### Task 8: Frontend — sources

**Files:**
- Create: `frontend/src/pages/sources/SourceLibraryPage.tsx`, `frontend/src/components/sources/{UploadDialog,SourceTable,IngestionStatusChip}.tsx`, tests alongside
- Modify: `frontend/src/pages/incidents/IncidentDetailPage.tsx` (Sources tab), `frontend/src/App.tsx` (`/sources` route), `frontend/src/api/schema.d.ts`

**Interfaces:**
- Produces:
  - `<SourceTable incidentId?: string />` — paged list; TanStack Query `refetchInterval: 3000` while any visible row is `queued` or `processing`, otherwise off.
  - `<IngestionStatusChip status error />` — `failed` shows the error in a tooltip.
  - `<UploadDialog incidentId?: string />` — file picker restricted to the allowed extensions, source type select, system and version fields; shows "Already uploaded" when `duplicate: true` and the server's message on 413/422.
  - Row actions: Download (all), Retry (EDIT, failed only), Delete (ADMIN, with confirm).

- [ ] **Step 1: Write failing tests** — failed row shows tooltip text and Retry; duplicate response shows "Already uploaded"; Delete hidden for engineer; polling stops once all rows are `ready` (fake timers).
- [ ] **Step 2: Run** `pnpm vitest run` — FAIL.
- [ ] **Step 3: Implement** (`pnpm gen:api` first).
- [ ] **Step 4: Run** `pnpm vitest run && pnpm biome ci . && pnpm tsc --noEmit` — PASS.
- [ ] **Step 5: Commit** `git commit -am "feat(web): source library, upload, ingestion status"`
