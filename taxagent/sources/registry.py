"""Configured official sources.

Listing URLs and link patterns are the only site-specific knowledge. Validate
them during the feasibility phase (``taxagent check-sources``) and adjust here.
"""
from __future__ import annotations

from ..config import Settings
from ..fetch import Fetcher
from ..models import DocType, LawDomain
from .base import ListingSource, ManualInboxSource, Source
from .cbic import CbicGstSource
from .egazette import EGazetteMinistrySource
from .gstportal import GstatSource, GstCouncilSource, GstnNewsSource
from .indiacode import IndiaCodeActsSource
from .itindia import IncomeTaxIndiaSource
from .itportal import IncomeTaxPortalSource

ITD = "https://incometaxindia.gov.in"

# Sources that are not "listing page -> links": built by their own adapter class.
SPECIAL_SOURCES: dict[str, dict] = {
    # GST: CBIC Tax Information Portal (official; Acts, Rules, notifications, circulars)
    "cbic_gst_laws": dict(cls=CbicGstSource, kind="laws"),
    "cbic_gst_notifications": dict(cls=CbicGstSource, kind="notifications"),
    "cbic_gst_circulars": dict(cls=CbicGstSource, kind="circulars"),
    # GST beyond CBIC: GSTN advisories (gst.gov.in), GST Council meetings and press releases, GSTAT
    "gstn_advisories": dict(cls=GstnNewsSource),
    "gst_council_meetings": dict(cls=GstCouncilSource, kind="meetings"),
    "gst_council_press": dict(cls=GstCouncilSource, kind="press"),
    "gstat": dict(cls=GstatSource),
    # Companies Act / LLP Act: Ministry of Corporate Affairs notifications from the Gazette of India (mca.gov.in
    # refuses automated access, HTTP 403)
    "egazette_mca": dict(cls=EGazetteMinistrySource, ministry="19", ministry_name="Ministry of Corporate Affairs"),
    # Income Tax e-filing portal: per taxpayer type, the returns / forms, slabs and deductions for the current
    # assessment year, and ITR-1..7 with their validation rules
    "incometax_portal_guides": dict(cls=IncomeTaxPortalSource, kind="guides"),
    "incometax_portal_itr": dict(cls=IncomeTaxPortalSource, kind="itr"),
    # CBDT (incometaxindia.gov.in): forms under the 2026 Rules with their FAQs and guidance notes (the FAQs give
    # the corresponding sections of the 1961 and 2025 Acts), and the FAQs on the Income-tax Act, 2025
    "incometaxindia_forms": dict(cls=IncomeTaxIndiaSource, kind="forms"),
    "incometaxindia_faqs": dict(cls=IncomeTaxIndiaSource, kind="faqs"),
    "incometaxindia_pages": dict(cls=IncomeTaxIndiaSource, kind="pages"),
    # Income Tax: Acts from India Code (picks up a newly added Act automatically)
    "indiacode_income_tax_acts": dict(
        cls=IndiaCodeActsSource, title_prefixes=["The Income-tax Act", "The Income-Tax Act", "The Income Tax Act, 2025"],
        title_must_match=r"^The Income[- ]tax Act,\s*(19[6-9]\d|20\d\d)\b", law_domain=LawDomain.INCOME_TAX),
}

SOURCE_REGISTRY: dict[str, dict] = {
    # Income Tax e-filing portal: latest CBDT notifications / circulars (only the most recent are listed,
    # so history builds up from the first sync onwards; older ones come in through the manual inbox).
    "incometax_portal_updates": dict(
        # the news list is paged as ?page=,N (about 8 pages, back to January 2026)
        listing_urls=["https://www.incometax.gov.in/iec/foportal/latest-news",
                      *[f"https://www.incometax.gov.in/iec/foportal/latest-news?page=%2C{n}" for n in range(1, 12)]],
        max_docs=400, row_class="views-row", date_pattern=r"\b\d{2}-[A-Z][a-z]{2}-\d{4}\b",
        link_patterns=[r"/sites/default/files/.*\.pdf"],
        title_must_match=r"notification|circular|CBDT|Income[- ]tax|order\s+u/s",
        law_domain=LawDomain.INCOME_TAX, url_rewrites=[("//wwwnew.incometax.gov.in", "//www.incometax.gov.in"),
                      ("http://www.incometax.gov.in", "https://www.incometax.gov.in")],
        follow_detail_pages=False),
    # NOTE: incometaxindia.gov.in currently refuses automated access (HTTP 403); its entries below stay
    # for when access is arranged with the site owner.
    # Income Tax Department / CBDT — circulars
    "incometax_circulars": dict(
        listing_urls=[f"{ITD}/Pages/communications/circulars.aspx"],
        link_patterns=[r"/communications/circular/", r"circular.*\.pdf", r"Circular\s+No"],
        doc_type=DocType.CIRCULAR, render_js=True),
    # Income Tax Department / CBDT — notifications
    "incometax_notifications": dict(
        listing_urls=[f"{ITD}/Pages/communications/notifications.aspx"],
        link_patterns=[r"/communications/notification/", r"notification.*\.pdf", r"Notification\s+No"],
        doc_type=DocType.NOTIFICATION, render_js=True),
    # Income Tax Department — press releases (optional)
    "incometax_press_releases": dict(
        listing_urls=[f"{ITD}/Pages/press-releases.aspx"],
        link_patterns=[r"press-release", r"\.pdf$"],
        doc_type=DocType.PRESS_RELEASE, render_js=True),
    # India Code — the Acts (Income-tax Act, 1961 and Income-tax Act, 2025)
    "indiacode_act": dict(
        listing_urls=["https://www.indiacode.nic.in/handle/123456789/1362/simple-search"
                      "?query=income-tax&searchradio=acts"],
        link_patterns=[r"/handle/123456789/\d+", r"bitstream/.*\.pdf"],
        title_must_match=r"income[- ]tax",
        doc_type=DocType.ACT),
    # e-Gazette — gazette notifications under the Income-tax Act (search page is JS-driven)
    "egazette": dict(
        listing_urls=["https://egazette.gov.in/(S(0))/RecentUploads.aspx"],
        link_patterns=[r"WriteReadData/.*\.pdf"],
        title_must_match=r"income[- ]tax|CBDT|Central Board of Direct Taxes",
        doc_type=DocType.NOTIFICATION, render_js=True),
}


def build_sources(settings: Settings, names: list[str] | None = None,
                  fetcher: Fetcher | None = None) -> list[Source]:
    fetcher = fetcher or Fetcher(settings)
    out: list[Source] = []
    for name in names or settings.sources:
        if name == "manual_inbox":
            out.append(ManualInboxSource(settings.manual_inbox_dir))
            continue
        if name in SPECIAL_SOURCES:
            cfg = dict(SPECIAL_SOURCES[name])
            cls = cfg.pop("cls")
            if cls is GstnNewsSource:
                cfg.setdefault("cache_dir", settings.download_dir)
            out.append(cls(name=name, fetcher=fetcher, **cfg))
            continue
        cfg = SOURCE_REGISTRY.get(name)
        if not cfg:
            raise ValueError(f"Unknown source '{name}'. Known: {', '.join([*SPECIAL_SOURCES, *SOURCE_REGISTRY])}"
                             ", manual_inbox")
        cfg = dict(cfg)
        out.append(ListingSource(name=name, fetcher=fetcher, max_docs=cfg.pop("max_docs", settings.max_docs_per_source),
                                 download_dir=settings.download_dir, **cfg))
    return out
