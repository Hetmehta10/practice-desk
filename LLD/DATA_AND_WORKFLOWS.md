# Low-Level Design — data and workflows

## Data model
- `firms(id, name)` tenant root.
- `users(id, email, password_hash, role, firm_id)`; unique email.
- `clients(id, firm_id, name)` workspace under one firm.
- `memberships(user_id, client_id)` explicit authorization join.
- `documents(id, firm_id, client_id, filename, mime, sha256, size, status, stage, index_version, error)`; uniqueness `(client_id, sha256)`.
- `pages(document_id, page_no, text, bbox_json, warning)`; page numbers are 1-based.
- `jobs(id, document_id, stage, status, attempts, error)` and `messages(...)`.

## Authorization
Resolve identity from signed expiring bearer token. For every client operation query the client where `client.id = requested AND client.firm_id = principal.firm_id AND membership.user_id = principal.id`. Document operations additionally require document firm ID and membership in its client. Missing and unauthorized workspaces return the same 404 response to avoid leaking existence.

## Job state machine
```mermaid
stateDiagram-v2
 [*] --> Queued
 Queued --> Processing
 Processing --> Ready: extraction + page write committed
 Processing --> Failed: exception / unreadable source
 Failed --> Queued: explicit retry, attempts < 2
 Ready --> [*]
```
The upload endpoint persists source bytes and metadata before enqueueing and immediately returns IDs. Worker writes extracted pages and marks Ready only after all pages are persisted. On startup, Queued/Processing records are re-queued. This prototype uses two in-process workers; durable production queue is a stated limitation.

## Upload-to-search sequence
```mermaid
sequenceDiagram
 participant A as Accountant
 participant API
 participant DB
 participant Q as Worker queue
 participant X as Extractor
 A->>API: multipart upload
 API->>DB: verify firm/client membership
 API->>DB: insert doc + job (Queued)
 API-->>A: document_id + job_id
 API->>Q: enqueue
 Q->>X: extract PDF/image
 X->>DB: persist pages + warnings
 X->>DB: status Ready, bump index_version
 A->>API: ask question in client scope
 API->>DB: select Ready pages only
 API-->>A: ranked passages + page citations
```

## Idempotency, retry and persistence
- Hash raw bytes with SHA-256; uniqueness is per client. Filename is display metadata, not identity.
- A duplicate upload returns the prior ID/status and does not enqueue again.
- Extraction is a replace operation: retry deletes previous page rows before work. Retry is explicit and capped at two attempts; no infinite retry.
- SQLite and local source files survive process restart. In-process queue itself does not, so startup reconstructs pending work from persisted statuses. Production requires a durable queue and object storage.
- A damaged PDF fails only its own job. Other queue workers continue.

## Citation mapping
A citation stores document ID and 1-based page number. The response includes the matching passage plus page transcription as parent context. The source link opens the original PDF/image; the extraction inspector opens the same page text. Region bounding boxes are currently empty; use page-level citations for this prototype.

## Retrieval and cache
Split each page into sentence/line-sized candidate passages, score token overlap, and return top four above a threshold. It is deterministic lexical retrieval, not an LLM. Cache key = firm ID + client ID + optional document filter + maximum workspace index version + normalized question. Cache max 500 entries; entries are bypassed after any Ready index update in that client. Firm/client are always part of the key. The cache is in-memory and intentionally non-persistent.

## Structured invoice presentation (current iteration)
`GET /api/documents/{document_id}` returns both `pages[]` (raw page transcription and warnings) and `structured`. The structured object uses conservative text patterns to extract supplier, buyer, invoice/document number, date, terms, GSTIN sample and recognized line items. The UI renders these into summary cards and a semantic line-item table, while keeping raw page text collapsible for auditability. A field that cannot be recognized is shown as “Not detected”; the parser does not fabricate values. This is a prototype parser, not a universal invoice schema or accounting validation engine.
