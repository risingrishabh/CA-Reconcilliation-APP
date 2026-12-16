"""Central Acts from India Code (https://indiacode.gov.in), the Government of India's official repository.

India Code runs DSpace 7, whose REST API is public. Acts are found by browsing titles (for example
everything starting "The Income-tax Act"), so an Act added later, such as a newly enacted one, is
picked up by the next sync without code changes.
"""
from __future__ import annotations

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

INDIA_CODE = "https://indiacode.gov.in"
API = f"{INDIA_CODE}/server/api"
# "The Income-tax Act, 1961, 43 of 1961 (Rep., Act 30 of 2025)"
ACT_TITLE_RE = re.compile(r"^(?P<name>.+?,\s*(?P<year>\d{4}))\s*(?:,\s*\d+\s+of\s+\d{4})?\s*(?P<rest>.*)$")


class IndiaCodeActsSource(Source):
    def __init__(self, name: str, fetcher: Fetcher, title_prefixes: list[str], title_must_match: str,
                 law_domain: LawDomain, max_docs: int | None = None):
        self.name, self.fetcher = name, fetcher
        self.prefixes = title_prefixes
        self.title_re = re.compile(title_must_match, re.I)
        self.law_domain = law_domain
        self.max_docs = max_docs

    def _get(self, url: str) -> dict:
        return json.loads(self.fetcher.get(url).content)

    def discover(self) -> Iterable[DocumentRef]:
        seen, refs = set(), []
        for prefix in self.prefixes:
            data = self._get(f"{API}/discover/browses/title/items?size=50&startsWith={quote(prefix)}")
            for it in data.get("_embedded", {}).get("items", []):
                title = (it.get("metadata", {}).get("dc.title") or [{}])[0].get("value", "")
                if it["uuid"] in seen or not self.title_re.search(title):
                    continue
                seen.add(it["uuid"])
                m = ACT_TITLE_RE.match(title)
                name = m["name"] if m else title
                repealed = bool(re.search(r"\(\s*Rep\.", title))
                issued = (it["metadata"].get("dc.date.issued") or [{}])[0].get("value", "")
                handle = (it["metadata"].get("dc.identifier.uri") or [{}])[0].get("value") \
                    or f"{INDIA_CODE}/handle/{it.get('handle')}"
                refs.append(DocumentRef(
                    source=self.name, url=handle, title=name, listed_date=_year_date(issued),
                    hint_doc_type=DocType.ACT, law_domain=self.law_domain, category="Acts", authoritative=True,
                    fingerprint=f"{it['uuid']}|{it.get('lastModified', '')}",
                    extra={"item": it["uuid"], "law_status": "repealed" if repealed else "in_force",
                           "india_code_title": title}))
        refs.sort(key=lambda r: r.listed_date or date.min, reverse=True)
        return refs[: self.max_docs] if self.max_docs else refs

    def download(self, ref: DocumentRef) -> RawDocument:
        bundles = self._get(f"{API}/core/items/{ref.extra['item']}/bundles?embed=bitstreams")
        for b in bundles.get("_embedded", {}).get("bundles", []):
            if b.get("name") != "ORIGINAL":
                continue
            for bs in b.get("_embedded", {}).get("bitstreams", {}).get("_embedded", {}).get("bitstreams", []):
                if bs.get("name", "").lower().endswith(".pdf"):
                    url = bs["_links"]["content"]["href"]
                    res = self.fetcher.get(url)
                    if not res.is_pdf:
                        raise FetchError(f"{url}: not a PDF")
                    ref.extra["detail_page"] = url
                    return RawDocument(ref=ref, content=res.content, mime_type="application/pdf")
        raise FetchError(f"{ref.url}: no PDF of the Act on India Code")


def _year_date(v: str) -> date | None:
    m = re.match(r"(\d{4})(?:-(\d{2})-(\d{2}))?", v or "")
    if not m:
        return None
    return date(int(m[1]), int(m[2] or 1), int(m[3] or 1))
