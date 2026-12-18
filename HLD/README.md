# High-Level Design — Practice Desk

## Goals and invariants
- Tenant = accounting firm. A firm owns users and client workspaces.
- Every client operation verifies both `firm_id` and an explicit `memberships` row. Client IDs are not authorization.
- Retrieval sees only `Ready` pages in the selected workspace. A client switch changes the server-side scope and the UI clears prior conversation content.
- Upload acknowledgement is decoupled from extraction/indexing.

## Architecture
```mermaid
flowchart LR
  U[Accountant / Client user] --> W[Web UI]
  W --> API[FastAPI API + Auth]
  API --> ACL{Firm + client membership}
  ACL --> DB[(SQLite metadata / page index)]
  API --> OBJ[(Local source object store)]
  API --> Q[Bounded in-process queue]
  Q --> X[PDF text extraction / optional OCR]
  X --> DB
  W --> S[Workspace retrieval]
  S --> DB
  S --> C[Scoped query/context cache]
  C --> W
```

## Demo assumptions and scaling model
Planning assumption (not a measured production benchmark): 2,000 accountants, 250 firms, 5 concurrent users per active firm at peak; 20 new documents/client/week, average 4 pages, and 0.2 questions/user/minute during filing peaks. At this scale, API, object storage, extraction workers and retrieval should scale independently. Keep tenant and workspace IDs in every query predicate.

## Capacity, fairness and degradation
- Prototype: two worker threads, one bounded process-local queue, 30 MB/file and 100 PDF pages. SQLite + local filesystem.
- Production: durable queue (Redis/Celery or managed queue), per-firm fair scheduling/weighted concurrency, hard page/pixel/time budgets, dead-letter queue and capped exponential retry. A noisy tenant must not consume all OCR slots.
- Signals: oldest queued age, queue depth by firm, p50/p95 extraction duration, failed extraction/index counts, Ready-document freshness, p95 retrieval latency, cache hit ratio, DB pool saturation and OCR/model dependency health.
- Alert on oldest job age and sustained p95 growth; shed or defer OCR-heavy work before interactive queries are starved.
- If OCR is down, retain source bytes, mark page for review and allow text-PDF work to proceed. If a model is down, lexical retrieval remains available; no unsupported answer is fabricated.

## Storage and cost
SQLite is suitable for the local demonstration. Production: PostgreSQL with tenant-aware indexes/row-level policies; S3-compatible object storage with lifecycle rules; separate search index (Postgres FTS/OpenSearch) only when measured scale requires it. OCR is invoked only for pages with insufficient embedded text. Avoid sending every page to a paid model. Store page text and source anchors for auditability.

## Evaluation coverage
The included test suite covers authentication and tenant boundaries. The UI allows reviewers to upload same bytes twice, observe status, inspect page text, retry failures, ask questions and inspect cache reuse. Full OCR accuracy, fair multi-tenant scheduling and managed deployment are production follow-ups.
