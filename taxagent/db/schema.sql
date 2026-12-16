-- Indian Income Tax knowledge repository (PostgreSQL + pgvector)
-- Embedding dimension is substituted from EMBEDDING_DIM at init time.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS sources (
    id          SERIAL PRIMARY KEY,
    name        TEXT UNIQUE NOT NULL,
    base_url    TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per logical document (identified by its official URL).
CREATE TABLE IF NOT EXISTS documents (
    id                  BIGSERIAL PRIMARY KEY,
    source_id           INT NOT NULL REFERENCES sources(id),
    url                 TEXT UNIQUE NOT NULL,
    detail_page_url     TEXT,
    listing_title       TEXT,
    external_id         TEXT,                 -- e.g. "Circular No. 3/2025"
    listed_date         DATE,
    current_version_id  BIGINT,
    duplicate_of        BIGINT REFERENCES documents(id),
    first_seen_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_changed_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Every distinct content of a document is a version (amendment history).
CREATE TABLE IF NOT EXISTS document_versions (
    id                  BIGSERIAL PRIMARY KEY,
    document_id         BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    version_no          INT NOT NULL,
    content_hash        TEXT NOT NULL,        -- sha256 of downloaded bytes
    text_hash           TEXT NOT NULL,        -- sha256 of cleaned text (format-independent)
    mime_type           TEXT NOT NULL,
    original_content    BYTEA,                -- original PDF/HTML bytes
    local_path          TEXT,
    raw_text            TEXT,
    clean_text          TEXT NOT NULL,
    page_count          INT,
    ocr_used            BOOLEAN NOT NULL DEFAULT false,
    ocr_pages           INT[],
    extraction_quality  REAL,
    extraction_issues   JSONB DEFAULT '[]',
    is_current          BOOLEAN NOT NULL DEFAULT true,
    change_summary      TEXT,                 -- diff statistics vs previous version
    fetched_at          TIMESTAMPTZ NOT NULL,
    superseded_at       TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (document_id, version_no)
);
CREATE INDEX IF NOT EXISTS idx_versions_text_hash ON document_versions(text_hash);
CREATE INDEX IF NOT EXISTS idx_versions_content_hash ON document_versions(content_hash);
CREATE INDEX IF NOT EXISTS idx_versions_fts ON document_versions USING gin (to_tsvector('english', clean_text));

ALTER TABLE documents DROP CONSTRAINT IF EXISTS fk_current_version;
ALTER TABLE documents ADD CONSTRAINT fk_current_version
    FOREIGN KEY (current_version_id) REFERENCES document_versions(id) DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE IF NOT EXISTS document_metadata (
    version_id            BIGINT PRIMARY KEY REFERENCES document_versions(id) ON DELETE CASCADE,
    doc_type              TEXT NOT NULL,
    doc_type_confidence   REAL,
    title                 TEXT,
    document_number       TEXT,
    tax_categories        TEXT[] NOT NULL DEFAULT '{}',
    section_references    TEXT[] NOT NULL DEFAULT '{}',
    rule_references       TEXT[] NOT NULL DEFAULT '{}',
    acts_referenced       TEXT[] NOT NULL DEFAULT '{}',
    publication_date      DATE,
    effective_date        DATE,
    assessment_years      TEXT[] NOT NULL DEFAULT '{}',
    financial_years       TEXT[] NOT NULL DEFAULT '{}',
    issuing_authority     TEXT,
    amends_or_supersedes  TEXT[] NOT NULL DEFAULT '{}',
    keywords              TEXT[] NOT NULL DEFAULT '{}',
    extracted_by          TEXT,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- GST / Income Tax split, source category and law links (added after the first release: idempotent).
ALTER TABLE document_metadata ADD COLUMN IF NOT EXISTS law_domain TEXT NOT NULL DEFAULT 'other';
ALTER TABLE document_metadata ADD COLUMN IF NOT EXISTS doc_category TEXT;
ALTER TABLE document_metadata ADD COLUMN IF NOT EXISTS law_status TEXT;
ALTER TABLE document_metadata ADD COLUMN IF NOT EXISTS related_laws TEXT[] NOT NULL DEFAULT '{}';
ALTER TABLE documents ADD COLUMN IF NOT EXISTS listing_fingerprint TEXT;
ALTER TABLE document_metadata ADD COLUMN IF NOT EXISTS taxpayer_types TEXT[] NOT NULL DEFAULT '{}';
CREATE INDEX IF NOT EXISTS idx_meta_domain ON document_metadata(law_domain);
CREATE INDEX IF NOT EXISTS idx_meta_related ON document_metadata USING gin (related_laws);
CREATE INDEX IF NOT EXISTS idx_meta_doc_type ON document_metadata(doc_type);
CREATE INDEX IF NOT EXISTS idx_meta_categories ON document_metadata USING gin (tax_categories);
CREATE INDEX IF NOT EXISTS idx_meta_sections ON document_metadata USING gin (section_references);
CREATE INDEX IF NOT EXISTS idx_meta_pubdate ON document_metadata(publication_date);

CREATE TABLE IF NOT EXISTS summaries (
    id                  BIGSERIAL PRIMARY KEY,
    version_id          BIGINT UNIQUE NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
    plain_summary       TEXT NOT NULL,
    key_points          JSONB NOT NULL DEFAULT '[]',
    conditions          JSONB NOT NULL DEFAULT '[]',
    eligibility         JSONB NOT NULL DEFAULT '[]',
    exceptions          JSONB NOT NULL DEFAULT '[]',
    who_is_affected     TEXT,
    action_required     TEXT,
    evidence            JSONB NOT NULL DEFAULT '[]',
    model               TEXT,
    model_confidence    REAL,
    validation_status   TEXT NOT NULL,        -- passed | needs_review | failed
    validation_score    REAL,
    validation_checks   JSONB,
    validation_issues   JSONB NOT NULL DEFAULT '[]',
    review_status       TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected | not_required
    reviewer            TEXT,
    review_notes        TEXT,
    reviewed_at         TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS chunks (
    id            BIGSERIAL PRIMARY KEY,
    version_id    BIGINT NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
    chunk_index   INT NOT NULL,
    kind          TEXT NOT NULL DEFAULT 'text',   -- text | summary
    content       TEXT NOT NULL,
    embedding     vector(__DIM__),
    embedding_model TEXT,
    UNIQUE (version_id, kind, chunk_index)
);
CREATE INDEX IF NOT EXISTS idx_chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS processing_runs (
    id            BIGSERIAL PRIMARY KEY,
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ,
    status        TEXT NOT NULL DEFAULT 'running',  -- running | completed | completed_with_errors | failed
    trigger       TEXT,                             -- manual | scheduled
    sources       TEXT[],
    stats         JSONB NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS processing_logs (
    id            BIGSERIAL PRIMARY KEY,
    run_id        BIGINT REFERENCES processing_runs(id) ON DELETE CASCADE,
    document_url  TEXT,
    stage         TEXT NOT NULL,
    level         TEXT NOT NULL,                    -- info | warning | error
    message       TEXT NOT NULL,
    details       JSONB,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_logs_run ON processing_logs(run_id);

-- Convenience views
CREATE OR REPLACE VIEW v_current_documents AS
SELECT d.id AS document_id, s.name AS source, d.url, v.id AS version_id, v.version_no,
       m.doc_type, m.document_number, m.title, m.tax_categories, m.section_references,
       m.publication_date, m.effective_date, m.assessment_years,
       sm.plain_summary, sm.validation_status, sm.validation_score, sm.review_status,
       v.ocr_used, v.extraction_quality, v.fetched_at,
       m.law_domain, m.doc_category, m.law_status, m.related_laws, d.first_seen_at, d.last_changed_at,
       -- NEW: first collected in the last 7 days, and after its source's first complete sync (so the initial
       -- import of a source's whole back catalogue is not flagged as new)
       (d.first_seen_at > now() - interval '7 days' AND d.first_seen_at > COALESCE(
           (SELECT min(r.finished_at) FROM processing_runs r
            WHERE r.status LIKE 'completed%%' AND s.name = ANY(r.sources)), 'infinity')) AS is_new,
       m.taxpayer_types
FROM documents d
JOIN sources s ON s.id = d.source_id
JOIN document_versions v ON v.id = d.current_version_id
LEFT JOIN document_metadata m ON m.version_id = v.id
LEFT JOIN summaries sm ON sm.version_id = v.id
WHERE d.duplicate_of IS NULL;

CREATE OR REPLACE VIEW v_review_queue AS
SELECT sm.id AS summary_id, d.url, m.document_number, m.title, sm.validation_status,
       sm.validation_score, sm.validation_issues, sm.created_at
FROM summaries sm
JOIN document_versions v ON v.id = sm.version_id AND v.is_current
JOIN documents d ON d.id = v.document_id
LEFT JOIN document_metadata m ON m.version_id = v.id
WHERE sm.review_status = 'pending'
ORDER BY sm.validation_score ASC;

-- Verification and trust (P8). A record is a current document; its verification is kept apart from the
-- extracted data so that a re-sync never overwrites a CA's sign-off.
CREATE TABLE IF NOT EXISTS record_reviews (
    document_id     BIGINT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    status          TEXT NOT NULL,                 -- in-force | announced | superseded | rescinded
    superseded_by   TEXT,                          -- record id or number of the replacement
    reviewer        TEXT NOT NULL,
    notes           TEXT,
    verified_hash   TEXT NOT NULL,                 -- content_hash of the version that was checked
    verified_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Link and hash checks of the official source of every record (python -m taxagent check-links).
CREATE TABLE IF NOT EXISTS source_checks (
    id              BIGSERIAL PRIMARY KEY,
    document_id     BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    url             TEXT NOT NULL,
    checked_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    result          TEXT NOT NULL,                 -- ok | broken | blocked | error
    http_status     INT,
    final_url       TEXT,
    live_hash       TEXT,                          -- sha256 of the file now served (hash checks only)
    hash_changed    BOOLEAN,
    message         TEXT
);
CREATE INDEX IF NOT EXISTS idx_source_checks_doc ON source_checks(document_id, checked_at DESC);
