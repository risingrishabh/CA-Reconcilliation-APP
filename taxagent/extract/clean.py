"""Text clean-up and extraction-quality heuristics."""
from __future__ import annotations

import re
from collections import Counter

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
WORD = re.compile(r"[A-Za-z]{2,}")
COMMON = set("""the of and to in a is for by under section shall be as or any with on
this that income tax act rules from such which date notification circular board
assessee year person said may not are has have provided where under-section""".split())


def _is_mostly_devanagari(line: str) -> bool:
    letters = [c for c in line if c.isalpha()]
    return bool(letters) and sum(bool(DEVANAGARI.match(c)) for c in letters) / len(letters) > 0.6


OCR_FIXES = [
    (re.compile(r"\b[lI|]st\b"), "1st"),                      # "lst day of April" -> "1st"
    (re.compile(r"\b[lI|](\d)(st|nd|rd|th)\b"), r"1\1\2"),      # "l1th" -> "11th"
    (re.compile(r"(?<=\d)[Oo](?=\d)"), "0"),                  # "2O26" -> "2026"
    (re.compile(r"(?<=\d)[lI](?=\d)"), "1"),                  # "2l5" -> "215"
    (re.compile(r"\bRs\s*,"), "Rs."),
    (re.compile(r"\bsectlon\b", re.I), "section"),
]


def fix_ocr_errors(text: str) -> str:
    """Correct frequent Tesseract confusions in legal text (l/1, O/0)."""
    for rx, rep in OCR_FIXES:
        text = rx.sub(rep, text)
    return text


_SURROGATES = re.compile("[\ud800-\udfff]")


def clean_text(text: str, drop_hindi: bool = True) -> tuple[str, list[str]]:
    """Normalise whitespace, de-hyphenate, strip repeated headers/footers and page numbers.

    Returns (clean_text, notes).
    """
    notes: list[str] = []
    text = _SURROGATES.sub("", text)      # half an emoji from a broken PDF text layer: not storable as UTF-8
    text = text.replace("\r", "\n").replace(" ", " ").replace("­", "")
    text = re.sub(r"[‘’]", "'", text)
    text = re.sub(r"[“”]", '"', text)
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)          # de-hyphenate line breaks
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]

    # Repeated short lines (running headers/footers) appearing on 3+ pages
    counts = Counter(ln for ln in lines if 0 < len(ln) < 80)
    repeated = {ln for ln, c in counts.items() if c >= 3 and not re.fullmatch(r"[\d().\s]+", ln)}
    if repeated:
        notes.append(f"removed {len(repeated)} repeated header/footer line(s)")

    out, hindi = [], 0
    for ln in lines:
        if ln in repeated:
            continue
        if re.fullmatch(r"(page\s*)?\d+(\s*(of|/)\s*\d+)?|-\s*\d+\s*-", ln, re.I):
            continue                                       # bare page numbers
        if drop_hindi and _is_mostly_devanagari(ln):
            hindi += 1
            continue
        out.append(ln)
    if hindi:
        notes.append(f"dropped {hindi} Hindi-language line(s) (bilingual document)")

    cleaned = "\n".join(out)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, notes


def quality_score(text: str, pages: int = 1) -> tuple[float, list[str]]:
    """Heuristic 0..1 score of how usable extracted text is."""
    issues: list[str] = []
    if not text.strip():
        return 0.0, ["no text extracted"]
    n = len(text)
    printable = sum(c.isprintable() or c in "\n\t" for c in text) / n
    alpha = sum(c.isalpha() for c in text) / n
    words = WORD.findall(text.lower())
    common = sum(w in COMMON for w in words) / max(len(words), 1)
    per_page = n / max(pages, 1)

    score = 1.0
    if printable < 0.97:
        score -= 0.3; issues.append(f"non-printable characters ({1 - printable:.0%})")
    if alpha < 0.55:
        score -= 0.25; issues.append(f"low alphabetic ratio ({alpha:.0%})")
    if common < 0.12:
        score -= 0.25; issues.append(f"few common English/legal words ({common:.0%}) – possible OCR noise")
    if per_page < 200:
        score -= 0.2; issues.append(f"little text per page ({per_page:.0f} chars)")
    if re.search(r"(.)\1{9,}", text):
        score -= 0.1; issues.append("long runs of repeated characters")
    return max(0.0, round(score, 2)), issues
