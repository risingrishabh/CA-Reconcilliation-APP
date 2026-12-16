"""GST law from CBIC's Tax Information Portal (https://taxinformation.cbic.gov.in).

The portal is CBIC's official repository of GST Acts, Rules, notifications and circulars. Its pages are
built from the same public JSON endpoints used here, so each document comes with the publisher's own
number, title, date and category. Those are treated as authoritative.

Endpoints (taxId 1000001 = GST):
  api/cbic-act-msts/fetchActs/{taxId}                                     Acts (full text as HTML and PDF)
  api/cbic-rule-msts/fetchRules/{taxId}                                   Rules
  api/cbic-notification-msts/fetchNotificationByCategory/{taxId}/{cat}    notifications, one category at a time
  api/cbic-circular-msts/fetchAllCircularsByTaxId/{taxId}                 circulars
  content/html/{path}   document HTML;   content/pdf/{path}   {"data": "<base64 PDF>"}
"""
from __future__ import annotations

import base64
import json
import logging
import re
from datetime import date
from typing import Iterable
from urllib.parse import quote

from ..fetch import Fetcher, FetchError
from ..models import DocType, DocumentRef, LawDomain, RawDocument
from .base import Source

log = logging.getLogger(__name__)

PORTAL = "https://taxinformation.cbic.gov.in"
GST_TAX_ID = 1000001
GST_NOTIFICATION_CATEGORIES = [
    "Central Tax", "Central Tax (Rate)", "Integrated Tax", "Integrated Tax (Rate)",
    "Union Territory Tax", "Union Territory Tax (Rate)", "Compensation Cess", "Compensation Cess (Rate)",
]


def _date(v) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _file_url(kind: str, path: str) -> str:
    return f"{PORTAL}/content/{kind}/" + quote(path.replace("\\", "/").lstrip("/"), safe="/")


def _number(prefix: str, raw: str | None, category: str | None = None) -> str | None:
    if not raw or not raw.strip():
        return None
    n = re.sub(r"\s*-\s*", "-", " ".join(raw.split()))
    if not re.search(r"\d", n):                  # e.g. "Corrigendum": not a numbered notification
        return f"{n} ({category})" if category else n
    return f"{prefix} No. {n}"


class CbicGstSource(Source):
    """One of: kind='laws' (Acts + Rules), 'notifications', 'circulars'."""

    def __init__(self, name: str, fetcher: Fetcher, kind: str, max_docs: int | None = None,
                 categories: list[str] | None = None, tax_id: int = GST_TAX_ID):
        if kind not in {"laws", "notifications", "circulars"}:
            raise ValueError(f"unknown CBIC kind {kind!r}")
        self.name, self.fetcher, self.kind = name, fetcher, kind
        self.max_docs = max_docs
        self.categories = categories or GST_NOTIFICATION_CATEGORIES
        self.tax_id = tax_id

    # ------------------------------------------------------------- discovery
    def _json(self, path: str) -> list[dict]:
        res = self.fetcher.get(f"{PORTAL}/api/{path}")
        data = json.loads(res.content)
        if not isinstance(data, list):
            raise FetchError(f"{path}: unexpected response")
        return data

    def discover(self) -> Iterable[DocumentRef]:
        refs = list(self._discover_all())
        # Newest first, so a limited or cancelled run still gets the latest documents.
        refs.sort(key=lambda r: (r.listed_date or date.min), reverse=True)
        if self.kind == "laws":                       # Acts before Rules, each newest first
            refs.sort(key=lambda r: 0 if r.hint_doc_type == DocType.ACT else 1)
        return refs[: self.max_docs] if self.max_docs else refs

    def _discover_all(self) -> Iterable[DocumentRef]:
        if self.kind == "laws":
            for a in self._json(f"cbic-act-msts/fetchActs/{self.tax_id}"):
                ref = self._law_ref(a, a.get("actName"), DocType.ACT, "acts", a.get("issueDt"))
                if ref:
                    yield ref
            for r in self._json(f"cbic-rule-msts/fetchRules/{self.tax_id}"):
                ref = self._law_ref(r, r.get("ruleDocName"), DocType.RULE, "rules", r.get("issueDt"),
                                    r.get("ruleCategory"))
                if ref:
                    yield ref
        elif self.kind == "notifications":
            for cat in self.categories:
                try:
                    rows = self._json(f"cbic-notification-msts/fetchNotificationByCategory/{self.tax_id}/"
                                      + quote(cat))
                except FetchError as e:
                    log.warning("[%s] category %s failed: %s", self.name, cat, e)
                    continue
                for n in rows:
                    ref = self._update_ref(n, n.get("notificationNo"), n.get("notificationName"),
                                           n.get("notificationDt"), n.get("notificationCategory") or cat,
                                           DocType.NOTIFICATION, "notifications")
                    if ref:
                        yield ref
        else:
            for c in self._json(f"cbic-circular-msts/fetchAllCircularsByTaxId/{self.tax_id}"):
                ref = self._update_ref(c, c.get("circularNo"), c.get("circularName"), c.get("circularDt"),
                                       c.get("circularCategory") or "Circulars", DocType.CIRCULAR, "circulars")
                if ref:
                    yield ref

    def _law_ref(self, row: dict, title: str | None, dt: DocType, section: str, issued,
                 category: str | None = None) -> DocumentRef | None:
        html_path, pdf_path = row.get("contentHtmlFilePath"), row.get("contentFilePath")
        if not title or not (html_path or pdf_path):
            return None                                  # listed without a document (yet)
        return DocumentRef(
            source=self.name, url=f"{PORTAL}/content-page/tax/gst/{section}#{dt.value}-{row['id']}",
            title=" ".join(title.split()), listed_date=_date(issued), hint_doc_type=dt,
            law_domain=LawDomain.GST, category=category or ("Acts" if dt == DocType.ACT else "Rules"),
            authoritative=True,
            fingerprint="|".join(str(row.get(k) or "") for k in
                                 ("contentHtmlFilePath", "contentFilePath", "amendDt", "updatedDt", "isActive")),
            extra={"html_path": html_path, "pdf_path": pdf_path, "amended": str(row.get("amendDt") or "")[:10],
                   "law_status": "in_force" if (row.get("isActive") or "Y") == "Y" else "repealed"})

    def _update_ref(self, row: dict, number, title, issued, category, dt: DocType,
                    section: str) -> DocumentRef | None:
        path = row.get("docFilePath")
        if not path or (row.get("isActive") or "Y") != "Y":
            return None
        prefix = "Notification" if dt == DocType.NOTIFICATION else "Circular"
        return DocumentRef(
            source=self.name, url=f"{PORTAL}/content-page/tax/gst/{section}#{dt.value}-{row['id']}",
            title=" ".join((title or "").split()), external_id=_number(prefix, number, category),
            listed_date=_date(issued), hint_doc_type=dt, law_domain=LawDomain.GST,
            category=" ".join(category.split()), authoritative=True,
            fingerprint="|".join(str(row.get(k) or "") for k in ("docFilePath", "amendDt", "updatedDt", "isOmitted")),
            extra={"pdf_path": path, "omitted": (row.get("isOmitted") or "") == "Y"})

    # -------------------------------------------------------------- download
    def download(self, ref: DocumentRef) -> RawDocument:
        html_path, pdf_path = ref.extra.get("html_path"), ref.extra.get("pdf_path")
        if html_path:
            # Acts and Rules: the portal's HTML is the consolidated, readable text.
            res = self.fetcher.get(_file_url("html", html_path))
            if len(res.content) > 500:
                ref.extra["detail_page"] = _file_url("html", html_path)
                return RawDocument(ref=ref, content=res.content, mime_type="text/html")
        if not pdf_path:
            raise FetchError(f"{ref.url}: no document file listed")
        res = self.fetcher.get(_file_url("pdf", pdf_path))
        content = res.content
        if not content.strip():
            raise FetchError(f"{ref.url}: the portal returned an empty file for {pdf_path} (missing on CBIC's side; "
                             "retried on the next sync)")
        if not content.startswith(b"%PDF"):
            try:
                content = base64.b64decode(json.loads(content)["data"])
            except (ValueError, KeyError, TypeError) as e:
                raise FetchError(f"{ref.url}: unexpected file response") from e
        if not content.startswith(b"%PDF"):
            raise FetchError(f"{ref.url}: file is not a PDF")
        ref.extra["detail_page"] = _file_url("pdf", pdf_path)
        return RawDocument(ref=ref, content=content, mime_type="application/pdf")
