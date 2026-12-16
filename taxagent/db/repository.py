"""PostgreSQL persistence: documents, versions, metadata, summaries, embeddings, logs."""
from __future__ import annotations

import difflib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row

from ..models import DocumentMetadata, DocumentRef, ExtractedDocument, RawDocument, Summary, ValidationResult

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class Repository:
    def __init__(self, dsn: str, embedding_dim: int = 1536):
        self.dsn = dsn
        self.dim = embedding_dim
        self.conn = psycopg.connect(dsn, row_factory=dict_row, autocommit=False)
        self._vector_registered = False

    def close(self) -> None:
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if exc[0]:
            self.conn.rollback()
        self.close()

    # ---------------------------------------------------------------- schema
    def init_schema(self) -> None:
        sql = SCHEMA_PATH.read_text().replace("__DIM__", str(self.dim))
        with self.conn.cursor() as cur:
            cur.execute(sql)
        self.conn.commit()
        self._register()

    def _register(self) -> None:
        if not self._vector_registered:
            register_vector(self.conn)
            self._vector_registered = True

    def reset(self) -> None:
        with self.conn.cursor() as cur:
            cur.execute("""DROP VIEW IF EXISTS v_review_queue, v_current_documents;
                DROP TABLE IF EXISTS source_checks, record_reviews, processing_logs, processing_runs, chunks, summaries,
                document_metadata, document_versions, documents, sources CASCADE""")
        self.conn.commit()

    # ------------------------------------------------------------------ runs
    def start_run(self, trigger: str, sources: list[str]) -> int:
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO processing_runs (trigger, sources) VALUES (%s, %s) RETURNING id",
                        (trigger, sources))
            rid = cur.fetchone()["id"]
        self.conn.commit()
        return rid

    def finish_run(self, run_id: int, status: str, stats: dict) -> None:
        with self.conn.cursor() as cur:
            cur.execute("UPDATE processing_runs SET finished_at=now(), status=%s, stats=%s WHERE id=%s",
                        (status, json.dumps(stats, default=str), run_id))
        self.conn.commit()

    def log(self, run_id: int | None, stage: str, level: str, message: str,
            url: str | None = None, details: dict | None = None) -> None:
        with self.conn.cursor() as cur:
            cur.execute("""INSERT INTO processing_logs (run_id, document_url, stage, level, message, details)
                           VALUES (%s,%s,%s,%s,%s,%s)""",
                        (run_id, url, stage, level, message[:4000],
                         json.dumps(details, default=str) if details else None))
        self.conn.commit()

    # -------------------------------------------------------- documents
    def _source_id(self, cur, name: str, base_url: str | None) -> int:
        cur.execute("""INSERT INTO sources (name, base_url) VALUES (%s,%s)
                       ON CONFLICT (name) DO UPDATE SET base_url = COALESCE(sources.base_url, EXCLUDED.base_url)
                       RETURNING id""", (name, base_url))
        return cur.fetchone()["id"]

    def known_content_hash(self, url: str) -> str | None:
        """Hash of the current version for a URL (lets us skip unchanged downloads cheaply)."""
        with self.conn.cursor() as cur:
            cur.execute("""SELECT v.content_hash FROM documents d JOIN document_versions v
                           ON v.id = d.current_version_id WHERE d.url=%s""", (url,))
            r = cur.fetchone()
        return r["content_hash"] if r else None

    def known_fingerprint(self, url: str) -> str | None:
        """Listing fingerprint stored for a URL that has a processed current version."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT listing_fingerprint FROM documents WHERE url=%s "
                        "AND (current_version_id IS NOT NULL OR duplicate_of IS NOT NULL)",
                        (url,))
            r = cur.fetchone()
        return r["listing_fingerprint"] if r else None

    def set_fingerprint(self, url: str, fingerprint: str | None) -> None:
        with self.conn.cursor() as cur:
            cur.execute("UPDATE documents SET listing_fingerprint=%s WHERE url=%s", (fingerprint, url))
        self.conn.commit()

    def touch(self, url: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute("UPDATE documents SET last_seen_at=now() WHERE url=%s", (url,))
        self.conn.commit()

    def register_version(self, raw: RawDocument, ext: ExtractedDocument) -> dict[str, Any]:
        """Insert/update the document and decide whether this content is new.

        Returns {"status": "new"|"changed"|"unchanged"|"duplicate", "document_id", "version_id",
                 "version_no", "duplicate_of"}.
        """
        ref: DocumentRef = raw.ref
        with self.conn.cursor() as cur:
            sid = self._source_id(cur, ref.source, None)
            cur.execute("""INSERT INTO documents (source_id, url, detail_page_url, listing_title, external_id, listed_date)
                           VALUES (%s,%s,%s,%s,%s,%s)
                           ON CONFLICT (url) DO UPDATE SET last_seen_at=now(),
                               listing_title=COALESCE(EXCLUDED.listing_title, documents.listing_title),
                               external_id=COALESCE(EXCLUDED.external_id, documents.external_id)
                           RETURNING id, current_version_id""",
                        (sid, ref.url, ref.extra.get("detail_page"), ref.title or None, ref.external_id,
                         ref.listed_date))
            row = cur.fetchone()
            doc_id, cur_vid = row["id"], row["current_version_id"]

            prev = None
            if cur_vid:
                cur.execute("SELECT id, version_no, text_hash, content_hash, clean_text FROM document_versions WHERE id=%s",
                            (cur_vid,))
                prev = cur.fetchone()
                if prev["text_hash"] == ext.text_hash or prev["content_hash"] == raw.content_hash:
                    self.conn.commit()
                    return {"status": "unchanged", "document_id": doc_id, "version_id": cur_vid,
                            "version_no": prev["version_no"]}

            # Same text published under another URL -> duplicate, keep a pointer only.
            cur.execute("""SELECT d.id FROM document_versions v JOIN documents d ON d.id=v.document_id
                           WHERE v.text_hash=%s AND v.is_current AND d.id<>%s AND d.duplicate_of IS NULL
                           LIMIT 1""", (ext.text_hash, doc_id))
            dup = cur.fetchone()
            if dup and not prev:
                cur.execute("UPDATE documents SET duplicate_of=%s WHERE id=%s", (dup["id"], doc_id))
                self.conn.commit()
                return {"status": "duplicate", "document_id": doc_id, "version_id": None,
                        "version_no": None, "duplicate_of": dup["id"]}

            version_no = (prev["version_no"] + 1) if prev else 1
            change = _change_summary(prev["clean_text"], ext.clean_text) if prev else None
            now = datetime.now(timezone.utc)
            if prev:
                cur.execute("UPDATE document_versions SET is_current=false, superseded_at=%s WHERE id=%s",
                            (now, prev["id"]))
            cur.execute("""INSERT INTO document_versions (document_id, version_no, content_hash, text_hash,
                               mime_type, original_content, local_path, raw_text, clean_text, page_count,
                               ocr_used, ocr_pages, extraction_quality, extraction_issues, change_summary, fetched_at)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (doc_id, version_no, raw.content_hash, ext.text_hash, raw.mime_type, raw.content,
                         raw.local_path, _storable(ext.raw_text), _storable(ext.clean_text), ext.pages, ext.ocr_used, ext.ocr_pages,
                         ext.quality_score, json.dumps(ext.quality_issues), change, raw.fetched_at))
            vid = cur.fetchone()["id"]
            cur.execute("UPDATE documents SET current_version_id=%s, last_changed_at=now() WHERE id=%s",
                        (vid, doc_id))
        self.conn.commit()
        return {"status": "changed" if prev else "new", "document_id": doc_id, "version_id": vid,
                "version_no": version_no, "change_summary": change}

    def save_metadata(self, version_id: int, m: DocumentMetadata, extracted_by: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute("""INSERT INTO document_metadata (version_id, doc_type, doc_type_confidence, title,
                               document_number, tax_categories, section_references, rule_references, acts_referenced,
                               publication_date, effective_date, assessment_years, financial_years, issuing_authority,
                               amends_or_supersedes, keywords, extracted_by, law_domain, doc_category, law_status,
                               related_laws, taxpayer_types)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                           ON CONFLICT (version_id) DO UPDATE SET
                               doc_type=EXCLUDED.doc_type, doc_type_confidence=EXCLUDED.doc_type_confidence,
                               title=EXCLUDED.title, document_number=EXCLUDED.document_number,
                               tax_categories=EXCLUDED.tax_categories, section_references=EXCLUDED.section_references,
                               rule_references=EXCLUDED.rule_references, acts_referenced=EXCLUDED.acts_referenced,
                               publication_date=EXCLUDED.publication_date, effective_date=EXCLUDED.effective_date,
                               assessment_years=EXCLUDED.assessment_years, financial_years=EXCLUDED.financial_years,
                               issuing_authority=EXCLUDED.issuing_authority,
                               amends_or_supersedes=EXCLUDED.amends_or_supersedes, keywords=EXCLUDED.keywords,
                               extracted_by=EXCLUDED.extracted_by, law_domain=EXCLUDED.law_domain,
                               doc_category=EXCLUDED.doc_category, law_status=EXCLUDED.law_status,
                               related_laws=EXCLUDED.related_laws, taxpayer_types=EXCLUDED.taxpayer_types""",
                        (version_id, m.doc_type.value, m.doc_type_confidence, m.title, m.document_number,
                         m.tax_categories, m.section_references, m.rule_references, m.acts_referenced,
                         m.publication_date, m.effective_date, m.assessment_years, m.financial_years,
                         m.issuing_authority, m.amends_or_supersedes, m.keywords, extracted_by,
                         m.law_domain.value, m.doc_category, m.law_status, m.related_laws, m.taxpayer_types))
        self.conn.commit()

    def save_summary(self, version_id: int, s: Summary, v: ValidationResult, model: str) -> int:
        review = "not_required" if v.status == "passed" else "pending"
        with self.conn.cursor() as cur:
            cur.execute("""INSERT INTO summaries (version_id, plain_summary, key_points, conditions, eligibility,
                               exceptions, who_is_affected, action_required, evidence, model, model_confidence,
                               validation_status, validation_score, validation_checks, validation_issues, review_status)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                           ON CONFLICT (version_id) DO UPDATE SET plain_summary=EXCLUDED.plain_summary,
                               key_points=EXCLUDED.key_points, conditions=EXCLUDED.conditions,
                               eligibility=EXCLUDED.eligibility, exceptions=EXCLUDED.exceptions,
                               who_is_affected=EXCLUDED.who_is_affected, action_required=EXCLUDED.action_required,
                               evidence=EXCLUDED.evidence, model=EXCLUDED.model,
                               model_confidence=EXCLUDED.model_confidence,
                               validation_status=EXCLUDED.validation_status,
                               validation_score=EXCLUDED.validation_score,
                               validation_checks=EXCLUDED.validation_checks,
                               validation_issues=EXCLUDED.validation_issues, review_status=EXCLUDED.review_status
                           RETURNING id""",
                        (version_id, s.plain_summary, json.dumps(s.key_points), json.dumps(s.conditions),
                         json.dumps(s.eligibility), json.dumps(s.exceptions), s.who_is_affected, s.action_required,
                         json.dumps(s.evidence), model, s.model_confidence, v.status, v.score,
                         json.dumps(v.checks, default=str), json.dumps(v.issues), review))
            sid = cur.fetchone()["id"]
        self.conn.commit()
        return sid

    def save_chunks(self, version_id: int, items: list[tuple[str, str, list[float]]], model: str) -> int:
        """items: (kind, content, embedding)."""
        self._register()
        import numpy as np
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM chunks WHERE version_id=%s", (version_id,))
            idx: dict[str, int] = {}
            for kind, content, emb in items:
                i = idx.get(kind, 0)
                idx[kind] = i + 1
                cur.execute("""INSERT INTO chunks (version_id, chunk_index, kind, content, embedding, embedding_model)
                               VALUES (%s,%s,%s,%s,%s,%s)""",
                            (version_id, i, kind, content, np.array(emb, dtype=np.float32), model))
        self.conn.commit()
        return len(items)

    # ------------------------------------------------------------- queries
    def search(self, query_embedding: list[float], k: int = 5, doc_type: str | None = None,
               category: str | None = None, current_only: bool = True) -> list[dict]:
        self._register()
        import numpy as np
        where, params = ["d.duplicate_of IS NULL"], []
        if current_only:
            where.append("v.is_current")
        if doc_type:
            where.append("m.doc_type=%s"); params.append(doc_type)
        if category:
            where.append("%s = ANY(m.tax_categories)"); params.append(category)
        sql = f"""SELECT DISTINCT ON (score_rank.version_id) * FROM (
                    SELECT c.version_id, c.kind, c.content, d.url, m.document_number, m.title, m.doc_type,
                           m.publication_date, m.effective_date, v.version_no, v.is_current,
                           1 - (c.embedding <=> %s) AS similarity
                    FROM chunks c JOIN document_versions v ON v.id=c.version_id
                    JOIN documents d ON d.id=v.document_id
                    LEFT JOIN document_metadata m ON m.version_id=v.id
                    WHERE {' AND '.join(where)}
                    ORDER BY c.embedding <=> %s LIMIT %s) score_rank
                  ORDER BY score_rank.version_id, similarity DESC"""
        q = np.array(query_embedding, dtype=np.float32)
        with self.conn.cursor() as cur:
            cur.execute(sql, [q, *params, q, k * 4])
            rows = cur.fetchall()
        return sorted(rows, key=lambda r: -r["similarity"])[:k]

    def review_queue(self, limit: int = 50) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM v_review_queue LIMIT %s", (limit,))
            return cur.fetchall()

    def set_review(self, summary_id: int, status: str, reviewer: str, notes: str | None = None,
                   corrected_summary: str | None = None) -> None:
        assert status in {"approved", "rejected"}
        with self.conn.cursor() as cur:
            cur.execute("""UPDATE summaries SET review_status=%s, reviewer=%s, review_notes=%s, reviewed_at=now(),
                               plain_summary=COALESCE(%s, plain_summary) WHERE id=%s""",
                        (status, reviewer, notes, corrected_summary, summary_id))
        self.conn.commit()

    def history(self, url: str) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute("""SELECT v.id, v.version_no, v.is_current, v.fetched_at, v.superseded_at, v.change_summary,
                                  m.effective_date, m.document_number
                           FROM document_versions v JOIN documents d ON d.id=v.document_id
                           LEFT JOIN document_metadata m ON m.version_id=v.id
                           WHERE d.url=%s ORDER BY v.version_no""", (url,))
            return cur.fetchall()

    def stats(self) -> dict:
        with self.conn.cursor() as cur:
            cur.execute("""SELECT
                (SELECT count(*) FROM documents WHERE duplicate_of IS NULL) AS documents,
                (SELECT count(*) FROM documents WHERE duplicate_of IS NOT NULL) AS duplicates,
                (SELECT count(*) FROM document_versions) AS versions,
                (SELECT count(*) FROM summaries) AS summaries,
                (SELECT count(*) FROM summaries WHERE review_status='pending') AS pending_review,
                (SELECT count(*) FROM chunks) AS chunks""")
            out = dict(cur.fetchone())
            cur.execute("SELECT doc_type, count(*) n FROM v_current_documents GROUP BY 1 ORDER BY 2 DESC")
            out["by_type"] = {r["doc_type"]: r["n"] for r in cur.fetchall()}
        return out

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()


def _change_summary(old: str, new: str) -> str:
    a, b = old.splitlines(), new.splitlines()
    added = removed = 0
    for line in difflib.unified_diff(a, b, lineterm="", n=0):
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    ratio = difflib.SequenceMatcher(None, old[:50000], new[:50000], autojunk=False).ratio()
    return f"{added} line(s) added, {removed} removed; similarity {ratio:.0%}"


def _storable(text: str | None) -> str | None:
    """PostgreSQL text cannot hold NUL bytes or lone UTF-16 surrogates (half an emoji from a broken PDF layer)."""
    import re
    return re.sub("[\ud800-\udfff\x00]", "", text) if text else text
