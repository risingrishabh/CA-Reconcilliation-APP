"""Chunking + embedding generation."""
from __future__ import annotations

import re

from ..models import Summary
from .llm import LLMClient


def chunk_text(text: str, max_chars: int = 2000, overlap: int = 200) -> list[str]:
    """Split on paragraph boundaries into ~max_chars chunks with a small overlap."""
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n(?=\(?\d+[.)]\s)", text) if p.strip()]
    chunks: list[str] = []
    cur = ""
    for p in paras:
        while len(p) > max_chars:                      # very long paragraph
            cut = p.rfind(". ", 0, max_chars)
            cut = cut + 1 if cut > max_chars // 2 else max_chars
            if cur:
                chunks.append(cur); cur = ""
            chunks.append(p[:cut].strip())
            p = p[max(cut - overlap, 0):].strip() if cut > overlap else p[cut:].strip()
        if len(cur) + len(p) + 2 > max_chars and cur:
            chunks.append(cur)
            cur = cur[-overlap:] + "\n" + p if overlap else p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur.strip():
        chunks.append(cur.strip())
    return chunks


def build_embedding_items(llm: LLMClient, text: str, summary: Summary | None, title: str | None,
                          max_chunks: int = 200) -> list[tuple[str, str, list[float]]]:
    prefix = f"{title}\n" if title else ""
    pieces: list[tuple[str, str]] = [("text", prefix + c) for c in chunk_text(text)[:max_chunks]]
    if summary and summary.plain_summary:
        pieces.insert(0, ("summary", prefix + summary.plain_summary + "\n- " + "\n- ".join(summary.key_points)))
    vectors = llm.embed([p[1] for p in pieces])
    return [(k, c, v) for (k, c), v in zip(pieces, vectors)]
