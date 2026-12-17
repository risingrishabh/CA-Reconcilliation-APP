"""GST sources beyond CBIC (P3): GSTN advisories, GST Council meetings and press releases, and GSTAT.

* GSTN (www.gst.gov.in) "News and Updates": the portal's own data feed (``/fomessage/newsupdates`` lists the latest
  20; ``/fomessage/newsupdates/<id>`` returns one item). Items are numbered, so older ones are read back by number
  to ``since``. Items already read are kept in a small cache file so a sync reads only new numbers.
* GST Council (gstcouncil.gov.in): the meetings table (number, date, venue, agenda and minutes links; the large
  agenda / minutes PDFs are linked, not downloaded) and the press releases / FAQs on Council recommendations.
* GSTAT (gstat.gov.in): the procedure rules and the SOPs / announcements published by the Tribunal.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from html import escape
from pathlib import Path
from typing import Iterable
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..fetch import FetchError, Fetcher
from ..models import DocType, DocumentRef, LawDomain, RawDocument, sha256
from .base import Source

GSTN = "https://www.gst.gov.in"
COUNCIL = "https://gstcouncil.gov.in"
GSTAT = "https://gstat.gov.in"


def _html(title: str, body: str, source_url: str) -> bytes:
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{escape(title)}</title></head><body>"
            f"<h1>{escape(title)}</h1>{body}<p>Source: <a href='{escape(source_url, True)}'>{escape(source_url)}</a></p>"
            f"</body></html>").encode("utf-8")


def _dmy(s: str) -> date | None:
    for fmt in ("%d/%m/%Y", "%d-%b-%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _norm(s: str) -> str:
    return " ".join((s or "").split())


# ---------------------------------------------------------------- GSTN news and updates
class GstnNewsSource(Source):
    def __init__(self, name: str, fetcher: Fetcher, since: str = "2025-04-01", cache_dir: str | Path | None = None,
                 max_back: int = 400):
        self.name, self.fetcher, self.since, self.max_back = name, fetcher, date.fromisoformat(since), max_back
        self.cache = Path(cache_dir) / "gstn_news.json" if cache_dir else None

    def _get(self, path: str) -> list[dict]:
        data = json.loads(self.fetcher.get(f"{GSTN}{path}").content)
        return [x for x in (data.get("data") or []) if isinstance(x, dict)]

    def _load_cache(self) -> dict[str, dict]:
        try:
            return json.loads(self.cache.read_text(encoding="utf-8")) if self.cache and self.cache.exists() else {}
        except (OSError, ValueError):
            return {}

    def discover(self) -> Iterable[DocumentRef]:
        latest = self._get("/fomessage/newsupdates")
        if not latest:
            raise FetchError(f"{GSTN}/fomessage/newsupdates: no items")
        items = {int(x["id"]): x for x in latest if x.get("id")}
        cache = self._load_cache()
        top, misses = max(items), 0
        for i in range(min(items) - 1, max(top - self.max_back, 0), -1):
            x = cache.get(str(i))
            if x is None:
                got = self._get(f"/fomessage/newsupdates/{i}")
                x = dict(got[0], id=i) if got else {"id": i, "missing": True}
                cache[str(i)] = x
            if x.get("missing"):
                misses += 1
                if misses > 25:
                    break
                continue
            misses = 0
            items[i] = x
            d = _dmy(x.get("date") or "")
            if d and d < self.since:
                break
        if self.cache:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            self.cache.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        for i, x in sorted(items.items(), reverse=True):
            d = _dmy(x.get("date") or "")
            if not d or d < self.since:
                continue
            yield self._ref(i, x, d)

    def _ref(self, i: int, x: dict, d: date) -> DocumentRef:
        title = _norm(x.get("title"))
        module = _norm(x.get("module")).title() or None
        url = f"{GSTN}/newsandupdates/read/{i}"
        content = x.get("content") or ""
        link = x.get("linkURl") if str(x.get("IsExternal")).lower() in ("true", "1", "y") else ""
        body = (f"<p><b>GSTN News and Updates</b> &middot; {d.strftime('%d %b %Y')}"
                f"{' &middot; ' + escape(module) if module else ''}</p>{content}"
                f"{'<p><a href=%s>Linked document</a></p>' % escape(link, True) if link else ''}")
        return DocumentRef(source=self.name, url=url, title=title, external_id=f"GSTN advisory {i}", listed_date=d,
                           hint_doc_type=DocType.ADVISORY, law_domain=LawDomain.GST, authoritative=True,
                           category=f"GSTN advisory{': ' + module if module else ''}",
                           fingerprint=sha256(f"{title}|{x.get('date')}|{content}"),
                           extra={"content": _html(title, body, url), "detail_page": url})

    def download(self, ref: DocumentRef) -> RawDocument:
        return RawDocument(ref=ref, content=ref.extra["content"], mime_type="text/html")


# ---------------------------------------------------------------- GST Council
_ORD = re.compile(r"\b(\d{1,3})(?:st|nd|rd|th)\b", re.I)


def parse_meetings(html: bytes | str, base: str = COUNCIL) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    out = []
    for tr in soup.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) < 3:
            continue
        name = _norm(tds[0].get_text(" "))
        m = _ORD.search(name)
        d = _dmy(_norm(tds[1].get_text()))
        if not m or not d or "meeting" not in name.lower():
            continue
        links = {}
        for td, key in zip(tds[3:5], ("agenda", "minutes")):
            a = td.find("a", href=True)
            if a:
                links[key] = urljoin(base, a["href"].strip())
        out.append({"number": int(m.group(1)), "name": name, "date": d, "venue": _norm(tds[2].get_text(" ")), **links})
    return out


class GstCouncilSource(Source):
    def __init__(self, name: str, fetcher: Fetcher, kind: str = "meetings", since: str = "2025-04-01", max_pages: int = 8):
        if kind not in {"meetings", "press"}:
            raise ValueError(f"unknown GST Council kind {kind!r}")
        self.name, self.fetcher, self.kind, self.max_pages = name, fetcher, kind, max_pages
        self.since = date.fromisoformat(since)

    def discover(self) -> Iterable[DocumentRef]:
        return list(self._meetings() if self.kind == "meetings" else self._press())

    def _meetings(self) -> Iterable[DocumentRef]:
        seen: set[int] = set()
        for p in range(self.max_pages):
            url = f"{COUNCIL}/en/gst-council-meeting" + (f"?page={p}" if p else "")
            rows = [r for r in parse_meetings(self.fetcher.get(url).content) if r["number"] not in seen]
            if not rows:
                break
            for r in rows:
                seen.add(r["number"])
                title = f"{r['number']}{_suffix(r['number'])} GST Council Meeting"
                links = "".join(f"<li>{k.capitalize()}: <a href='{escape(v, True)}'>{escape(v)}</a></li>"
                                for k, v in r.items() if k in ("agenda", "minutes"))
                body = (f"<p>Meeting number {r['number']}, held on {r['date'].strftime('%d %B %Y')} at {escape(r['venue'])}."
                        f"</p><ul>{links or '<li>Agenda and minutes not published yet.</li>'}</ul>")
                murl = f"{COUNCIL}/en/gst-council-meeting#meeting-{r['number']}"
                yield DocumentRef(source=self.name, url=murl, title=title, external_id=title, listed_date=r["date"],
                                  hint_doc_type=DocType.MEETING, law_domain=LawDomain.GST, authoritative=True,
                                  category="GST Council meetings", fingerprint=sha256(json.dumps(r, default=str)),
                                  extra={"content": _html(title, body, f"{COUNCIL}/en/gst-council-meeting"),
                                         "detail_page": f"{COUNCIL}/en/gst-council-meeting", "meeting": r["number"],
                                         "venue": r["venue"], "agenda": r.get("agenda"), "minutes": r.get("minutes")})

    def _press(self) -> Iterable[DocumentRef]:
        """Press releases and FAQs on Council recommendations, linked from the Council's home page (gstcouncil.gov.in
        files only: links that point to other sites are left out)."""
        soup = BeautifulSoup(self.fetcher.get(f"{COUNCIL}/").content, "lxml")
        seen = set()
        for a in soup.find_all("a", href=True):
            text, url = _norm(a.get_text(" ")), urljoin(COUNCIL + "/", a["href"].strip())
            if (not url.startswith(COUNCIL) or not url.lower().endswith(".pdf") or url in seen
                    or not re.search(r"recommendation|decision|press release", text, re.I)):
                continue
            seen.add(url)
            m = _ORD.search(text)
            ym = re.search(r"/files/(\d{4})-(\d{2})/", url)
            listed = date(int(ym.group(1)), int(ym.group(2)), 1) if ym else None
            if listed and listed < self.since.replace(day=1):
                continue
            kind = "FAQs" if re.search(r"\bFAQ|frequently asked", text, re.I) else "Press release"
            yield DocumentRef(source=self.name, url=url, title=text[:300],
                              external_id=f"{kind}: {m.group(0)} GST Council meeting" if m else None,
                              listed_date=listed, hint_doc_type=DocType.PRESS_RELEASE, law_domain=LawDomain.GST,
                              authoritative=bool(m), category="GST Council", fingerprint=f"{url}|press",
                              extra={"pdf_url": url, "detail_page": f"{COUNCIL}/", "meeting": int(m.group(1)) if m else None})

    def download(self, ref: DocumentRef) -> RawDocument:
        if ref.extra.get("content"):
            return RawDocument(ref=ref, content=ref.extra["content"], mime_type="text/html")
        res = self.fetcher.get(ref.extra["pdf_url"])
        if not res.content.startswith(b"%PDF"):
            raise FetchError(f"{ref.url}: file is not a PDF")
        return RawDocument(ref=ref, content=res.content, mime_type="application/pdf")


def _suffix(n: int) -> str:
    return "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


# ---------------------------------------------------------------- GSTAT
class GstatSource(Source):
    """GSTAT procedure rules (Laws) and the Tribunal's SOPs, orders and announcements (feed, type "notice")."""

    def __init__(self, name: str, fetcher: Fetcher, since: str = "2025-04-01"):
        self.name, self.fetcher, self.since = name, fetcher, date.fromisoformat(since)

    def discover(self) -> Iterable[DocumentRef]:
        seen = set()
        home = BeautifulSoup(self.fetcher.get(f"{GSTAT}/").content, "lxml")
        for a in home.find_all("a", href=True):
            text, url = _norm(a.get_text(" ")), urljoin(GSTAT + "/", a["href"].strip())
            if not url.lower().endswith(".pdf") or not url.startswith(GSTAT) or url in seen or len(text) < 6:
                continue
            if "/uploads/navigations/" in url and re.search(r"rules", text, re.I) and "recruit" not in text.lower():
                seen.add(url)
                yield self._ref(url, text, DocType.RULE, "GSTAT rules", None)
            elif "/uploads/announcements/" in url:
                seen.add(url)
                yield self._ref(url, text, DocType.NOTICE, "GSTAT notices", None)
        sop = BeautifulSoup(self.fetcher.get(f"{GSTAT}/sop").content, "lxml")
        for tr in sop.find_all("tr"):
            tds, a = tr.find_all("td"), tr.find("a", href=True)
            if len(tds) < 3 or not a:
                continue
            url, d = urljoin(GSTAT + "/", a["href"].strip()), _dmy(_norm(tds[2].get_text()))
            if url in seen or (d and d < self.since):
                continue
            seen.add(url)
            yield self._ref(url, _norm(tds[1].get_text(" ")), DocType.NOTICE, "GSTAT SOPs", d)

    def _ref(self, url: str, title: str, typ: DocType, cat: str, d: date | None) -> DocumentRef:
        name = re.sub(r"^\d{8,}", "", url.rsplit("/", 1)[-1]).rsplit(".", 1)[0]
        return DocumentRef(source=self.name, url=url, title=title[:300], external_id=f"GSTAT: {title[:80]}",
                           listed_date=d, hint_doc_type=typ, law_domain=LawDomain.GST, authoritative=True,
                           category=cat, fingerprint=url,
                           extra={"pdf_url": url, "detail_page": f"{GSTAT}/", "file": name,
                                  "law_status": "in_force" if typ == DocType.RULE else None})

    def download(self, ref: DocumentRef) -> RawDocument:
        res = self.fetcher.get(ref.extra["pdf_url"])
        if not res.content.startswith(b"%PDF"):
            raise FetchError(f"{ref.url}: file is not a PDF")
        return RawDocument(ref=ref, content=res.content, mime_type="application/pdf")
