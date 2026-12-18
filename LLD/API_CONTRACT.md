# API contract

All authenticated routes use `Authorization: Bearer <session-token>`. Tokens expire after 24 hours. Every client route checks `(firm_id, client_id, user_id membership)` on the server.

| Method | Route | Purpose |
|---|---|---|
| POST | `/api/signup` | Create a firm, owner and first client workspace |\n| POST | `/api/login` | Authenticate; returns token and user |
| GET | `/api/me` | Current identity and firm |
| GET | `/api/clients` | Assigned workspaces only |
| POST | `/api/clients` | Owner/admin creates a workspace |\n| POST | `/api/clients/{client_id}/members` | Owner/admin assigns an existing same-firm user by email |
| POST | `/api/clients/{client_id}/documents` | Multipart `file`; returns stable document/job ID |
| GET | `/api/clients/{client_id}/documents` | Scoped status list |
| GET | `/api/documents/{document_id}` | Scoped extraction and page warnings |
| GET | `/api/documents/{document_id}/file` | Scoped original source |
| GET | `/api/documents/{document_id}/export` | JSON extraction response |
| POST | `/api/documents/{document_id}/retry` | Retry a failed extraction (max two attempts) |
| POST | `/api/clients/{client_id}/chat` | `{question, document_id?}` evidence search |

## Upload response
```json
{"document_id":"doc_<uuid>","job_id":"job_<uuid>","status":"Queued","deduplicated":false}
```
Exact SHA-256 deduplication is unique per client workspace. Same filename with different bytes creates a distinct document. A repeated identical byte stream returns the existing document ID/status.

## Extraction response
Contains document metadata and `pages[]` with 1-based `page_no`, transcription `text`, and optional `warning`. Export is the same JSON object. This prototype provides page-level source anchors; fine-grained bounding boxes are not yet populated.

## Chat response
```json
{"answer":"...","evidence":[{"document_id":"...","filename":"...","page":4,"passage":"...","context":"...","score":0.31}],"cache_hit":false,"scope":{"firm_id":"...","client_id":"..."}}
```
No qualifying passage yields `Not found in the indexed documents.` The UI links to the original file and the extracted page.
