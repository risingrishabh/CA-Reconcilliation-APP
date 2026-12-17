"""Plain-English notes (P7): a short summary, the CA action, who is affected and an impact level per item.

Notes live in ``taxagent/notes.json``, keyed by the document's official URL. Each note stores the content hash of
the version it was written from: when the source changes, the note is held back ("source changed") until it is
rewritten. A note is labelled "AI summary, not yet checked" until a CA signs the record off (record_reviews), and
"AI summary, checked by CA on <date>" once the sign-off covers the same version.

Items without a written note get an *estimated* impact from their number and title (shown as estimated).
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from .models import UPDATE_DOC_TYPES

PATH = Path(__file__).with_name("notes.json")
IMPACTS = ("high", "medium", "low")
IMPACT_HELP = {"high": "changes tax, a rate or a due date", "medium": "a procedure or a form",
               "low": "administrative (appointments, jurisdiction)"}
TAGS = {  # who-is-affected tags, shown as words
    "gst-registered": "GST registered persons", "composition": "Composition dealers", "e-commerce-seller": "Sellers on e-commerce",
    "e-commerce-operator": "E-commerce operators", "isd": "Input Service Distributors", "exporter": "Exporters",
    "non-resident-taxable-person": "Non-resident taxable persons", "scrap-trade": "Scrap and waste traders",
    "gst-tds-deductor": "GST TDS deductors", "unregistered-supplier": "Unregistered suppliers",
    "e-invoice-taxpayer": "E-invoicing taxpayers", "recipient-rcm": "Buyers paying reverse charge",
    "importer-of-services": "Importers of services", "fertiliser-trade": "Fertiliser traders", "tyre-trade": "Tyre makers and retreaders",
    "agri-produce-trade": "Agri-produce traders", "hotel-restaurant-catering": "Hotels, restaurants and caterers",
    "gta-transport": "Goods transport agencies", "warehousing": "Warehousing", "air-transport": "Air transport operators",
    "shipping-company": "Shipping companies", "delivery-services": "Delivery service providers", "toll-concessionaire": "Toll concessionaires",
    "manufacturer-trader": "Manufacturers and traders", "used-car-dealer": "Used vehicle dealers", "research-institution": "Research institutions",
    "vehicle-leasing": "Vehicle lessors", "bank-nbfc": "Banks and NBFCs", "registration-applicant": "Registration applicants",
    "appellant": "Appellants", "multi-state-business": "Multi-location businesses", "motor-dealer": "Motor vehicle dealers",
    "foreign-company": "Foreign companies", "data-centre": "Data centres", "new-development-bank": "New Development Bank",
    "non-resident": "Non-residents", "government": "Government", "tp-assessee": "Transfer pricing cases", "ifsc-unit": "IFSC units",
    "deductor": "TDS deductors", "trust": "Trusts and NPOs", "fpi": "Foreign portfolio investors",
    "assessee-with-penalty": "Assessees facing penalty", "officers": "Tax officers", "auditee": "Tax audit cases",
    "individual": "Individuals", "huf": "HUFs", "reporting-entity": "Reporting entities", "company": "Companies",
    "firm-llp": "Firms and LLPs",
}

# estimated impact for items without a note (number + title only)
_HIGH = re.compile(r"\(rate\)|\brates?\b|due date|extend|extension|exempt|threshold|late fee|waiv|tolerance|interest\b"
                   r"|no deduction|lower deduction|amnesty|levy|cess", re.I)
_LOW = re.compile(r"corrigendum|appoint|jurisdiction|\bofficers?\b|authori[sz]|subordinate|designat|specifies .*(?:secretary|"
                  r"commissioner|authority)|empower|transfer of (?:officers|charge)", re.I)


@lru_cache(maxsize=1)
def _load(mtime: float) -> dict[str, dict]:
    data = json.loads(PATH.read_text(encoding="utf-8")) if PATH.exists() else {}
    return data.get("notes", {})


def all_notes() -> dict[str, dict]:
    return _load(PATH.stat().st_mtime if PATH.exists() else 0.0)


def estimate(number: str | None, title: str | None) -> str:
    t = f"{number or ''} {title or ''}"
    return "low" if _LOW.search(t) and not re.search(r"\(rate\)", t, re.I) else "high" if _HIGH.search(t) else "medium"


def _d(v) -> str | None:
    if isinstance(v, datetime):
        return v.date().isoformat()
    return v.isoformat() if isinstance(v, date) else v


def for_row(x: dict[str, Any]) -> dict[str, Any]:
    """The note for one document row (needs url, content_hash; reviewer, verified_hash, verified_at if signed off;
    document_number, title for the estimate). Keys: impact, impact_basis (note|estimated), and when a note applies:
    note (the stored note), state (current|changed), label."""
    n = all_notes().get(x.get("url") or "")
    if n and n.get("content_hash") == x.get("content_hash"):
        checked = x.get("reviewer") and x.get("verified_hash") == x.get("content_hash")
        label = (f"AI summary, checked by CA ({x['reviewer']}) on {_d(x.get('verified_at'))}" if checked
                 else "AI summary, not yet checked by a CA")
        return {"impact": n["impact"], "impact_basis": "note", "note": n, "state": "current", "label": label,
                "checked_on": _d(x.get("verified_at")) if checked else None}
    est = estimate(x.get("document_number"), x.get("title"))
    if n:   # written for an older version of the source
        return {"impact": n["impact"], "impact_basis": "note", "note": n, "state": "changed",
                "label": "Source changed since this note was written: note held back until it is rewritten"}
    return {"impact": est, "impact_basis": "estimated"}


def impact_map(repo) -> dict[int, dict[str, Any]]:
    """document_id -> for_row() for every notification / circular (one query)."""
    rows = repo.query("""SELECT c.document_id, c.url, c.document_number, c.title, v.content_hash,
                                rr.reviewer, rr.verified_hash, rr.verified_at
                         FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
                         LEFT JOIN record_reviews rr ON rr.document_id = c.document_id
                         WHERE c.doc_type = ANY(%s)""", (list(UPDATE_DOC_TYPES),))
    return {r["document_id"]: for_row(r) for r in rows}


def high_ids(repo) -> list[int]:
    return sorted(i for i, v in impact_map(repo).items() if v["impact"] == "high")


def tag_label(t: str) -> str:
    return TAGS.get(t, t.replace("-", " ").capitalize())
