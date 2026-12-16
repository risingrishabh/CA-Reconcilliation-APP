"""Income tax filing law from the Income Tax Department's e-filing portal (https://www.incometax.gov.in).

For every taxpayer type the portal publishes one page per assessment year: which ITR and forms apply,
the tax slabs (old and new regime, surcharge, cess, MAT / AMT) and the deductions that can be claimed.
Its Downloads page lists ITR-1 to ITR-7 for the current assessment year with the official utilities and
the CBDT validation rules for each return. These are what a CA works from when filing, so they are
collected here:

  kind="guides"   the taxpayer pages (HTML, kept as the article only, so tables such as slabs survive)
  kind="itr"      one overview per ITR (who may use it, official files and release dates) and the
                  ITR's validation rules (PDF)

Taxpayer groups follow the portal's own menu: Individual / HUF, Company, Non-Company, Tax Professionals.
"""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import date, datetime
from html import escape
from typing import Iterable
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..fetch import Fetcher, FetchError
from ..models import DocType, DocumentRef, LawDomain, RawDocument
from .base import Source

log = logging.getLogger(__name__)

PORTAL = "https://www.incometax.gov.in"
DOWNLOADS = f"{PORTAL}/iec/foportal/downloads/income-tax-returns"

# (portal path, taxpayer group, the portal's name for the taxpayer type). Paths come from the portal's menu.
GUIDE_PAGES: list[tuple[str, str, str]] = [
    ("/iec/foportal/help/individual/return-applicable-1", "individual_huf", "Salaried Employees"),
    ("/iec/foportal/help/individual-business-profession", "individual_huf", "Business / Profession"),
    ("/iec/foportal/help/individual/return-applicable-2", "individual_huf", "Senior / Super Senior Citizen"),
    ("/iec/foportal/help/individual/return-applicable-0", "individual_huf", "Non Resident"),
    ("/iec/foportal/help/individual/return-applicable", "individual_huf", "Hindu Undivided Family (HUF)"),
    ("/iec/foportal/help/company/return-applicable", "company", "Domestic Company"),
    ("/iec/foportal/help/company/return-applicable-0", "company", "Foreign Company"),
    ("/iec/foportal/help/partnership-firm-llp", "non_company", "Firm / LLP"),
    ("/iec/foportal/help/non-company/return-applicable-0", "non_company", "AOP / BOI / Trust / AJP"),
    ("/iec/foportal/help/non-company/return-applicable", "non_company", "Local Authority"),
    ("/iec/foportal/help/ca/registration", "professional", "Chartered Accountants: registration"),
    ("/iec/foportal/help/ca/servicesavailable", "professional", "Chartered Accountants: services"),
    ("/iec/foportal/help/taxdeductor/registration", "professional", "Tax Deductor & Collector: registration"),
    ("/iec/foportal/help/taxdeductor/servicesavailable", "professional", "Tax Deductor & Collector: services"),
]

# Who files which return (Income-tax Rules: Rule 12). Used to file each ITR under the taxpayer filter.
ITR_TAXPAYERS: dict[str, list[str]] = {
    "ITR-1": ["individual_huf"], "ITR-2": ["individual_huf"], "ITR-3": ["individual_huf"],
    "ITR-4": ["individual_huf", "non_company"], "ITR-5": ["non_company"], "ITR-6": ["company"],
    "ITR-7": ["company", "non_company"],
}
ITR_NAMES = {"ITR-1": "ITR-1 (SAHAJ)", "ITR-4": "ITR-4 (SUGAM)"}

_AY = re.compile(r"\bA\.?Y\.?\s*(20\d\d)\s*-\s*(?:20)?(\d\d)\b|\b(20\d\d)\s*-\s*(?:20)?(\d\d)\b")
_DROP = ["script", "style", "noscript", "nav", "form", "iframe", "svg", "img", "button", "input", "select"]


def _ay(text: str) -> str | None:
    m = _AY.search(text or "")
    if not m:
        return None
    y, n = (m[1], m[2]) if m[1] else (m[3], m[4])
    return f"{y}-{n}"


def _dmy(s: str) -> date | None:
    try:
        return datetime.strptime(s.strip(), "%d-%b-%Y").date()
    except ValueError:
        return None


def _digest(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:32]


def _standalone(title: str, body_html: str, source_url: str) -> bytes:
    """A small self-contained page around collected portal content (kept as the stored original)."""
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{escape(title)}</title>'
            f'<base href="{escape(source_url)}"></head><body><article><h1>{escape(title)}</h1>{body_html}'
            f'<p><small>Source: <a href="{escape(source_url)}">{escape(source_url)}</a></small></p>'
            f'</article></body></html>').encode("utf-8")


def _absolutize(node, base: str) -> None:
    for a in node.find_all("a", href=True):
        a["href"] = urljoin(base, a["href"])


class IncomeTaxPortalSource(Source):
    def __init__(self, name: str, fetcher: Fetcher, kind: str, max_docs: int | None = None,
                 pages: list[tuple[str, str, str]] | None = None):
        if kind not in {"guides", "itr"}:
            raise ValueError(f"unknown Income Tax portal kind {kind!r}")
        self.name, self.fetcher, self.kind, self.max_docs = name, fetcher, kind, max_docs
        self.pages = pages or GUIDE_PAGES

    def discover(self) -> Iterable[DocumentRef]:
        refs = list(self._guides() if self.kind == "guides" else self._itrs())
        return refs[: self.max_docs] if self.max_docs else refs

    # ---------------------------------------------------------------- guides
    def _guides(self) -> Iterable[DocumentRef]:
        for path, group, label in self.pages:
            url = PORTAL + path
            try:
                soup = BeautifulSoup(self.fetcher.get(url).content, "lxml")
            except FetchError as e:
                log.warning("[%s] %s: %s", self.name, url, e)
                continue
            art = soup.find("article")
            if art is None or len(art.get_text(strip=True)) < 150:
                log.warning("[%s] %s: no article content", self.name, url)
                continue
            for t in art(_DROP):
                t.decompose()
            _absolutize(art, url)
            heads = [h.get_text(" ", strip=True) for h in soup.find_all(["h1", "h2"])]
            title = next((h for h in heads if h and h not in ("Main navigation", "Footer")), label)
            if group == "professional":           # those pages are just titled "Registration" etc.
                title = label
            body = art.decode_contents()
            ay = _ay(title)
            yield DocumentRef(
                source=self.name, url=url, title=title, hint_doc_type=DocType.GUIDE,
                law_domain=LawDomain.INCOME_TAX, category=label, authoritative=True,
                fingerprint=_digest(body),
                extra={"content": _standalone(title, body, url), "taxpayer_types": [group],
                       "assessment_years": [ay] if ay else [], "detail_page": url})

    # ------------------------------------------------------------------- ITR
    def _itrs(self) -> Iterable[DocumentRef]:
        soup = BeautifulSoup(self.fetcher.get(DOWNLOADS).content, "lxml")
        sel = soup.find("select", attrs={"name": re.compile("assessment_year")})
        opt = sel.find("option", selected=True) if sel else None
        ay = _ay(opt.get_text() if opt else "") or _ay(soup.get_text(" ")[:20000])
        if not ay:
            raise FetchError(f"{DOWNLOADS}: could not tell the assessment year")
        for row in soup.select("div.views-row"):
            head = row.select_one(".views-accordion-header a")
            m = re.fullmatch(r"ITR\s*-?\s*(\d)", head.get_text(" ", strip=True) if head else "")
            if not m:
                continue                       # e.g. the Common Offline Utility (software only)
            itr = f"ITR-{m[1]}"
            name = ITR_NAMES.get(itr, itr)
            desc_node = row.select_one(".views-field-field-income-tax-returns-descrip")
            desc = desc_node.get_text(" ", strip=True) if desc_node else ""
            files, dates, validation = [], [], None
            for line in row.select(".d-flex"):
                a = line.find("a", href=True)
                size = (line.select_one(".gry-ft").get_text(" ", strip=True) if line.select_one(".gry-ft") else "")
                if a:
                    href = urljoin(DOWNLOADS, a["href"])
                    label = a.get_text(" ", strip=True)
                    files.append((label, href, size))
                    if label.lower().startswith("validation") and href.lower().endswith(".pdf"):
                        validation = href
                else:
                    txt = " ".join(line.get_text(" ", strip=True).split())
                    if txt:
                        dates.append(txt)
            latest = max((d for d in (_dmy(x.rsplit(" ", 1)[-1]) for x in dates) if d), default=None)
            rows_html = "".join(
                f'<tr><td><a href="{escape(h)}">{escape(lbl)}</a></td><td>{escape(sz)}</td></tr>' for lbl, h, sz in files)
            body = (f"<h2>Who can use {escape(name)} (AY {ay})</h2><p>{escape(desc)}</p>"
                    f"<h2>Official files</h2><table><thead><tr><th>File</th><th>Version / size</th></tr></thead>"
                    f"<tbody>{rows_html}</tbody></table>"
                    + ("<h2>Release dates</h2><ul>" + "".join(f"<li>{escape(d)}</li>" for d in dates) + "</ul>"
                       if dates else ""))
            title = f"{name} for AY {ay}"
            common = dict(law_domain=LawDomain.INCOME_TAX, category=itr, authoritative=True,
                          hint_doc_type=DocType.RETURN_FORM, listed_date=latest)
            extra = {"taxpayer_types": ITR_TAXPAYERS.get(itr, []), "assessment_years": [ay]}
            yield DocumentRef(
                source=self.name, url=f"{DOWNLOADS}#{itr.lower()}-ay-{ay}", title=title,
                external_id=f"{itr} (AY {ay})", fingerprint=_digest(body),
                extra={**extra, "content": _standalone(title, body, DOWNLOADS), "detail_page": DOWNLOADS,
                       "itr": itr, "description": desc}, **common)
            if validation:
                vt = f"{itr}: validation rules for AY {ay}"
                yield DocumentRef(
                    source=self.name, url=f"{DOWNLOADS}#{itr.lower()}-validation-rules-ay-{ay}", title=vt,
                    external_id=f"{itr} validation rules (AY {ay})", fingerprint=validation,
                    extra={**extra, "pdf_url": validation, "detail_page": validation, "itr": itr}, **common)

    # -------------------------------------------------------------- download
    def download(self, ref: DocumentRef) -> RawDocument:
        if ref.extra.get("content"):
            return RawDocument(ref=ref, content=ref.extra["content"], mime_type="text/html")
        url = ref.extra.get("pdf_url")
        if not url:
            raise FetchError(f"{ref.url}: nothing to download")
        res = self.fetcher.get(url)
        if not res.content.startswith(b"%PDF"):
            raise FetchError(f"{url}: file is not a PDF")
        return RawDocument(ref=ref, content=res.content, mime_type="application/pdf")
