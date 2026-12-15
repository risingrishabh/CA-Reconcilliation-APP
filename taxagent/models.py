"""Data objects passed between pipeline stages."""
from __future__ import annotations

import hashlib
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class DocType(str, Enum):
    ACT = "act"
    RULE = "rule"
    CIRCULAR = "circular"
    NOTIFICATION = "notification"
    PRESS_RELEASE = "press_release"
    ORDER = "order"
    FAQ = "faq"
    OTHER = "other"


TAX_CATEGORIES = [
    "income_from_salary",
    "income_from_house_property",
    "business_and_profession",
    "capital_gains",
    "income_from_other_sources",
    "deductions",            # Chapter VI-A: 80C, 80D ...
    "exemptions",            # Section 10 etc.
    "tds_tcs",
    "advance_tax_and_interest",
    "return_filing",
    "assessment_and_reassessment",
    "appeals_and_penalties",
    "international_taxation_and_transfer_pricing",
    "charitable_trusts",
    "tax_rates_and_regime",
    "procedure_and_administration",
    "other",
]


def sha256(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


class DocumentRef(BaseModel):
    """A document discovered on a source listing page, before download."""
    source: str
    url: str
    title: str = ""
    external_id: str | None = None          # e.g. "Circular No. 3/2024"
    listed_date: date | None = None
    hint_doc_type: DocType | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class RawDocument(BaseModel):
    ref: DocumentRef
    content: bytes
    mime_type: str                          # application/pdf | text/html
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    local_path: str | None = None

    @property
    def content_hash(self) -> str:
        return sha256(self.content)


class ExtractedDocument(BaseModel):
    raw_text: str
    clean_text: str
    pages: int = 1
    ocr_used: bool = False
    ocr_pages: list[int] = Field(default_factory=list)
    quality_score: float = 1.0              # 0..1 heuristic extraction quality
    quality_issues: list[str] = Field(default_factory=list)

    @property
    def text_hash(self) -> str:
        return sha256(self.clean_text)


class DocumentMetadata(BaseModel):
    doc_type: DocType = DocType.OTHER
    doc_type_confidence: float = 0.0
    title: str | None = None
    document_number: str | None = None      # "Circular No. 3/2024", "Notification No. 45/2024"
    tax_categories: list[str] = Field(default_factory=list)
    section_references: list[str] = Field(default_factory=list)   # ["80C", "194J", "10(10D)"]
    rule_references: list[str] = Field(default_factory=list)
    acts_referenced: list[str] = Field(default_factory=list)
    publication_date: date | None = None
    effective_date: date | None = None
    assessment_years: list[str] = Field(default_factory=list)     # ["2024-25"]
    financial_years: list[str] = Field(default_factory=list)
    issuing_authority: str | None = None
    amends_or_supersedes: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)


class Summary(BaseModel):
    plain_summary: str
    key_points: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    eligibility: list[str] = Field(default_factory=list)
    exceptions: list[str] = Field(default_factory=list)
    who_is_affected: str | None = None
    action_required: str | None = None
    # Verbatim source quotes backing the summary (used by validation)
    evidence: list[str] = Field(default_factory=list)
    model_confidence: float | None = None
    truncated: bool = False                 # long document summarised from leading chunks only


class ValidationResult(BaseModel):
    score: float                            # 0..1
    status: str                             # passed | needs_review | failed
    checks: dict[str, Any] = Field(default_factory=dict)
    issues: list[str] = Field(default_factory=list)

    @property
    def needs_review(self) -> bool:
        return self.status != "passed"
