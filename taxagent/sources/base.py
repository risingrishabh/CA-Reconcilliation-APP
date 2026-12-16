"""Source adapters: discover documents on official sites and download them.

Each source is a small, declarative adapter (listing URLs + link patterns), so a
change in a government site's markup means editing one entry in
``registry.py`` rather than code. Discovery is deliberately tolerant: it scans
every anchor on the listing page and keeps those whose URL or text matches the
source's patterns, instead of relying on a single brittle CSS path.
"""
from __future__ import annotations

import logging
import mimetypes
import re
from abc import ABC, abstractmethod
from datetime import date, datetime
from pathlib import Path
from typing import Iterable
from urllib.parse import urldefrag, urljoin, urlparse

from bs4 import BeautifulSoup

from ..fetch import Fetcher, FetchError
from ..models import DocType, DocumentRef, LawDomain, RawDocument

log = logging.getLogger(__name__)

DATE_PATTERNS = [
    (re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b"), "dmy"),
    (re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b"), "d_mon_y"),
    (re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b"), "mon_d_y"),
]
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

NUMBER_RE = re.compile(
    r"\b(Circular|Notification|Order|Press\s+Release|Instruction)\s*(?:No\.?|Number)?\s*[:\-]?\s*"
    r"([A-Z]?\d+[A-Z]?\s*/\s*\d{4}(?:\s*-\s*[A-Za-z.]+)?)", re.I)


def parse_date(text: str) -> date | None:
    for rx, kind in DATE_PATTERNS:
        for m in rx.finditer(text or ""):
            try:
                if kind == "dmy":
                    d, mo, y = int(m[1]), int(m[2]), int(m[3])
                elif kind == "d_mon_y":
                    d, mo, y = int(m[1]), MONTHS.get(m[2][:3].lower()), int(m[3])
                else:
                    mo, d, y = MONTHS.get(m[1][:3].lower()), int(m[2]), int(m[3])
                if mo and 1950 <= y <= 2100:
                    return date(y, mo, d)
            except (ValueError, TypeError):
                continue
    return None


def find_document_number(text: str) -> str | None:
    m = NUMBER_RE.search(text or "")
    if not m:
        return None
    kind = re.sub(r"\s+", " ", m[1]).title()
    num = re.sub(r"\s+", "", m[2])
    return f"{kind} No. {num}"


class Source(ABC):
    name: str = "source"

    @abstractmethod
    def discover(self) -> Iterable[DocumentRef]:
        ...

    @abstractmethod
    def download(self, ref: DocumentRef) -> RawDocument:
        ...


class ListingSource(Source):
    """Generic adapter for 'listing page -> document links' style sites."""

    def __init__(self, name: str, fetcher: Fetcher, listing_urls: list[str],
                 link_patterns: list[str], doc_type: DocType | None = None,
                 render_js: bool = False, max_docs: int = 25,
                 download_dir: Path | None = None, title_must_match: str | None = None,
                 follow_detail_pages: bool = True, law_domain: LawDomain | None = None,
                 url_rewrites: list[tuple[str, str]] | None = None, category: str | None = None,
                 row_class: str | None = None, date_pattern: str | None = None):
        self.name = name
        self.fetcher = fetcher
        self.listing_urls = listing_urls
        self.link_res = [re.compile(p, re.I) for p in link_patterns]
        self.title_re = re.compile(title_must_match, re.I) if title_must_match else None
        self.doc_type = doc_type
        self.render_js = render_js
        self.max_docs = max_docs
        self.download_dir = download_dir
        self.follow_detail_pages = follow_detail_pages
        self.law_domain = law_domain
        self.category = category
        # e.g. [("//wwwnew.", "//www.")]: the same file linked under two host names is one document
        self.url_rewrites = url_rewrites or []
        # Where a listing puts each item in an element of a known class, and its posting date in a fixed
        # format, use those: the description text often mentions other dates (e.g. of the notification amended).
        self.row_class = row_class
        self.date_re = re.compile(date_pattern) if date_pattern else None

    # ------------------------------------------------------------- discovery
    def parse_listing(self, html: str, base_url: str) -> list[DocumentRef]:
        soup = BeautifulSoup(html, "lxml")
        refs: dict[str, DocumentRef] = {}
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if href.startswith(("javascript:", "mailto:", "#")):
                continue
            url = urldefrag(urljoin(base_url, href)).url
            for old, new in self.url_rewrites:
                url = url.replace(old, new)
            text = " ".join(a.get_text(" ", strip=True).split())
            # Context = the enclosing row/list item: titles and dates usually live there.
            row = (a.find_parent(class_=self.row_class) if self.row_class else None) or a.find_parent(["tr", "li", "div", "p"])
            context = " ".join(row.get_text(" ", strip=True).split()) if row else text
            if not any(rx.search(url) or rx.search(text) for rx in self.link_res):
                continue
            if self.title_re and not self.title_re.search(context):
                continue
            if url in refs:
                continue
            title = text if len(text) > 12 else context[:300]
            number = _number_from_filename(url) or find_document_number(context)
            hint = self.doc_type
            if hint is None and number:
                hint = {"Circular": DocType.CIRCULAR, "Notification": DocType.NOTIFICATION,
                        "Order": DocType.ORDER, "Press Release": DocType.PRESS_RELEASE}.get(number.split(" No.")[0])
            refs[url] = DocumentRef(
                source=self.name, url=url, title=title, external_id=number,
                listed_date=self._listed_date(context), hint_doc_type=hint, law_domain=self.law_domain,
                category=self.category)
        return list(refs.values())

    def _listed_date(self, context: str):
        if self.date_re and (m := self.date_re.search(context)):
            return parse_date(m.group(0).replace("-", " ")) or parse_date(context)
        return parse_date(context)

    def discover(self) -> Iterable[DocumentRef]:
        count, seen = 0, set()
        for listing in self.listing_urls:
            try:
                res = self.fetcher.get(listing, render_js=self.render_js)
            except FetchError as e:
                log.error("[%s] listing %s failed: %s", self.name, listing, e)
                raise
            for ref in self.parse_listing(res.text, res.url):
                if ref.url in seen:                  # the same item on two pages of a paged list
                    continue
                seen.add(ref.url)
                yield ref
                count += 1
                if count >= self.max_docs:
                    return

    # -------------------------------------------------------------- download
    def download(self, ref: DocumentRef) -> RawDocument:
        res = self.fetcher.get(ref.url)
        # A detail (HTML) page may itself link to the PDF of the document; prefer the PDF.
        if not res.is_pdf and self.follow_detail_pages:
            pdf = _first_pdf_link(res.text, res.url)
            if pdf:
                try:
                    pdf_res = self.fetcher.get(pdf)
                    if pdf_res.is_pdf:
                        ref.extra["detail_page"] = ref.url
                        res = pdf_res
                except FetchError as e:
                    log.warning("[%s] PDF %s failed, keeping HTML page: %s", self.name, pdf, e)
        mime = "application/pdf" if res.is_pdf else "text/html"
        doc = RawDocument(ref=ref, content=res.content, mime_type=mime)
        doc.local_path = self._save(doc, res.url)
        return doc

    def _save(self, doc: RawDocument, url: str) -> str | None:
        if not self.download_dir:
            return None
        ext = ".pdf" if doc.mime_type == "application/pdf" else ".html"
        d = self.download_dir / self.name / datetime.now().strftime("%Y%m%d")
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{doc.content_hash[:16]}{ext}"
        path.write_bytes(doc.content)
        return str(path)


_FILE_NO_RE = re.compile(r"(notification|circular)[-_ .]*(?:no\.?)?[-_ .]*(\d+)[-_ .]+(?:of[-_ .]+)?(\d{4})(?!\d)", re.I)


def _number_from_filename(url: str) -> str | None:
    """'.../Notification-no-166-2026.pdf' -> 'Notification No. 166/2026' (the file name is unambiguous;
    listing text often mentions the earlier notification being amended first)."""
    from urllib.parse import unquote
    m = _FILE_NO_RE.search(unquote(urlparse(url).path.rsplit("/", 1)[-1]))
    return f"{m[1].title()} No. {int(m[2])}/{m[3]}" if m else None


def _first_pdf_link(html: str, base_url: str) -> str | None:
    soup = BeautifulSoup(html, "lxml")
    for a in soup.find_all("a", href=True):
        if re.search(r"\.pdf(\?|$)", a["href"], re.I):
            return urljoin(base_url, a["href"])
    return None


class ManualInboxSource(Source):
    """Fallback collection: PDFs/HTML files dropped into a folder by a person.

    Used when a site blocks automated access, or for documents obtained by other
    means (e-mail, physical copies scanned to PDF). An optional ``<file>.url``
    sidecar holds the original official URL for citation.
    """
    name = "manual_inbox"

    def __init__(self, folder: Path, doc_type: DocType | None = None):
        self.folder = Path(folder)
        self.doc_type = doc_type

    def discover(self) -> Iterable[DocumentRef]:
        if not self.folder.exists():
            return
        for p in sorted(self.folder.rglob("*")):
            if p.suffix.lower() not in {".pdf", ".html", ".htm"}:
                continue
            sidecar = p.with_suffix(p.suffix + ".url")
            url = sidecar.read_text().strip() if sidecar.exists() else p.resolve().as_uri()
            yield DocumentRef(source=self.name, url=url, title=p.stem.replace("_", " "),
                              external_id=find_document_number(p.stem.replace("_", " ")),
                              hint_doc_type=self.doc_type, extra={"path": str(p)})

    def download(self, ref: DocumentRef) -> RawDocument:
        p = Path(ref.extra["path"])
        mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if p.suffix.lower() in {".htm", ".html"}:
            mime = "text/html"
        return RawDocument(ref=ref, content=p.read_bytes(), mime_type=mime, local_path=str(p))


def host_of(url: str) -> str:
    return urlparse(url).netloc
