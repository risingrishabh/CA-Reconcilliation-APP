# AI-Powered Indian Income Tax Research Agent (POC)

Automatically collects Indian Income Tax documents (Acts, Rules, CBDT circulars and notifications) from
official sources, extracts their text (OCR for scanned PDFs), classifies them, extracts legal metadata,
writes plain-language summaries, checks those summaries against the source, and stores everything with
version history and vector embeddings in PostgreSQL + pgvector.

```
Government sites ─► Collection ─► Extraction/OCR ─► Register (dedup + versioning)
                                                       │ new / changed only
                                                       ▼
          PostgreSQL ◄─ Embeddings ◄─ Store ◄─ Validation ◄─ Summarisation ◄─ Classification & metadata
```
The per-document flow is a **LangGraph** state graph (`taxagent/pipeline.py`). A failure in any node is logged
and the run moves on to the next document.

## Quick start

```bash
pip install -r requirements.txt
sudo apt-get install -y tesseract-ocr          # OCR (macOS: brew install tesseract)
docker compose up -d                           # PostgreSQL 16 + pgvector  (or use your own server)
cp .env.example .env                           # set DATABASE_URL and OPENAI_API_KEY
python -m taxagent init-db
python -m taxagent check-sources               # feasibility: can each source be reached?
python -m taxagent run --limit 5               # one collection + processing run
python -m taxagent show --summaries
python -m taxagent search "TDS on professional fees 194J"
python -m taxagent review                      # human-review queue
python -m taxagent schedule --now              # run now, then on SCHEDULE_CRON (default 06:00 IST)
```

**Offline mode.** If `OPENAI_API_KEY` is empty, every AI step uses deterministic rule-based fallbacks
(regex legal-entity extraction, extractive summaries, hashing embeddings). The full pipeline then runs without
API billing, which is useful for development, CI and demos. Set the key to switch to OpenAI (`gpt-4o-mini` +
`text-embedding-3-small` by default).

**Manual inbox (fallback collection).** Put PDFs/HTML files in `data/inbox/` (optionally with a
`<file>.url` sidecar holding the official URL) and run `python -m taxagent run --sources manual_inbox`.
Use it for any site that blocks automated access.

## Commands

| Command | Purpose |
|---|---|
| `init-db [--reset]` | Create or migrate the schema |
| `check-sources [--sources a,b]` | Feasibility check: reach each listing page and list the documents found |
| `run [--sources a,b] [--limit N]` | One full collection + processing run; prints run statistics |
| `schedule [--now]` | APScheduler cron loop (`SCHEDULE_CRON`, Asia/Kolkata) |
| `show [--summaries]` | Current documents with metadata and validation status |
| `search "query" [--type circular] [--category tds_tcs]` | Semantic search over pgvector |
| `review [--approve ID / --reject ID --reviewer NAME --notes ..]` | Human-review queue for flagged summaries |
| `history URL` | Version / amendment history of one document |
| `stats` | Repository counts and recent runs |
| `web [--port 8000]` | Read-only results viewer at http://127.0.0.1:8000: documents, metadata, summaries, validation, extracted text, original files, search, review queue, runs |

## Project layout

```
taxagent/
  config.py            settings from env/.env
  models.py            pydantic models passed between stages
  fetch.py             polite HTTP: robots.txt, per-host throttle, retries/backoff, JS rendering via Playwright
  sources/             source adapters (declarative registry: listing URLs + link patterns) + manual inbox
  extract/             PDF (pypdf) / HTML (BeautifulSoup) extraction, Tesseract OCR, cleaning, quality score
  ai/llm.py            OpenAI client: rate limiting, retries, call budget, JSON mode, embeddings
  ai/prompts.py        all prompts in one reviewable file
  ai/processor.py      classification/metadata + summarisation (map-reduce for long documents)
  ai/rules.py          rule-based legal extraction (offline fallback + independent cross-check)
  ai/embed.py          chunking + embedding
  validate.py          validation of AI output against the source
  db/schema.sql        PostgreSQL schema (pgvector, versions, logs, review queue views)
  db/repository.py     persistence, dedup/versioning, semantic search, review
  pipeline.py          LangGraph orchestration + run statistics
  scheduler.py, cli.py
tests/                 23 tests (unit + end-to-end on PostgreSQL), synthetic fixtures generator
docs/POC_REPORT.md     delivery report: deliverables, feasibility findings, next steps
```

## Key behaviours

* **Change detection and versioning.** Each document is keyed by its official URL. A re-run that downloads
  identical content is recorded as `unchanged` (no AI cost). Changed content creates version *n+1*: the
  previous version is kept, marked `is_current=false` with `superseded_at`, and a diff summary is stored.
  The same text published under another URL is recorded as a `duplicate` pointer.
* **OCR.** Any PDF page with too little text in its text layer (`OCR_MIN_CHARS_PER_PAGE`) is rendered at
  300 dpi and run through Tesseract. Common OCR confusions in legal text (`lst`→`1st`, `2O26`→`2026`) are
  corrected. OCR pages lower the extraction-quality score.
* **Bilingual documents.** Gazette notifications are often Hindi + English. Mostly-Devanagari lines are
  dropped before AI processing, and this is noted in the extraction issues.
* **Validation** (`validate.py`). Every summary gets a 0–1 score and a status of `passed`, `needs_review` or
  `failed`, based on these checks:
  extraction quality; every cited section exists in the source (sections that don't are also removed from
  stored metadata); publication/effective dates exist in the source; every amount, percentage, date and
  section stated in the summary exists in the source; the model's verbatim evidence quotes can be found in
  the source; completeness; classification agrees with the rule-based classifier; and, online, an LLM
  second-opinion check. Anything not `passed` goes into `v_review_queue` for a person to approve or reject.
* **Cost/rate control.** Requests per minute (`OPENAI_REQUESTS_PER_MINUTE`), exponential backoff on
  429/5xx/timeouts, and a hard per-run call budget (`MAX_LLM_CALLS_PER_RUN`). Usage is recorded in each run.
* **Respecting sites.** Honest user agent, robots.txt honoured, per-host delay. HTTP 401/403 refusals are
  **not** worked around: they are logged and the document must arrive through the manual inbox or an
  access arrangement with the site owner.

## Tests

```bash
createdb taxagent_test     # or set TEST_DATABASE_URL
python tests/make_fixtures.py   # regenerates synthetic fixtures (already committed)
python -m pytest -q
```
The fixtures are **synthetic** documents in CBDT layout, clearly marked "SYNTHETIC TEST FIXTURE". They are not
real circulars. They cover a text PDF, a scanned (image-only) PDF, a bilingual HTML notification, a listing
page and an amended version of the circular.
