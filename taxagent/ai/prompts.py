"""Prompt templates. Kept in one place so they can be reviewed by a tax expert."""
from ..models import TAX_CATEGORIES

SYSTEM_ANALYST = (
    "You are a meticulous Indian direct-tax research analyst. You read official Indian Income Tax "
    "documents (Income-tax Act 1961 and Income-tax Act 2025, Income-tax Rules, CBDT circulars, "
    "notifications, orders and press releases). Use ONLY the document text you are given: never add "
    "facts, numbers, dates or section numbers that are not in it. If something is not stated, use null "
    "or an empty list. Note that the Income-tax Act, 2025 renumbers sections of the 1961 Act: always "
    "record which Act a section belongs to when the document says so. Always answer with a single JSON object."
)

METADATA_SCHEMA = """{
  "doc_type": "act|rule|circular|notification|press_release|order|faq|other",
  "doc_type_confidence": 0.0-1.0,
  "title": "string|null",
  "document_number": "e.g. 'Circular No. 3/2025' or 'Notification No. 45/2024'|null",
  "tax_categories": ["1-3 of: %s"],
  "section_references": ["section numbers as written, e.g. '80C', '194J', '10(10D)'"],
  "rule_references": ["Income-tax Rules numbers, e.g. '11UA'"],
  "acts_referenced": ["e.g. 'Income-tax Act, 1961'"],
  "publication_date": "YYYY-MM-DD|null (date the document was issued/dated)",
  "effective_date": "YYYY-MM-DD|null (date the provision takes effect, only if stated)",
  "assessment_years": ["e.g. '2025-26'"],
  "financial_years": ["e.g. '2024-25'"],
  "issuing_authority": "string|null",
  "amends_or_supersedes": ["documents/provisions this amends, supersedes or modifies"],
  "keywords": ["up to 10 short topical keywords, include Form numbers"]
}""" % ", ".join(TAX_CATEGORIES)

METADATA_USER = """Classify this document and extract its metadata.
Source listing title (may be empty): {title}
Source type hint: {hint}

DOCUMENT TEXT:
\"\"\"
{text}
\"\"\""""

SUMMARY_SCHEMA = """{
  "plain_summary": "120-250 words in plain English for a non-expert taxpayer: what this document does, who it affects, from when",
  "key_points": ["3-8 short bullet points"],
  "conditions": ["conditions that must be met, as stated"],
  "eligibility": ["who is eligible / covered, as stated"],
  "exceptions": ["exclusions / cases where it does not apply, as stated"],
  "who_is_affected": "string|null",
  "action_required": "what the taxpayer/deductor must do and by when, or null",
  "evidence": ["for EACH key point, one short VERBATIM quote (8-30 words) copied exactly from the text that supports it"],
  "model_confidence": 0.0-1.0
}"""

SUMMARY_USER = """Write a plain-language explanation of this {doc_type} ({document_number}).
Known metadata: sections {sections}; publication date {publication_date}; effective date {effective_date}.
Do not state any amount, percentage, date or section number that does not appear in the text.

DOCUMENT TEXT:
\"\"\"
{text}
\"\"\""""

CHUNK_NOTES_USER = """This is part {i} of {n} of a long {doc_type}. List the substantive provisions in this part as
JSON {{"notes": ["one line per provision, keep section numbers, amounts and dates exactly as written"],
"evidence": ["short verbatim quotes supporting the notes"]}}.

TEXT:
\"\"\"
{text}
\"\"\""""

VERIFY_SCHEMA = """{
  "supported": true|false,
  "unsupported_claims": ["claims in the summary not supported by the source"],
  "misstatements": ["claims that contradict the source (wrong number/date/section/scope)"],
  "omissions": ["important conditions or exceptions the summary leaves out"],
  "score": 0.0-1.0
}"""

VERIFY_USER = """Check this AI summary strictly against the source text. Every claim must be supported.

SUMMARY:
{summary}

SOURCE TEXT:
\"\"\"
{text}
\"\"\""""
