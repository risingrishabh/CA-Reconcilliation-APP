import os
from pathlib import Path

import psycopg
import pytest

from taxagent.config import Settings
from taxagent.fetch import FetchError, FetchResult

FIX = Path(__file__).parent / "fixtures"
BASE = "https://incometaxindia.gov.in"
TEST_DB = os.getenv("TEST_DATABASE_URL", "postgresql://postgres@localhost:5432/taxagent_test")


class FakeFetcher:
    """Serves fixture files for official URLs: no network in tests."""

    def __init__(self, routes: dict[str, str]):
        self.routes = dict(routes)
        self.calls: list[str] = []

    def get(self, url, render_js=False):
        self.calls.append(url)
        if url not in self.routes:
            raise FetchError(f"{url}: HTTP 404")
        p = FIX / self.routes[url]
        ctype = "application/pdf" if p.suffix == ".pdf" else "text/html"
        return FetchResult(url, 200, p.read_bytes(), ctype)


@pytest.fixture
def routes():
    return {
        f"{BASE}/Pages/communications/circulars.aspx": "listing_circulars.html",
        f"{BASE}/communications/circular/circular_99_2026.pdf": "circular_99_2026_v1.pdf",
        f"{BASE}/communications/notification/notification_98_2026.pdf": "notification_98_2026_scanned.pdf",
        f"{BASE}/communications/notification/notification-97-2026.htm": "notification_97_2026.html",
    }


@pytest.fixture
def fake_fetcher(routes):
    return FakeFetcher(routes)


@pytest.fixture
def settings(tmp_path):
    s = Settings()
    s.openai_api_key = ""            # offline mode
    s.database_url = TEST_DB
    s.download_dir = tmp_path / "downloads"
    s.manual_inbox_dir = tmp_path / "inbox"
    s.http_delay = 0
    return s


def _ensure_db():
    admin = TEST_DB.rsplit("/", 1)[0] + "/postgres"
    name = TEST_DB.rsplit("/", 1)[1]
    try:
        with psycopg.connect(admin, autocommit=True) as c:
            if not c.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone():
                c.execute(f'CREATE DATABASE "{name}"')
        return True
    except psycopg.OperationalError:
        return False


@pytest.fixture
def repo(settings):
    if not _ensure_db():
        pytest.skip("PostgreSQL not available")
    from taxagent.db import Repository
    r = Repository(settings.database_url, settings.embedding_dim)
    r.reset()
    r.init_schema()
    yield r
    r.close()
