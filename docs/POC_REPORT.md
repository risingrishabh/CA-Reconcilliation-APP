# POC Delivery Report: AI-Powered Indian Income Tax Research Agent

Status date: 15 December 2026

## 1. Deliverables against the proposal (section 5)

| # | Proposal deliverable | Delivered in | Status |
|---|---|---|---|
| 1 | Python-based automated document collection pipeline | `taxagent/pipeline.py`, `sources/`, `fetch.py` | Done |
| 2 | Integration with selected official government websites | `sources/registry.py`: Income Tax Dept circulars, notifications, press releases; India Code; e-Gazette | Built; **live access blocked, see 3.1** |
| 3 | PDF and HTML document extraction | `extract/extractor.py` (pypdf, BeautifulSoup) | Done, tested |
| 4 | OCR support for scanned documents | Tesseract via pytesseract + pypdfium2, per-page fallback, OCR error correction | Done, tested |
| 5 | AI-based classification and metadata extraction | `ai/processor.py` (OpenAI JSON mode) + `ai/rules.py` | Done; OpenAI path tested with mocked responses |
| 6 | Plain-language summaries | `ai/processor.py`, prompts in `ai/prompts.py`; map-reduce for long Acts | Done |
| 7 | Basic AI-summary validation | `validate.py`: 8 checks, score, status, review queue | Done, tested |
| 8 | PostgreSQL with original content, summaries, metadata | `db/schema.sql`: `documents`, `document_versions` (original bytes + text), `document_metadata`, `summaries` | Done |
| 9 | Vector embeddings in pgvector | `chunks.embedding vector(1536)`, HNSW cosine index, `search` command | Done, tested |
| 10 | Document version tracking and processing logs | `document_versions`, `processing_runs`, `processing_logs`, `history` command | Done, tested |
| 11 | Scheduled execution | `scheduler.py` (APScheduler cron, Asia/Kolkata), `schedule` command | Done |

Beyond the proposal: a human-review workflow (`review` command), duplicate detection across URLs,
handling of bilingual Hindi/English text, a per-run LLM budget guard, an offline mode that runs without
API billing, and a `check-sources` feasibility command.

## 2. Verification performed

* **23 automated tests pass** (`python -m pytest`), including end-to-end runs on PostgreSQL 16 + pgvector 0.6:
  * the first run ingests 3 documents (text PDF, scanned PDF through OCR, bilingual HTML) with correct type,
    number, sections, rules, publication and effective dates;
  * a re-run gives 3 × `unchanged`;
  * an amended circular at the same URL becomes version 2, with version 1 kept and superseded;
  * identical text at a new URL is detected as a duplicate;
  * a missing PDF (404) is logged and the run continues, ending as `completed_with_errors`;
  * semantic search returns the right document;
  * on the mocked OpenAI path, a hallucinated section number (`999Z`) is flagged `needs_review` and removed
    from the stored metadata.
* The CLI was run end to end against a local database (`run`, `show`, `search`, `review`).

## 3. Feasibility findings (proposal section 6, "validate source accessibility early")

### 3.1 Income Tax Department website refuses automated clients (Blocker 1: confirmed)
`check-sources` against `incometaxindia.gov.in` returns **HTTP 403** for the circulars and notifications
listing pages to a plainly identified automated client. The agent respects the refusal and does not try to
get around it. The options are:
1. Ask the Income Tax Department / CBDT for allow-listing or an official feed for the project's user agent or IP.
2. Use the **manual inbox** in the meantime: download the PDFs in a browser and drop them in `data/inbox/`
   (with a `.url` sidecar for the citation). Everything downstream is identical.
3. Test from the production network/IP. The 403 may be specific to cloud/data-centre IP ranges.

After access is available, run `check-sources`. If the site's markup differs from the configured link
patterns, adjust the patterns in `sources/registry.py` (no code changes needed).

### 3.2 India Code / e-Gazette
The India Code host now redirects to `indiacode.gov.in`, which must also be reachable from the deployment
network. The e-Gazette search is JavaScript/form driven. The adapter renders it with Playwright, but its link
patterns need validating once access is available.

### 3.3 OpenAI
No API key was available in this environment, so the OpenAI path was tested with mocked responses. Next
step: set `OPENAI_API_KEY`, run on 10–20 real documents, and have a tax professional review the
`needs_review` queue to tune `VALIDATION_REVIEW_THRESHOLD`.

### 3.4 Income-tax Act, 2025
The Income-tax Act, 2025 renumbers the sections of the 1961 Act. Metadata records `acts_referenced`, and the
prompt tells the model to say which Act a section belongs to. The rule-based section-to-category map in
`ai/rules.py` follows **1961 Act numbering**. A 2025-Act mapping table is a recommended follow-up.

## 4. Remaining work to production pilot
1. Get live access to the sources (3.1) and validate the link patterns.
2. Run with a real OpenAI key on a controlled set of documents, and do an expert review of the prompts and summaries.
3. Add a 1961 ↔ 2025 Act section concordance table.
4. Optional: a small web UI on top of `v_current_documents`, `search` and `v_review_queue`.
