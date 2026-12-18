# Practice Desk

A local-first, multi-tenant document intelligence prototype for accounting practices. Built for the UBI SDE take-home. The supplied fixtures are included under `fixtures/` and are seeded into the demo workspaces on first startup.

## Run in VS Code (Windows)
1. Extract this ZIP and open the `Practice_Desk` folder in VS Code.
2. Open a PowerShell terminal.
3. Run: `Set-ExecutionPolicy -Scope Process Bypass` (if needed).
4. Run: `./run_windows.ps1`
5. Open http://127.0.0.1:8000

Python 3.10+ recommended (including Python 3.14; Pillow 12+ is pinned by compatibility range). For scanned-page OCR, install the Tesseract OCR desktop binary separately and ensure `tesseract.exe` is on PATH; the Python wrapper is installed with requirements. The script creates `.venv`, installs dependencies using Windows wheels only (to avoid native source builds), copies `.env.example` to `.env`, and starts the app. Pillow 12+ is used for Python 3.14 compatibility. No API key or GPU is required.

## Demo accounts
- `owner@juniper.demo` / `demo123` — Juniper Transit practice
- `owner@meridian.demo` / `demo123` — Meridian Venue Works practice
- `owner@cedar.demo` / `demo123` — Cedar Fulfilment practice
- `accountant@juniper.demo` / `demo123` — assigned Juniper workspace
- `client@juniper.demo` / `demo123` — client-scoped account

These are synthetic demo identities. This prototype uses password hashing and signed session tokens; change credentials and `PRACTICE_DESK_SECRET` before any shared deployment.

## What works
- Firm-scoped authentication and client membership checks on every workspace/document/chat endpoint.
- Separate Juniper, Meridian and Cedar tenants; seeded workspace membership.
- PDF, PNG and JPEG uploads; 30 MB and 100-page defaults. Upload acknowledges immediately with a stable document/job ID.
- Background extraction with persisted job state; PDF text extraction using PyMuPDF; image OCR when Tesseract is installed, otherwise a clear `needs_review` state. Broken PDFs fail independently.
- Exact-byte SHA-256 deduplication scoped to a workspace; filenames do not determine identity.
- Page-level text, basic invoice field/line-item extraction, mismatch warning, page citations and JSON export.
- Search across Ready documents in the selected workspace; clause-sized passage retrieval with surrounding context; explicit no-answer when no evidence meets threshold; firm/client cache scoping and index-version invalidation.
- Retry failed extraction; processing status, inspectable document pages and source citations.
- Repeatable tests for access boundaries, deduplication, state transitions and retrieval.
- Top-level `HLD/` and `LLD/` design documentation.

## Extraction approach and known limitations
1. Text PDFs: extract positioned text blocks and preserve block/reading order. PyMuPDF is the default low-cost path.
2. Scanned or mixed pages: render/inspect page and invoke local Tesseract OCR if installed. OCR is deliberately a separate, visible dependency; if unavailable, the document remains reviewable with a warning rather than fabricating text.
3. Dense tables: retain page text and use line/table-like row heuristics for invoice extraction. The raw page transcription remains the source of truth. Ambiguous handwriting is flagged for review; no invented transcription.
4. This is a working prototype, not a production OCR or accounting validation engine. The GST-like identifiers in fixtures are synthetic and must not be treated as live registrations. The 173-row register is searchable as source text but not normalized into a tax ledger.

## Background processing / persistence
SQLite stores users, firms, workspaces, memberships, documents, pages, jobs and messages. Uploaded bytes are stored under `data/uploads/`. The worker is an in-process bounded queue (2 concurrent workers). Queued/processing jobs are recovered on restart; retries are capped at 2. For production, move to durable queue workers (e.g. Redis + Celery), object storage and tenant-aware database row-level controls.

## API
See `LLD/API_CONTRACT.md`. OpenAPI is available at `/docs`. Main endpoints:
- `POST /api/login`, `GET /api/me`
- `POST /api/signup` creates a firm, owner and first workspace\n- `GET /api/clients`, `POST /api/clients`, `POST /api/clients/{client_id}/members`
- `POST /api/clients/{client_id}/documents`
- `GET /api/clients/{client_id}/documents`
- `GET /api/documents/{document_id}`, `GET /api/documents/{document_id}/export`
- `POST /api/documents/{document_id}/retry`
- `POST /api/clients/{client_id}/chat`

## Tests
```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

## Security notes
Uploaded content is treated as data, not instructions. The prototype does not call external LLMs. Search is lexical and deterministic. Do not expose the development server publicly without HTTPS, a production secret, rate limiting, malware scanning, durable worker isolation, backup policy and a security review.

## Repository / deployment handoff
The ZIP is a local runnable source package. It does **not** create a public GitHub repository, commit SHA, release tag or hosted demo automatically. After reviewing locally, create a public repo, push the source, record `git rev-parse HEAD`, and deploy the ASGI app to a host that supports persistent storage/background workers. Do not claim a live demo until deployed and tested.
