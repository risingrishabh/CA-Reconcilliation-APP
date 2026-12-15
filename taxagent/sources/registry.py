"""Configured official sources.

Listing URLs and link patterns are the only site-specific knowledge. Validate
them during the feasibility phase (``taxagent check-sources``) and adjust here.
"""
from __future__ import annotations

from ..config import Settings
from ..fetch import Fetcher
from ..models import DocType
from .base import ListingSource, ManualInboxSource, Source

ITD = "https://incometaxindia.gov.in"

SOURCE_REGISTRY: dict[str, dict] = {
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
        cfg = SOURCE_REGISTRY.get(name)
        if not cfg:
            raise ValueError(f"Unknown source '{name}'. Known: {', '.join(SOURCE_REGISTRY)} , manual_inbox")
        out.append(ListingSource(name=name, fetcher=fetcher, max_docs=settings.max_docs_per_source,
                                 download_dir=settings.download_dir, **cfg))
    return out
