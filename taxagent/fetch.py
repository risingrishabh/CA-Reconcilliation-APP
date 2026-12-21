"""Polite HTTP fetching: throttling, retries, robots.txt, and a Playwright fallback.

Government sites frequently (a) render listings with JavaScript, (b) sit behind a
web-application firewall that rejects automated clients, or (c) change their
markup. The fetcher tries plain HTTP first and uses a headless browser only to
*render* JavaScript-built pages. When a site refuses automated access (HTTP
401/403 or robots.txt) the refusal is respected: a ``BlockedError`` is raised,
logged, and the document must come in through the manual inbox (or an
officially sanctioned feed / allow-listing agreed with the site owner).
"""
from __future__ import annotations

import logging
import threading
import time
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import requests
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from .config import Settings

log = logging.getLogger(__name__)

try:
    # Use the operating system's certificate store for TLS verification. Some government servers send an
    # incomplete certificate chain: browsers and the OS complete it, Python's bundled store cannot.
    # Verification stays on; only the trust store changes.
    import truststore
    truststore.inject_into_ssl()
except ImportError:  # pragma: no cover
    pass


class FetchError(Exception):
    pass


class BlockedError(FetchError):
    """Server refused automated access (HTTP 401/403/429 or a WAF page)."""


class TransientError(FetchError):
    pass


@dataclass
class FetchResult:
    url: str
    status: int
    content: bytes
    content_type: str
    via: str = "http"          # http | playwright

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    @property
    def is_pdf(self) -> bool:
        return "pdf" in self.content_type or self.content[:5] == b"%PDF-"


class Fetcher:
    def __init__(self, settings: Settings, session: requests.Session | None = None):
        self.s = settings
        self.session = session or requests.Session()
        self.session.headers.update({
            "User-Agent": settings.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-IN,en;q=0.9",
        })
        self._last_request: dict[str, float] = {}
        self._lock = threading.Lock()
        self._robots: dict[str, Robots | None] = {}

    # ---------------------------------------------------------------- helpers
    def _throttle(self, url: str) -> None:
        host = urlparse(url).netloc
        with self._lock:
            wait = self._last_request.get(host, 0) + self.s.http_delay - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last_request[host] = time.monotonic()

    def allowed_by_robots(self, url: str) -> bool:
        parts = urlparse(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in self._robots:
            try:
                r = self.session.get(urljoin(base, "/robots.txt"), timeout=15)
                if r.status_code == 200:
                    self._robots[base] = Robots(r.text)
                else:
                    self._robots[base] = None      # no robots.txt -> allowed
            except requests.RequestException:
                self._robots[base] = None
        rp = self._robots[base]
        return True if rp is None else rp.allowed(self.s.user_agent, url)

    # ------------------------------------------------------------------ fetch
    @retry(reraise=True, stop=stop_after_attempt(4),
           wait=wait_exponential(multiplier=2, min=2, max=30),
           retry=retry_if_exception_type(TransientError))
    def _http_get(self, url: str) -> FetchResult:
        self._throttle(url)
        try:
            r = self.session.get(url, timeout=self.s.http_timeout, allow_redirects=True)
        except (requests.ConnectionError, requests.Timeout) as e:
            raise TransientError(f"{url}: {e}") from e
        if r.status_code in (401, 403):
            raise BlockedError(f"{url}: HTTP {r.status_code}")
        if r.status_code == 429 or r.status_code >= 500:
            raise TransientError(f"{url}: HTTP {r.status_code}")
        if r.status_code >= 400:
            raise FetchError(f"{url}: HTTP {r.status_code}")
        if _is_waf_rejection(r.content):
            raise BlockedError(f"{url}: rejected by the site's web application firewall")
        return FetchResult(r.url, r.status_code, r.content, r.headers.get("Content-Type", ""))

    @retry(reraise=True, stop=stop_after_attempt(3),
           wait=wait_exponential(multiplier=2, min=2, max=30),
           retry=retry_if_exception_type(TransientError))
    def post(self, url: str, data: dict) -> FetchResult:
        """Submit a site's own public search form (e.g. an ASP.NET page that answers only to a form post), with the
        same throttling, robots.txt and refusal rules as ``get``."""
        if not self.allowed_by_robots(url):
            raise BlockedError(f"{url}: disallowed by robots.txt")
        self._throttle(url)
        try:
            r = self.session.post(url, data=data, timeout=self.s.http_timeout, allow_redirects=True)
        except (requests.ConnectionError, requests.Timeout) as e:
            raise TransientError(f"{url}: {e}") from e
        if r.status_code in (401, 403):
            raise BlockedError(f"{url}: HTTP {r.status_code}")
        if r.status_code == 429 or r.status_code >= 500:
            raise TransientError(f"{url}: HTTP {r.status_code}")
        if r.status_code >= 400:
            raise FetchError(f"{url}: HTTP {r.status_code}")
        if _is_waf_rejection(r.content):
            raise BlockedError(f"{url}: rejected by the site's web application firewall")
        return FetchResult(r.url, r.status_code, r.content, r.headers.get("Content-Type", ""))

    def _playwright_get(self, url: str) -> FetchResult:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:  # pragma: no cover
            raise FetchError("playwright not installed") from e
        self._throttle(url)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                ctx = browser.new_context(user_agent=self.s.user_agent)
                if url.lower().split("?")[0].endswith(".pdf"):
                    # Binary download through the browser context (keeps cookies set by any WAF challenge)
                    resp = ctx.request.get(url, timeout=int(self.s.http_timeout * 1000))
                    if resp.status in (401, 403):
                        raise BlockedError(f"{url}: HTTP {resp.status} (browser)")
                    return FetchResult(resp.url, resp.status, resp.body(),
                                       resp.headers.get("content-type", "application/pdf"), via="playwright")
                page = ctx.new_page()
                resp = page.goto(url, timeout=int(self.s.http_timeout * 1000), wait_until="networkidle")
                status = resp.status if resp else 0
                if status in (401, 403):
                    raise BlockedError(f"{url}: HTTP {status} (browser)")
                return FetchResult(page.url, status, page.content().encode("utf-8"), "text/html", via="playwright")
            finally:
                browser.close()

    def get(self, url: str, *, render_js: bool = False) -> FetchResult:
        if not self.allowed_by_robots(url):
            raise BlockedError(f"{url}: disallowed by robots.txt")
        if render_js and self.s.use_playwright:
            return self._playwright_get(url)
        res = self._http_get(url)      # BlockedError propagates: we do not work around refusals
        if self.s.use_playwright and _looks_js_only(res):
            log.info("Page %s looks JS-rendered, retrying with headless browser", url)
            try:
                return self._playwright_get(url)
            except FetchError as e:
                log.warning("Playwright fallback failed for %s: %s", url, e)
        return res


class Robots:
    """robots.txt with the wildcard rules most sites use (``*`` and a trailing ``$``), which the standard
    library's parser does not understand. The group for our user agent applies, else the ``*`` group; the
    longest matching rule wins, and Allow wins a tie."""

    def __init__(self, text: str):
        self.groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] | None = None
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            k, v = (x.strip() for x in line.split(":", 1))
            k = k.lower()
            if k == "user-agent":
                if rules is not None:                     # a new group starts
                    agents, rules = [], None
                agents.append(v.lower())
            elif k in ("allow", "disallow"):
                if rules is None:
                    rules = []
                    self.groups.append((agents, rules))
                if v:
                    rules.append((k == "allow", v))

    def _rules(self, agent: str) -> list[tuple[bool, str]]:
        token = agent.lower().split("/")[0]
        named = [r for a, r in self.groups if any(x != "*" and x in token for x in a)]
        if named:
            return [x for r in named for x in r]
        return [x for a, r in self.groups if "*" in a for x in r]

    @staticmethod
    def _match(pattern: str, path: str) -> bool:
        rx = re.escape(pattern).replace(r"\*", ".*")
        if rx.endswith(r"\$"):
            rx = rx[:-2] + "$"
        return re.match(rx, path) is not None

    def allowed(self, agent: str, url: str) -> bool:
        p = urlparse(url)
        path = (p.path or "/") + (";" + p.params if p.params else "") + ("?" + p.query if p.query else "")
        best: tuple[int, bool] | None = None
        for allow, pat in self._rules(agent):
            if self._match(pat, path):
                cand = (len(pat), allow)
                if best is None or cand > best:
                    best = cand
        return True if best is None else best[1]


def _is_waf_rejection(content: bytes) -> bool:
    """Some firewalls answer HTTP 200 with a rejection page instead of an error status."""
    head = content[:600].lower()
    return b"request rejected" in head and b"the requested url was rejected" in head


def _looks_js_only(res: FetchResult) -> bool:
    if res.is_pdf:
        return False
    t = res.text.lower()
    return len(t) < 3000 and ("enable javascript" in t or "<noscript" in t) and "<a " not in t
