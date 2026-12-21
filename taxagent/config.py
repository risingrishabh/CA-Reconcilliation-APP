"""Runtime configuration, read from environment variables / .env."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    return default if v is None or v == "" else v.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    v = os.getenv(name)
    return default if not v else int(v)


def _float(name: str, default: float) -> float:
    v = os.getenv(name)
    return default if not v else float(v)


@dataclass
class Settings:
    database_url: str = field(default_factory=lambda: os.getenv(
        "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/taxagent"))

    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))
    openai_model: str = field(default_factory=lambda: os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    embedding_model: str = field(default_factory=lambda: os.getenv(
        "OPENAI_EMBEDDING_MODEL", "text-embedding-3-small"))
    embedding_dim: int = field(default_factory=lambda: _int("EMBEDDING_DIM", 1536))
    openai_max_retries: int = field(default_factory=lambda: _int("OPENAI_MAX_RETRIES", 5))
    openai_rpm: int = field(default_factory=lambda: _int("OPENAI_REQUESTS_PER_MINUTE", 30))
    max_llm_calls_per_run: int = field(default_factory=lambda: _int("MAX_LLM_CALLS_PER_RUN", 500))

    sources: list[str] = field(default_factory=lambda: [s.strip() for s in os.getenv(
        "SOURCES", "cbic_gst_laws,cbic_gst_notifications,cbic_gst_circulars,incometax_portal_guides,incometax_portal_itr,indiacode_income_tax_acts,incometax_portal_updates,incometaxindia_forms,incometaxindia_faqs,incometaxindia_pages,gstn_advisories,gst_council_meetings,gst_council_press,gstat,egazette_mca,manual_inbox").split(",") if s.strip()])
    user_agent: str = field(default_factory=lambda: os.getenv(
        "HTTP_USER_AGENT", "TaxResearchAgent/0.1 (+research POC)"))
    http_delay: float = field(default_factory=lambda: _float("HTTP_DELAY_SECONDS", 2.0))
    http_timeout: float = field(default_factory=lambda: _float("HTTP_TIMEOUT_SECONDS", 60))
    use_playwright: bool = field(default_factory=lambda: _bool("USE_PLAYWRIGHT_FALLBACK", True))
    max_docs_per_source: int = field(default_factory=lambda: _int("MAX_DOCS_PER_SOURCE", 25))
    download_dir: Path = field(default_factory=lambda: Path(os.getenv("DOWNLOAD_DIR", "./data/downloads")))
    manual_inbox_dir: Path = field(default_factory=lambda: Path(os.getenv("MANUAL_INBOX_DIR", "./data/inbox")))

    ocr_lang: str = field(default_factory=lambda: os.getenv("OCR_LANG", "eng"))
    ocr_min_chars_per_page: int = field(default_factory=lambda: _int("OCR_MIN_CHARS_PER_PAGE", 80))
    review_threshold: float = field(default_factory=lambda: _float("VALIDATION_REVIEW_THRESHOLD", 0.75))

    schedule_cron: str = field(default_factory=lambda: os.getenv("SCHEDULE_CRON", "0 6 * * *"))

    @property
    def offline(self) -> bool:
        """True when no OpenAI key is configured: rule-based fallbacks are used."""
        return not self.openai_api_key


def get_settings() -> Settings:
    return Settings()
