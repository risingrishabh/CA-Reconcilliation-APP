"""AI processing: classification/metadata extraction and summarisation."""
from __future__ import annotations

import json
import logging
from datetime import date

from ..models import TAX_CATEGORIES, DocType, DocumentMetadata, Summary
from . import prompts, rules
from .llm import LLMClient

log = logging.getLogger(__name__)

MAX_SINGLE_PASS_CHARS = 40_000     # ~10k tokens
CHUNK_CHARS = 12_000
MAX_CHUNKS = 8


def _date(v) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _list(v) -> list[str]:
    if not v:
        return []
    if isinstance(v, str):
        return [v]
    return [str(x).strip() for x in v if str(x).strip()]


def _head_tail(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = int(limit * 0.8)
    return text[:head] + "\n...[middle omitted]...\n" + text[-(limit - head):]


def extract_metadata(llm: LLMClient, text: str, title: str = "", hint: DocType | None = None) -> DocumentMetadata:
    base = rules.extract_metadata(text, hint, title or None)
    if llm.offline:
        return base
    try:
        data = llm.chat_json(prompts.SYSTEM_ANALYST,
                             prompts.METADATA_USER.format(title=title, hint=hint.value if hint else "unknown",
                                                          text=_head_tail(text, 24_000)),
                             prompts.METADATA_SCHEMA)
    except Exception as e:
        log.warning("LLM metadata extraction failed, using rule-based result: %s", e)
        return base
    try:
        dt = DocType(str(data.get("doc_type", "other")).lower())
    except ValueError:
        dt = base.doc_type
    cats = [c for c in _list(data.get("tax_categories")) if c in TAX_CATEGORIES] or base.tax_categories
    # Merge: LLM primary, rules fill gaps. Validation later cross-checks both.
    return DocumentMetadata(
        doc_type=dt,
        doc_type_confidence=float(data.get("doc_type_confidence") or 0.7),
        title=data.get("title") or base.title,
        document_number=data.get("document_number") or base.document_number,
        tax_categories=cats,
        section_references=list(dict.fromkeys(_list(data.get("section_references")) + base.section_references))[:40],
        rule_references=list(dict.fromkeys(_list(data.get("rule_references")) + base.rule_references))[:20],
        acts_referenced=_list(data.get("acts_referenced")) or base.acts_referenced,
        publication_date=_date(data.get("publication_date")) or base.publication_date,
        effective_date=_date(data.get("effective_date")) or base.effective_date,
        assessment_years=_list(data.get("assessment_years")) or base.assessment_years,
        financial_years=_list(data.get("financial_years")) or base.financial_years,
        issuing_authority=data.get("issuing_authority") or base.issuing_authority,
        amends_or_supersedes=_list(data.get("amends_or_supersedes")) or base.amends_or_supersedes,
        keywords=_list(data.get("keywords"))[:10] or base.keywords,
    )


def summarize(llm: LLMClient, text: str, meta: DocumentMetadata) -> Summary:
    if llm.offline:
        return rules.extractive_summary(text, meta)
    truncated = False
    body = text
    extra_evidence: list[str] = []
    if len(text) > MAX_SINGLE_PASS_CHARS:
        # Map step over leading chunks, reduce into one summary.
        chunks = [text[i:i + CHUNK_CHARS] for i in range(0, len(text), CHUNK_CHARS)]
        truncated = len(chunks) > MAX_CHUNKS
        notes: list[str] = []
        for i, ch in enumerate(chunks[:MAX_CHUNKS], 1):
            try:
                d = llm.chat_json(prompts.SYSTEM_ANALYST, prompts.CHUNK_NOTES_USER.format(
                    i=i, n=len(chunks), doc_type=meta.doc_type.value, text=ch))
                notes += _list(d.get("notes"))
                extra_evidence += _list(d.get("evidence"))
            except Exception as e:
                log.warning("chunk %d notes failed: %s", i, e)
        body = text[:6000] + "\n\nNOTES ON THE REST OF THE DOCUMENT:\n- " + "\n- ".join(notes)
    try:
        d = llm.chat_json(prompts.SYSTEM_ANALYST, prompts.SUMMARY_USER.format(
            doc_type=meta.doc_type.value, document_number=meta.document_number or "unnumbered",
            sections=", ".join(meta.section_references[:15]) or "none found",
            publication_date=meta.publication_date or "unknown", effective_date=meta.effective_date or "not stated",
            text=body), prompts.SUMMARY_SCHEMA)
    except Exception as e:
        log.warning("LLM summary failed, using extractive fallback: %s", e)
        s = rules.extractive_summary(text, meta)
        s.truncated = truncated
        return s
    return Summary(
        plain_summary=str(d.get("plain_summary") or "").strip(),
        key_points=_list(d.get("key_points")), conditions=_list(d.get("conditions")),
        eligibility=_list(d.get("eligibility")), exceptions=_list(d.get("exceptions")),
        who_is_affected=d.get("who_is_affected"), action_required=d.get("action_required"),
        evidence=_list(d.get("evidence")) + extra_evidence[:10],
        model_confidence=_float(d.get("model_confidence")), truncated=truncated)


def verify_with_llm(llm: LLMClient, summary: Summary, text: str) -> dict | None:
    """Second-opinion LLM check of the summary against the source (online mode only)."""
    if llm.offline:
        return None
    try:
        return llm.chat_json(prompts.SYSTEM_ANALYST, prompts.VERIFY_USER.format(
            summary=json.dumps(summary.model_dump(exclude={"evidence"}), indent=1),
            text=_head_tail(text, 30_000)), prompts.VERIFY_SCHEMA)
    except Exception as e:
        log.warning("LLM verification failed: %s", e)
        return None


def _float(v) -> float | None:
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return None
