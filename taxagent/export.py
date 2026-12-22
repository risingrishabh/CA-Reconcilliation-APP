"""Static copy of the Tax Law Library for GitHub Pages (or any static host):

    python -m taxagent export-site --out site

Every page the viewer serves is rendered once and saved as a flat HTML file with relative links, so the site
works under any sub-path (e.g. https://<user>.github.io/<repo>/). A static host runs no server, so there is no
Sync button, semantic search or review queue. The Notifications & Circulars filters run in the browser, and
links to stored originals point to the official source instead. To refresh the site, sync and export again.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
from collections import deque
from datetime import datetime, timedelta, timezone
from html import escape, unescape
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from . import web

log = logging.getLogger(__name__)

KEEP_PARAMS = {"domain", "taxpayer"}               # the only query parameters that select a different static page
_HREF = re.compile(r'(href|action)="([^"]*)"')


def _name(path: str, params: dict) -> str:
    keep = {k: v for k, v in sorted(params.items()) if k in KEEP_PARAMS and v}
    base = {"/": "index", "/laws": "laws", "/guide": "guide", "/updates": "updates", "/health": "health", "/forms": "forms", "/tds": "tds", "/gst": "gst", "/company": "company", "/changes": "changes", "/amendments": "amendments"}[path]
    return base + "".join(f"-{k}-{v}" for k, v in keep.items()) + ".html"


class Exporter:
    def __init__(self, repo, out: Path):
        self.repo, self.out = repo, out
        self.queue: deque[tuple[str, dict]] = deque()
        self.seen: set[str] = set()
        self.official = {r["document_id"]: r["detail_page_url"] or r["url"] for r in repo.query(
            "SELECT d.id AS document_id, d.url, d.detail_page_url FROM documents d")}
        self.published = {r["document_id"] for r in repo.query(
            "SELECT document_id FROM v_current_documents WHERE law_domain = ANY(%s)", (list(web.DOMAINS),))}

    def target(self, href: str) -> str:
        """Where a link of the live viewer points in the static site ('' = no such page there)."""
        raw = unescape(href)
        if not raw.startswith("/") or raw.startswith("//"):
            return raw                                     # external, anchor or already relative
        parts = urlsplit(raw)
        path = parts.path.rstrip("/") or "/"
        params = {k: v[0] for k, v in parse_qs(parts.query).items()}
        if m := re.fullmatch(r"/doc/(\d+)/original", path):
            return self.official.get(int(m[1]), "")
        if m := re.fullmatch(r"/doc/(\d+)", path):
            if int(m[1]) not in self.published:
                return ""
            self.enqueue(path, {})
            return f"doc-{m[1]}.html"
        if path == "/updates":
            self.enqueue(path, params)
            rest = {k: v for k, v in params.items() if k not in KEEP_PARAMS and k != "page"}
            return _name(path, params) + (("#" + urlencode(rest)) if rest else "")
        if path in ("/health", "/forms", "/tds", "/gst", "/company", "/changes", "/amendments"):
            self.enqueue(path, {})
            return _name(path, {}) + (("#" + parts.fragment) if parts.fragment else "")
        if path in ("/", "/laws", "/guide"):
            self.enqueue(path, params)
            return _name(path, params)
        if path in ("/changes.xml", "/digest.md"):
            return path.lstrip("/")
        return ""                                          # search, review, runs: not in the static site

    def enqueue(self, path: str, params: dict) -> None:
        keep = {k: v for k, v in params.items() if k in KEEP_PARAMS}
        key = f"doc-{path.rsplit('/', 1)[1]}.html" if path.startswith("/doc/") else _name(path, keep)
        if key not in self.seen:
            self.seen.add(key)
            self.queue.append((path, keep))

    @staticmethod
    def static_wording(html: str) -> str:
        """The live viewer's hints to press Sync now mean nothing on a static copy."""
        html = re.sub(r"[:,]? put (their|its|the) PDFs? in <code>data/inbox</code> and press Sync now\.?",
                      ", so they are not in this snapshot.", html)
        html = re.sub(r"\s*Press Sync now\.", "", html)
        html = re.sub(r"(?:,\s*)?and press Sync now", "", html)
        return html

    def rewrite(self, html: str) -> str:
        def repl(m: re.Match) -> str:
            t = self.target(m[2])
            return f'{m[1]}="{escape(t)}"' if t else f'{m[1]}="#" aria-disabled="true"'
        return _HREF.sub(repl, html)

    def render(self, path: str, params: dict) -> tuple[str, bytes]:
        if path == "/updates":
            return _name(path, params), web.page_updates_static(self.repo, params)
        q = ("?" + urlencode(params)) if params else ""
        status, _, body, _ = web.handle(path + q, self.repo, embed=lambda _q: [])
        if status != 200:
            raise RuntimeError(f"{path}{q}: HTTP {status}")
        name = f"doc-{path.rsplit('/', 1)[1]}.html" if path.startswith("/doc/") else _name(path, params)
        return name, body

    def run(self) -> int:
        if self.out.exists():
            shutil.rmtree(self.out)
        self.out.mkdir(parents=True)
        for path, params in [("/", {}), ("/guide", {}), ("/laws", {}), ("/updates", {}), ("/health", {}), ("/forms", {}),
                             ("/tds", {}), ("/gst", {}), ("/company", {}), ("/changes", {}), ("/amendments", {}), *[("/", {"domain": d}) for d in web.FILTERS]]:
            self.enqueue(path, params)
        # GST and Income Tax only: documents of neither (e.g. the synthetic samples from setup) are not published
        for r in self.repo.query("SELECT document_id FROM v_current_documents WHERE law_domain = ANY(%s) "
                                 "ORDER BY document_id", (list(web.DOMAINS),)):
            self.enqueue(f"/doc/{r['document_id']}", {})    # update rows are linked from script, not crawlable
        n = 0
        while self.queue:
            path, params = self.queue.popleft()
            name, body = self.render(path, params)
            (self.out / name).write_text(self.rewrite(self.static_wording(body.decode("utf-8"))), encoding="utf-8")
            n += 1
            if n % 250 == 0:
                log.info("exported %d pages", n)
        from .verify import records
        import json
        (self.out / "records.json").write_text(json.dumps(records(self.repo), ensure_ascii=False, indent=1, default=str),
                                               encoding="utf-8")
        from .formsmap import load
        (self.out / "section_map.json").write_text(json.dumps(load(self.repo)["section_map"], ensure_ascii=False, indent=1,
                                                              default=str), encoding="utf-8")
        (self.out / "changes.xml").write_text(web.changes_rss(self.repo), encoding="utf-8")
        (self.out / "digest.md").write_text(web.changes_digest(self.repo), encoding="utf-8")
        (self.out / ".nojekyll").write_text("")         # serve files as they are (no Jekyll processing)
        return n


def export_site(repo, out: Path) -> int:
    ist = timezone(timedelta(hours=5, minutes=30))
    web.STATIC.update(on=True, generated=datetime.now(ist).strftime("%d %b %Y %H:%M IST"),
                      site_url=os.environ.get("SITE_URL", "https://risingrishabh.github.io/CA-Reconcilliation-APP/"))
    try:
        return Exporter(repo, out).run()
    finally:
        web.STATIC.update(on=False)
