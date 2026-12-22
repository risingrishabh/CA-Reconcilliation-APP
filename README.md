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

## Tax Law Library (web UI)

```bash
python -m taxagent web          # http://127.0.0.1:8000
```

* **GST / Income Tax switch** on every page.
* **Laws**: Acts and Rules with status (in force / repealed), the date the consolidated text runs to, the
  version collected, the full text and the original file, and every notification and circular under that law.
* **Filing guide** (`/guide`): short cards for AY 2026-27 by taxpayer type: new vs old regime, slab rates,
  which ITR, presumptive income, company regimes (115BA / 115BAA / 115BAB, MAT), firms (AMT), AOP / co-operatives /
  trusts, special rates and the filing steps, with the forms to file before the return. The content lives in
  `taxagent/handbook.py`; each card lists the figures that must appear on the official portal page it summarises,
  and the page shows whether they still do (a portal change shows up as "Verify"). Points the portal pages do
  not state are marked "check in the Act".
* **Income Tax law by taxpayer type** (Laws page with *Income Tax* selected): filter *Individual / HUF*,
  *Company*, *Non-Company* or *Tax Professionals & Others*. For each taxpayer type (salaried, business /
  profession, senior citizen, non-resident, HUF, domestic / foreign company, firm / LLP, AOP / BOI / trust,
  local authority) the portal's guide for the current assessment year: returns and forms that apply, tax slabs
  and regimes, surcharge, cess, MAT / AMT and deductions, shown with its tables. Below it, ITR-1 to ITR-7: who may
  use each, the official utilities, and the CBDT validation rules. The Income-tax Act text is kept under
  *Statute text (for reference)*: the Act of 1961 still governs returns for AY 2026-27 and earlier.
* **Notifications & Circulars**: newest first; filter by type, related law, category (e.g. *Central Tax
  (Rate)*), year and words; **NEW** marks documents the source published since your earlier syncs (collected in the last 7 days; the first sync of a source is its back catalogue, so it is not marked NEW).
* **Sync now** runs the agent in the background with live progress and a Cancel button. Later syncs only
  download documents whose listing changed (file or amendment date), so they take minutes, not an hour.

### Income-tax Act, 2025 and Rules, 2026: forms and section map

**Forms & sections** lists every form of the Income-tax Rules, 2026 with the 1962 form it replaces, from the
official CBDT table on incometaxindia.gov.in. It also links each form's CBDT FAQ and guidance note. Each FAQ opens
by naming the corresponding sections of the 1961 and 2025 Acts and the corresponding Rules of 1962 and 2026. The
section map is read from there, copied as written, and links back to the FAQ that states each row (also at
`/section_map.json`). Sections no form FAQ names are not in the map; nothing is inferred. Search by an old or new
section or form number, e.g. `44AB`, `139(1)` or `3CD`. The CBDT FAQs on the 2025 Act (transition, interplay of the
two Acts) are collected too.

CBDT notifications and circulars come from the e-filing portal's news list (all its pages, back to January 2026).
incometaxindia.gov.in builds its own lists of notifications and circulars, the Act text and the tax calendar in
the browser from internal APIs that refuse automated clients (HTTP 403, "Access Denied"). The e-filing portal's tax
calendar refuses them too. Those are not collected; put such PDFs in `data/inbox`.

### Verification and trust

Every document is a **record** with the same fields (id, law, type, number, title, issued_by, issue_date,
effective_date, act_version, sections, rules, forms, applies_to, summary_plain, ca_action, amends, superseded_by,
status, source_url, source_pdf_hash, language, last_checked). `GET /records.json` (and `records.json` on the
published site) lists them all.

- A record is `unverified` until a CA compares it with the official source and signs it off, on its page or under
  **Review** (`python -m taxagent verify ID --reviewer NAME --status in-force|announced|superseded|rescinded`).
- The sign-off stores the hash of the file that was checked. When the source changes later, the record is
  unverified again and goes to the top of the review queue.
- `python -m taxagent check-links` opens every official source, a few seconds apart per site. Add `--hash` to
  download the PDFs and compare them with the stored copies. Results show on **Source health**. A site that
  refuses automated access is listed, not worked around. Run it weekly.
- `last_checked` is the latest date the source was confirmed, by a sync or by a successful link check.

### Plain-English notes and impact

Recent notifications and circulars carry a short note, written from the official text: 2 to 3 sentences on what it
says, the **CA action** (what to do, for whom, by when), **who is affected**, and an **impact** level:
High = changes tax, a rate or a due date; Medium = a procedure or a form; Low = administrative.

- Notes live in `taxagent/notes.json`, keyed by the official URL, with the hash of the version they were written
  from. If the source changes, the note is held back until it is rewritten.
- Each note says "AI summary, not yet checked by a CA" until the record is signed off; then "AI summary, checked by
  CA (name) on date". Every note links to its source.
- Items without a note get an impact estimated from their number and title, marked "est.".
- **High impact only** on Notifications &amp; Circulars (`/updates?impact=high`) shows only high-impact items.
- The filing guide has a worked example for a domestic company: normal regime plus MAT against section 115BAA,
  computed from the rates on the official portal page. It hides itself if any of those rates changes there.

### GST tools (`/gst`)

- **GSTN advisories**: every item of gst.gov.in News and Updates since 1 April 2025 (source `gstn_advisories`), in the
  Notifications feed with their own label ("GSTN advisory"; filter Type = GSTN advisories).
- **GST Council**: all meetings from gstcouncil.gov.in (number, date, venue, agenda and minutes links) and, for
  meetings since 1 April 2025, each headline recommendation of the Council's press release linked to the CBIC
  notification or circular that put it into force, or "Not yet notified". The links are automatic matches (the
  document was issued after the meeting on the Council's recommendation and contains the recommendation's key words
  close together) and are labelled for a CA to confirm.
- **Rate finder (goods)**: search by HSN or description. Rates come from the schedules of 9/2025-Central Tax (Rate)
  with its amending notifications applied in order, and the Nil list of 10/2025-CT(R); each result shows the
  notification, schedule and serial number, the date in force, any amendment, and the rate before 22 September 2025
  (1/2017-CT(R) as first issued). An amendment the parser cannot read is listed as "not applied". Services not yet.
- **Returns guide and thresholds**: GSTR-1, IFF, GSTR-1A, GSTR-3B, GSTR-9, GSTR-9C, CMP-08, GSTR-4/5/6/7/8 and ITC-04,
  and the registration, composition, QRMP, e-invoice, e-way bill and GSTR-9/9C limits. Each fact quotes the words of
  the CGST Act, Rules or notification that state it, checked against the stored text on every build; facts not yet
  tied to an official source show "unverified".
- **GSTAT**: procedure rules, SOPs and notices from gstat.gov.in (source `gstat`).
- State GST notifications are out of scope: the library covers central GST sources only.

### Companies Act and ROC filings (`/company`)

- **Companies Act filter**: the fourth law filter (All / GST / Income Tax / TDS / Companies Act).
- **MCA notifications** since 1 April 2025 come from the Gazette of India (egazette.gov.in, "Search by Ministry",
  Ministry of Corporate Affairs), source `egazette_mca`. Each record keeps the Gazette ID as its number, the
  Gazette's subject, Part and Section, issue and publish dates and the date of applicability. Rules and amendments
  (G.S.R.) are listed apart from orders (S.O.).
- **ROC filings table**: AOC-4 (CFS, XBRL), MGT-7/7A, ADT-1, DIR-3 KYC, DPT-3, MSME-1, PAS-6, BEN-2, CSR-2, INC-20A, LLP
  Form 8 and Form 11. For each: who files, due date, fee and additional fee, each naming its section or rule and quoting
  its words. A value is **verified** only when the quote is found in an official text in the library; otherwise it is
  **unverified** and shows the provision to check.
- **Gaps**: mca.gov.in refuses automated access (HTTP 403) and the Gazette search covers recent years only, so the
  Companies Act, 2013, the LLP Act, 2008, the 2014 Rules and MCA general circulars (V3 forms, extensions) are not
  collected automatically. Download them from mca.gov.in into `data/inbox` and press Sync now.

### What changed (`/changes`, `/amendments`)

- **What changed** (`/changes`): every record added to the library or changed on its source, week by week (Monday to
  Sunday, IST), grouped by law, with one line on what changed. The first import of a new source is one line, not
  hundreds. Also as an **RSS feed** (`/changes.xml`) and a **weekly digest in Markdown** ready to paste into an email
  (`/digest.md`).
- **Amendment history** (`/amendments`, and on each Act or Rules page): read from the amending notifications
  themselves ("In the Central Goods and Services Tax Rules, 2017 ..., in rule 59, for the words "X", the words "Y"
  shall be substituted"). For each section, rule or form: the date, the amending notification (linked), and the old
  and new words side by side. Insertions show the new text, omissions what goes. Code: `taxagent/changes.py`.
- **Superseded / rescinded**: "hereby rescinds the notification No. ..." and "in supersession of the notification
  No. ..." mark the earlier notification, with a badge on every list and a link to the replacement on its page. These
  are found automatically and say so; a reviewer's status (`record_reviews`) comes first. `records.json` carries the
  status, `superseded_by` and `amended_by`.

### Published copy (GitHub Pages)

The library is also published as a static website: https://risingrishabh.github.io/CA-Reconcilliation-APP/

GitHub Pages serves files only, so the published copy is a snapshot: it has no Sync button, semantic search or
review queue, and links to original files go to the official source. The Notifications & Circulars filters run
in the browser. To refresh it, sync locally, then export and publish the `site/` folder to the `gh-pages` branch:

```bash
python -m taxagent export-site --out site
```

### Sources and coverage

| Law | Source | What is collected |
|---|---|---|
| GST | CBIC Tax Information Portal (taxinformation.cbic.gov.in) | GST Acts and Rules (consolidated text), all GST notifications (Central / Integrated / UT Tax, Compensation Cess and their Rate series), GST circulars |
| Income Tax | India Code (indiacode.gov.in) | Income-tax Acts; the Income-tax Act, 2025 is added automatically once India Code publishes it |
| Income Tax | Income Tax e-filing portal (incometax.gov.in) | Taxpayer guides for the current assessment year (`incometax_portal_guides`); ITR-1..7 with official files and validation rules (`incometax_portal_itr`); a new assessment year's pages are collected as they are published |
| Income Tax | Income Tax e-filing portal (incometax.gov.in) | Latest CBDT notifications (the portal lists only recent ones; history accumulates from the first sync) |
| Any | `data/inbox/` | PDFs / HTML you add yourself; GST or Income Tax is detected from the text |

`incometaxindia.gov.in` refuses automated access (HTTP 403), and the agent does not work around refusals. So older
CBDT circulars and notifications, the Income-tax Rules and, until India Code adds it, the Income-tax Act, 2025
need to be put in `data/inbox/`. The Laws page says which Income Tax laws are missing.

TLS is verified with the operating system's certificate store (`truststore`), because some government servers
send an incomplete certificate chain.

## Commands

| Command | Purpose |
|---|---|
| `init-db [--reset]` | Create or migrate the schema |
| `reextract` | Re-read stored HTML originals with the current extractor (after an extractor fix); corrects text in place |
| `check-sources [--sources a,b]` | Feasibility check: reach each listing page and list the documents found |
| `run [--sources a,b] [--limit N]` | One full collection + processing run; prints run statistics |
| `schedule [--now]` | APScheduler cron loop (`SCHEDULE_CRON`, Asia/Kolkata) |
| `show [--summaries]` | Current documents with metadata and validation status |
| `search "query" [--type circular] [--category tds_tcs]` | Semantic search over pgvector |
| `review [--approve ID / --reject ID --reviewer NAME --notes ..]` | Human-review queue for flagged summaries |
| `history URL` | Version / amendment history of one document |
| `stats` | Repository counts and recent runs |
| `web [--port 8000]` | Tax Law Library at http://127.0.0.1:8000: laws, notifications & circulars, GST / Income Tax filter, Sync now |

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
