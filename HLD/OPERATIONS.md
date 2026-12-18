# Operational notes and evaluation

## Failure behavior
- Unsupported extension, empty, oversized and unreadable input rejected with a clear HTTP error.
- Encrypted/oversized PDFs fail extraction with an actionable message.
- Scanned page without Tesseract remains inspectable with an OCR-unavailable warning.
- Damaged PDF transitions to Failed; retry is explicit and capped.
- Index writes happen before Ready status, so incomplete output is never searchable.

## Repeatable evaluation checklist
| Check | Input / action | Expected result | Observed result |
|---|---|---|---|
| Text extraction | `04_OCR_And_Recovery/01_text_invoice.pdf` | Page transcription includes invoice lines and total | Run locally; verify in inspector |
| Scanned extraction | `04_OCR_And_Recovery/03_scanned_invoice.png` | OCR text or explicit OCR-unavailable warning | Depends on local Tesseract |
| Long clause retrieval | Cedar agreement; ask for a contract clause found after opening pages | Exact page passage ranks above generic opening text | Verify citation page in UI |
| No-answer | Ask for a fact absent from selected workspace | Explicit not-found response | Deterministic threshold |
| Duplicate | Upload identical bytes twice to one client | Same document ID; one search record | SHA-256 uniqueness |
| Recovery | Upload damaged PDF | Failed state, other jobs continue; retry capped | Damaged fixture included |
| Cache reuse | Repeat identical question before index update | `REUSED RESULT` indicator | In-memory scoped cache |
| Cache invalidation | Add a Ready document and repeat | Fresh retrieval after version bump | Version included in key |
| Tenant isolation | Login Juniper then request Meridian client ID | 404 denied | Test included |
| Membership isolation | Request unassigned workspace | 404 denied | Server membership check |

## Current limitations
- OCR quality depends on local Tesseract and is not bundled.
- Bounding-box-level citations, robust table reconstruction and handwriting recognition need a specialized OCR/layout pipeline.
- Lexical ranking may miss semantic paraphrases; production should evaluate BM25/hybrid retrieval and clause-aware reranking.
- The included evaluation table is a reproducible test plan, not fabricated benchmark results.

## Updated review experience
The document inspector now separates structured invoice summary and line items from collapsible raw page extraction. Chat answers use concise direct field answers for supplier and invoice-number questions when those fields are supported by cited Ready-document pages. Evidence cards show source filename, page, passage and a relevance percentage. These are heuristic retrieval scores, not calibrated probabilities.
