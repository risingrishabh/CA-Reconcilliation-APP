"""Gazette of India (egazette.gov.in): notifications of one Ministry, month by month (P4: Ministry of Corporate Affairs).

mca.gov.in refuses automated access (HTTP 403), so the Companies Act / LLP Act notifications are read from the Gazette,
where every statutory notification of the Ministry is published. The Gazette's public "Search by Ministry" form is an
ASP.NET page: it is opened from the search menu, the Ministry is chosen, then month and year are submitted. Each result
row gives the subject, the Gazette's own metadata (rule or section affected, date of applicability), Part and Section,
issue and publish dates and the Gazette ID; the PDF is at /WriteReadData/<year>/<number>.pdf.

The Gazette does not carry MCA *circulars* (general circulars such as filing-date extensions): those are on mca.gov.in
only and come in through the manual inbox.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Iterable
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..fetch import FetchError, Fetcher
from ..models import DocType, DocumentRef, LawDomain, RawDocument
from .base import Source

SITE = "https://egazette.gov.in/"


def _form(res) -> tuple[str, dict, BeautifulSoup]:
    soup = BeautifulSoup(res.content, "lxml")
    fm = soup.find("form")
    if fm is None:
        raise FetchError(f"{res.url}: no form on the page")
    data = {i["name"]: i.get("value", "") for i in fm.find_all("input")
            if i.get("name") and i.get("type", "text") in ("hidden", "text")}
    for sel in fm.find_all("select"):
        opt = sel.find("option", selected=True) or sel.find("option")
        data[sel["name"]] = (opt.get("value") or opt.get_text()) if opt else ""
    for rb in fm.find_all("input", type="radio"):
        if rb.has_attr("checked"):
            data[rb["name"]] = rb.get("value")
    return urljoin(res.url, fm.get("action") or ""), data, soup


def _dmy(s: str) -> date | None:
    try:
        return datetime.strptime(s.strip(), "%d-%b-%Y").date()
    except ValueError:
        return None


def parse_results(html: bytes | str) -> list[dict]:
    """Rows of the Gazette's result grid."""
    soup = BeautifulSoup(html, "lxml")
    out = []
    for tr in soup.select("#gvGazetteList tr"):
        tds = tr.find_all("td")
        if len(tds) < 10:
            continue
        txt = [" ".join(td.get_text(" ").split()) for td in tds]
        subj = tr.find(id=re.compile(r"lbl_Subject"))
        meta = tr.find(id=re.compile(r"lbl_metadata"))
        gid = txt[9]
        num = re.search(r"-(\d+)$", gid)
        pub = _dmy(txt[8])
        if not num or not pub:
            continue
        m = {}
        for k, v in re.findall(r"(Impacted Rule|Applicable Section/Rule|Date of Applicability|Impact)\s*:\s*([^,]+?)\s*(?=,|$)",
                                meta.get_text(" ") if meta else ""):
            m.setdefault(k, " ".join(v.split()))
        out.append({"ministry": txt[1], "subject": " ".join((subj.get_text(" ") if subj else txt[4]).split()),
                    "meta": m, "category": txt[5], "part": txt[6], "issued": _dmy(txt[7]), "published": pub,
                    "gazette_id": gid, "pdf": f"{SITE}WriteReadData/{pub.year}/{num.group(1)}.pdf"})
    return out


def _months(since: date, until: date) -> list[tuple[int, int]]:
    out, y, m = [], since.year, since.month
    while (y, m) <= (until.year, until.month):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


class EGazetteMinistrySource(Source):
    def __init__(self, name: str, fetcher: Fetcher, ministry: str = "19", ministry_name: str = "Ministry of Corporate Affairs",
                 since: str = "2025-04-01", law_domain: LawDomain = LawDomain.COMPANY, today: date | None = None):
        self.name, self.fetcher, self.ministry, self.ministry_name = name, fetcher, ministry, ministry_name
        self.since, self.law_domain, self.today = date.fromisoformat(since), law_domain, today

    def _search_page(self):
        f = self.fetcher
        f.get(SITE)                                              # session cookie
        f.session.headers["Referer"] = SITE
        menu = f.get(SITE + "SearchMenu.aspx")
        action, data, _ = _form(menu)
        data["btnMinistry"] = "Search by Ministry"
        f.session.headers["Referer"] = menu.url
        page = f.post(action, data)
        if "SearchMinistry" not in page.url:
            raise FetchError(f"{page.url}: the Gazette's search by Ministry did not open")
        action, data, _ = _form(page)
        data.update(ddlMinistry=self.ministry, __EVENTTARGET="ddlMinistry")
        f.session.headers["Referer"] = page.url
        return f.post(action, data)

    def discover(self) -> Iterable[DocumentRef]:
        page = self._search_page()
        seen = set()
        for y, m in _months(self.since, self.today or date.today()):
            action, data, _ = _form(page)
            data.update(ddlMinistry=self.ministry, ddlmonth=str(m), ddlyear=str(y), __EVENTTARGET="",
                        **{"ImgSubmitDetails.x": "10", "ImgSubmitDetails.y": "10"})
            page = self.fetcher.post(action, data)
            for r in parse_results(page.content):
                if r["gazette_id"] in seen or r["ministry"] != self.ministry_name:
                    continue
                seen.add(r["gazette_id"])
                yield self._ref(r)

    def _ref(self, r: dict) -> DocumentRef:
        part = r["part"]
        kind = ("Rules / G.S.R." if "Sub-Section (i)" in part and "(ii)" not in part else
                "Orders / S.O." if "Sub-Section (ii)" in part else part)
        meta = r["meta"]
        return DocumentRef(
            source=self.name, url=r["pdf"], title=r["subject"][:400], listed_date=r["issued"] or r["published"],
            hint_doc_type=DocType.NOTIFICATION, law_domain=self.law_domain, authoritative=True,
            category=f"MCA notifications ({kind})", external_id=r["gazette_id"], fingerprint=r["gazette_id"] + "|v2",
            extra={"pdf_url": r["pdf"], "detail_page": SITE, "gazette_id": r["gazette_id"], "part": part,
                   "gazette_category": r["category"], "published": str(r["published"]),
                   "impacted": meta.get("Impacted Rule"), "applicable": meta.get("Applicable Section/Rule"),
                   "applicability_date": meta.get("Date of Applicability")})

    def download(self, ref: DocumentRef) -> RawDocument:
        res = self.fetcher.get(ref.extra["pdf_url"])
        if not res.content.startswith(b"%PDF"):
            raise FetchError(f"{ref.url}: file is not a PDF")
        return RawDocument(ref=ref, content=res.content, mime_type="application/pdf")
