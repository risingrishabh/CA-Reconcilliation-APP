"""OpenAI wrapper with throttling, retries, call budget and JSON output.

When no ``OPENAI_API_KEY`` is set the client runs in *offline* mode and every
AI step uses a deterministic rule-based fallback (see ``rules.py``). That keeps
the pipeline runnable for development, tests and demos without API billing.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import threading
import time

from tenacity import retry, retry_if_exception, stop_after_attempt, wait_random_exponential

from ..config import Settings

log = logging.getLogger(__name__)


class BudgetExceeded(RuntimeError):
    pass


def _retryable(e: BaseException) -> bool:
    try:
        import openai
    except ImportError:  # pragma: no cover
        return False
    return isinstance(e, (openai.RateLimitError, openai.APITimeoutError,
                          openai.APIConnectionError, openai.InternalServerError))


class LLMClient:
    def __init__(self, settings: Settings):
        self.s = settings
        self.offline = settings.offline
        self.calls = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self._lock = threading.Lock()
        self._last = 0.0
        self._client = None
        if not self.offline:
            from openai import OpenAI
            self._client = OpenAI(api_key=settings.openai_api_key, max_retries=0, timeout=120)

    @property
    def model_name(self) -> str:
        return "offline-rules" if self.offline else self.s.openai_model

    @property
    def embedding_model_name(self) -> str:
        return "offline-hashing" if self.offline else self.s.embedding_model

    # ------------------------------------------------------------ plumbing
    def _throttle(self) -> None:
        interval = 60.0 / max(self.s.openai_rpm, 1)
        with self._lock:
            if self.s.max_llm_calls_per_run and self.calls >= self.s.max_llm_calls_per_run:
                raise BudgetExceeded(f"LLM call budget of {self.s.max_llm_calls_per_run} reached")
            wait = self._last + interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            self.calls += 1

    def usage(self) -> dict:
        return {"llm_calls": self.calls, "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
                "model": self.model_name}

    # ---------------------------------------------------------------- chat
    def chat_json(self, system: str, user: str, schema_hint: str = "") -> dict:
        """Ask the model for a JSON object. Raises in offline mode (callers use fallbacks)."""
        if self.offline:
            raise RuntimeError("offline mode")
        return self._chat_json(system, user + ("\n\nReturn JSON matching:\n" + schema_hint if schema_hint else ""))

    @retry(reraise=True, stop=stop_after_attempt(6), wait=wait_random_exponential(min=2, max=60),
           retry=retry_if_exception(_retryable))
    def _chat_json(self, system: str, user: str) -> dict:
        self._throttle()
        resp = self._client.chat.completions.create(
            model=self.s.openai_model, temperature=0,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        if resp.usage:
            self.tokens_in += resp.usage.prompt_tokens
            self.tokens_out += resp.usage.completion_tokens
        content = resp.choices[0].message.content or "{}"
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", content, re.S)
            return json.loads(m.group(0)) if m else {}

    # ----------------------------------------------------------- embedding
    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if self.offline:
            return [hashing_embedding(t, self.s.embedding_dim) for t in texts]
        out: list[list[float]] = []
        for i in range(0, len(texts), 64):
            out.extend(self._embed_batch(texts[i:i + 64]))
        return out

    @retry(reraise=True, stop=stop_after_attempt(6), wait=wait_random_exponential(min=2, max=60),
           retry=retry_if_exception(_retryable))
    def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        self._throttle()
        resp = self._client.embeddings.create(model=self.s.embedding_model, input=batch,
                                              dimensions=self.s.embedding_dim)
        if resp.usage:
            self.tokens_in += resp.usage.prompt_tokens
        return [d.embedding for d in resp.data]


def hashing_embedding(text: str, dim: int) -> list[float]:
    """Deterministic bag-of-words hashing vector (offline stand-in for real embeddings).

    Good enough for keyword-ish similarity in demos/tests; replace with OpenAI
    embeddings in production by setting OPENAI_API_KEY and re-running `embed`.
    """
    vec = [0.0] * dim
    tokens = re.findall(r"[a-z0-9]+(?:\([0-9a-z]+\))*", text.lower())
    for tok in tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:])]:
        h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "big")
        vec[h % dim] += 1.0 if (h >> 63) & 1 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


_singleton: LLMClient | None = None


def get_llm(settings: Settings) -> LLMClient:
    global _singleton
    if _singleton is None or _singleton.s is not settings:
        _singleton = LLMClient(settings)
    return _singleton
