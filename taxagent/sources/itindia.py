"""CBDT documents from incometaxindia.gov.in that the site serves as plain pages.

The site's lists of notifications, circulars, press releases, the Act text and the tax calendar are built in the
browser from internal APIs; those APIs answer automated clients with HTTP 403 and the pages with "Access Denied",
so they are not collected (the refusal is respected). What is served as plain HTML is collected:

* ``forms``: the official table of forms under the Income-tax Rules, 2026 with the Income-tax Rules, 1962 form
  each replaces, and for every form its FAQ and its guidance note (PDFs). Each FAQ opens with the corresponding
  sections of the 1961 and 2025 Acts and the corresponding Rules of 1962 and 2026: the library's section map is
  read from there (see ``forms_map``).
* ``pages``: CBDT's pages for tax deductors and collectors (due dates, consequences of default, TCS rates under
  the Income-tax Act, 1961), kept whole; the TDS / TCS page shows their sections as written.
* ``faqs``: the FAQs and guidance notes linked from the Income-tax Act, 2025 page (transition provisions,
  interplay of the two Acts, and others).

File links on the site carry a ``?t=`` timestamp that robots.txt disallows; the same file without the query is
allowed, so links are stored without it.
"""
from __future__ import annotations

import hashlib
import logging
import re
from html import escape
from typing import Iterable
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from ..fetch import Fetcher, FetchError
from ..models import DocType, DocumentRef, LawDomain, RawDocument
from .base import Source

log = logging.getLogger(__name__)

SITE = "https://www.incometaxindia.gov.in"
FORMS_PAGE = f"{SITE}/faqs-and-guidance-notes-on-forms-as-per-income-tax-rules-2026"
ACT_2025_PAGE = f"{SITE}/income-tax-act-202511"
FORMS_TABLE_TITLE = "Forms under the Income-tax Rules, 2026 and the Income-tax Rules, 1962 forms they replace"


# CBDT's own pages for deductors and collectors (Income-tax Act, 1961): plain HTML, one section per heading
GUIDE_PAGES = {
    "tax-deductor": "Tax Deductor (TDS): CBDT page under the Income-tax Act, 1961",
    "tax-collector": "Tax Collector (TCS): CBDT page under the Income-tax Act, 1961",
}


def parse_panels(html: bytes | str) -> list[dict]:
    """The headed sections of an incometaxindia.gov.in page: [{title, html, text}] in page order.

    Each heading is an ``li.group-item`` followed by its ``div.main-content`` panel."""
    soup = BeautifulSoup(html, "lxml")
    out = []
    for li in soup.select("li.group-item"):
        panel = li.find_next_sibling()
        if panel is None or "main-content" not in (panel.get("class") or []):
            continue
        for a in panel.find_all("a", href=True):
            a["href"] = clean_link(a["href"]) if not a["href"].lower().startswith("javascript") else ""
        title = " ".join(li.get_text(" ", strip=True).split())
        out.append({"title": title, "html": panel.decode_contents(),
                    "text": " ".join(panel.get_text(" ", strip=True).split())})
    return out


def clean_link(href: str, base: str = SITE) -> str:
    """Absolute link without its query (the ?t= / ?download= parameters robots.txt disallows)."""
    p = urlsplit(urljoin(base, href))
    return urlunsplit((p.scheme, p.netloc, p.path, "", ""))


def _digest(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def parse_forms_table(html: bytes | str) -> list[dict]:
    """Rows of the official forms table: form_2026, form_1962, description, faq_url, note_url."""
    soup = BeautifulSoup(html, "lxml")
    out = []
    for table in soup.find_all("table"):
        heads = [c.get_text(" ", strip=True) for c in table.find("tr").find_all(["th", "td"])] if table.find("tr") else []
        if not any("2026" in h for h in heads) or not any("1962" in h for h in heads):
            continue
        for tr in table.find_all("tr")[1:]:
            cells = tr.find_all(["td", "th"])
            if len(cells) < 3:
                continue
            links = [clean_link(a["href"]) for a in tr.find_all("a", href=True)]
            faq = next((u for u in links if re.search(r"faq", u, re.I)), None)
            note = next((u for u in links if u != faq), None)
            new = cells[0].get_text(" ", strip=True)
            if not re.match(r"^\d+[A-Z]?$", new):
                continue
            out.append({"form_2026": new, "form_1962": cells[1].get_text(" ", strip=True),
                        "description": cells[2].get_text(" ", strip=True), "faq_url": faq, "note_url": note})
    return out


class IncomeTaxIndiaSource(Source):
    def __init__(self, name: str, fetcher: Fetcher, kind: str = "forms", max_docs: int | None = None):
        if kind not in {"forms", "faqs", "pages"}:
            raise ValueError(f"unknown incometaxindia kind {kind!r}")
        self.name, self.fetcher, self.kind, self.max_docs = name, fetcher, kind, max_docs

    def discover(self) -> Iterable[DocumentRef]:
        refs = list({"forms": self._forms, "faqs": self._faqs, "pages": self._pages}[self.kind]())
        return refs[: self.max_docs] if self.max_docs else refs

    def _common(self, **kw) -> dict:
        return dict(source=self.name, law_domain=LawDomain.INCOME_TAX, authoritative=True, **kw)

    def _forms(self) -> Iterable[DocumentRef]:
        page = self.fetcher.get(FORMS_PAGE).content
        rows = parse_forms_table(page)
        if not rows:
            raise FetchError(f"{FORMS_PAGE}: the forms table was not found")
        body = ("<table><thead><tr><th>Form No. (IT Rules 2026)</th><th>Form No. (IT Rules 1962)</th>"
                "<th>Description</th><th>FAQs</th><th>Guidance note</th></tr></thead><tbody>" + "".join(
                    f"<tr><td>{escape(r['form_2026'])}</td><td>{escape(r['form_1962'])}</td><td>{escape(r['description'])}</td>"
                    f"<td>{'<a href=%s>FAQs</a>' % escape(r['faq_url'], True) if r['faq_url'] else ''}</td>"
                    f"<td>{'<a href=%s>Guidance note</a>' % escape(r['note_url'], True) if r['note_url'] else ''}</td></tr>"
                    for r in rows) + "</tbody></table>")
        html = (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{escape(FORMS_TABLE_TITLE)}</title></head>"
                f"<body><h1>{escape(FORMS_TABLE_TITLE)}</h1><p>Source: <a href='{FORMS_PAGE}'>{FORMS_PAGE}</a></p>"
                f"{body}</body></html>")
        yield DocumentRef(**self._common(url=FORMS_PAGE, title=FORMS_TABLE_TITLE, hint_doc_type=DocType.FAQ,
                                         category="Forms (2026 Rules)", external_id="Forms table (Income-tax Rules, 2026)",
                                         fingerprint=_digest(body),
                                         extra={"content": html.encode("utf-8"), "detail_page": FORMS_PAGE}))
        for r in rows:
            old = (f" (was Form {r['form_1962']})" if r["form_1962"] and not re.search(r"^(-|–|new)", r["form_1962"], re.I)
                   else " (new form)")
            for kind, url, label in (("faq", r["faq_url"], "FAQs"), ("note", r["note_url"], "guidance note")):
                if not url:
                    continue
                yield DocumentRef(**self._common(
                    url=url, title=f"Form No. {r['form_2026']}{old}: {label}. {r['description']}"[:400],
                    external_id=f"Form No. {r['form_2026']} {label}", hint_doc_type=DocType.FAQ,
                    category="Form FAQs (2026 Rules)" if kind == "faq" else "Form guidance notes (2026 Rules)",
                    fingerprint=f"{url}|{_digest(str(r))}",
                    extra={"pdf_url": url, "detail_page": url, "form_2026": r["form_2026"], "form_1962": r["form_1962"]}))

    def _faqs(self) -> Iterable[DocumentRef]:
        soup = BeautifulSoup(self.fetcher.get(ACT_2025_PAGE).content, "lxml")
        seen = set()
        for a in soup.find_all("a", href=True):
            url = clean_link(a["href"])
            text = " ".join(a.get_text(" ", strip=True).split())
            name = url.rsplit("/", 2)[-2] if url.count("/") > 5 and "." in url.rsplit("/", 2)[-2] else url.rsplit("/", 1)[-1]
            hay = f"{text} {name}"
            if "/documents/" not in url or url in seen or not re.search(r"faq|guidance|transition|interplay", hay, re.I):
                continue
            seen.add(url)
            from_file = re.sub(r"[-_+]+", " ", re.sub(r"\.pdf$", "", name, flags=re.I)).strip()
            title = text if len(text) > 8 and not re.fullmatch(r"(click here|download|view)", text, re.I) else from_file
            words = [w for w in re.findall(r"[A-Za-z]{3,}", from_file) if w.lower() not in {"the", "and", "for", "book", "income", "tax", "document"}]
            if title != from_file and len(words) >= 2 and not all(w.lower() in title.lower() for w in words):
                # the link text names another document than the file it points to: trust the file
                dated = re.search(r"\((?:dated?)[^)]*\)", title, re.I)
                title = from_file + (f" {dated.group(0)}" if dated else "")
            yield DocumentRef(**self._common(url=url, title=title, hint_doc_type=DocType.FAQ,
                                             category="Income-tax Act, 2025: FAQs and guidance", fingerprint=url,
                                             extra={"pdf_url": url, "detail_page": url}))

    def _pages(self) -> Iterable[DocumentRef]:
        for path, title in GUIDE_PAGES.items():
            url = f"{SITE}/{path}"
            html = self.fetcher.get(url).content
            panels = parse_panels(html)
            if not panels:
                raise FetchError(f"{url}: no sections found on the page")
            yield DocumentRef(**self._common(
                url=url, title=title, hint_doc_type=DocType.FAQ, category="TDS / TCS (CBDT pages)",
                external_id=f"CBDT page: {title.split(' (')[0]}",
                fingerprint=_digest("".join(p["title"] + p["text"] for p in panels)),
                extra={"content": html, "detail_page": url}))

    def download(self, ref: DocumentRef) -> RawDocument:
        if ref.extra.get("content"):
            return RawDocument(ref=ref, content=ref.extra["content"], mime_type="text/html")
        url = ref.extra["pdf_url"]
        res = self.fetcher.get(url)
        if not res.content.startswith(b"%PDF"):
            raise FetchError(f"{url}: file is not a PDF")
        return RawDocument(ref=ref, content=res.content, mime_type="application/pdf")


# ---------------------------------------------------------------- section map
_ACT = r"(?:I\.?\s?T\.?|Income[- ]?tax)"
# (kind, label pattern, old year, new year): the header always gives the old item first, then the new one
_HEADS = [
    ("form", rf"Name of (?:the )?form as per {_ACT} Rules,?\s*(1962|2026)?", "1962", "2026"),
    ("section", rf"Corresponding sections? of {_ACT} Act,?\s*(1961|2025)?", "1961", "2025"),
    ("rule", rf"Corresponding Rules? of {_ACT} Rules,?\s*(1962|2026)?", "1962", "2026"),
]


def parse_faq_header(text: str) -> dict[str, str]:
    """The correspondence block at the top of a CBDT form FAQ, value by value, as written.

    Labels read "I.T. Act, 1961" or "Income Tax Act, 1961"; in some PDFs the year of the new Act or Rules is lost
    from the text layer ("Corresponding section of Income Tax Act, 393(1)"). A label without its year is the old
    one if it comes first and the new one if it follows the old one, as the header is always laid out.
    """
    t = " ".join((text or "")[:3000].split())
    hits = []
    for kind, rx, old, new in _HEADS:
        found = list(re.finditer(rx, t, re.I))[:2]
        for i, m in enumerate(found):
            year = m.group(1) or (old if i == 0 and len(found) == 2 else new if i == 1 else None)
            if year:
                hits.append((m.start(), m.end(), f"{kind}_{year}"))
    hits.sort()
    out = {}
    for i, (s, e, key) in enumerate(hits):
        if key in out:
            continue
        end = hits[i + 1][0] if i + 1 < len(hits) else len(t)
        val = t[e:end].strip(" :-–")
        # the last value runs into the first question ("1. What is Form 99?"); a blank field is followed by it
        val = re.split(r"(?:^|\s)(?:Q\.?\s?)?1\s?[.:)](?:\s|$)|(?:^|\s)What is\b", val, maxsplit=1)[0]
        out[key] = val[:160].strip(" :-–")
    return out


def split_sections(v: str) -> list[str]:
    """'43(5)' -> ['43(5)']; '139(1), 139(4)' -> two; 'Not applicable' -> []."""
    if not v or re.search(r"\bn\.?a\.?\b|not applicable|^-+$", v, re.I):
        return []
    return [x.strip() for x in re.split(r"\s*(?:,|;|&|\band\b|/)\s*", v) if re.match(r"^\d", x.strip())]
