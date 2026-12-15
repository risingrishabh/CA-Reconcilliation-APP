"""Validation of AI output against the original legal text.

Every check is deterministic and explainable, so a reviewer can see *why* a
record was flagged. In online mode an extra LLM "second opinion" check runs.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from .ai import rules
from .ai.llm import LLMClient
from .ai.processor import verify_with_llm
from .models import DocumentMetadata, ExtractedDocument, Summary, ValidationResult

AMOUNT_RE = re.compile(r"(?:Rs\.?|₹|INR)\s*([\d,]+(?:\.\d+)?)\s*(lakh|crore)?", re.I)
PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|per\s*cent)", re.I)
DATE_IN_SUMMARY_RE = re.compile(
    r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?,?\s+\d{4}\b"
    r"|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}\b"
    r"|\b\d{1,2}[./-]\d{1,2}[./-]\d{4}\b", re.I)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w%./()-]+", " ", s.lower())).strip()


def _digits(s: str) -> str:
    return re.sub(r"[^\d.]", "", s)


def section_in_text(sec: str, text: str) -> bool:
    """Is a section reference genuinely present in the source?"""
    base = re.match(r"\d+[A-Z]*", sec)
    if not base:
        return False
    b = base.group(0)
    if re.search(rf"\b{re.escape(b)}\b", text):
        sub = re.findall(r"\(([^)]+)\)", sec)
        # For "10(10D)" accept "10(10D)" or "clause (10D) of section 10"
        return all(re.search(rf"\(\s*{re.escape(x)}\s*\)", text, re.I) for x in sub)
    return False


def quote_supported(quote: str, text_norm: str) -> float:
    q = _norm(quote)
    if len(q) < 15:
        return 1.0
    if q in text_norm:
        return 1.0
    # Fuzzy: best matching window around the longest common anchor
    anchor = max(q.split(), key=len)
    best = 0.0
    for m in re.finditer(re.escape(anchor), text_norm):
        start = max(0, m.start() - len(q))
        window = text_norm[start:m.end() + len(q)]
        sm = SequenceMatcher(None, q, window, autojunk=False)
        blocks = sum(b.size for b in sm.get_matching_blocks())
        best = max(best, blocks / len(q))
        if best > 0.95:
            break
    return round(best, 2)


def _amount_values(text: str) -> set[str]:
    out = set()
    for m in AMOUNT_RE.finditer(text):
        out.add(_digits(m[1]).rstrip("0").rstrip(".") + (m[2] or "").lower())
    return out


def validate(extracted: ExtractedDocument, meta: DocumentMetadata, summary: Summary,
             llm: LLMClient | None = None, threshold: float = 0.75) -> ValidationResult:
    text = extracted.clean_text
    tnorm = _norm(text)
    checks: dict = {}
    issues: list[str] = []
    critical = False
    weights: dict[str, float] = {}

    # 1. Extraction quality
    checks["extraction_quality"] = extracted.quality_score
    weights["extraction_quality"] = 1.0
    if extracted.quality_score < 0.6:
        issues.append(f"low extraction quality ({extracted.quality_score}): {', '.join(extracted.quality_issues[:3])}")

    # 2. Section references must exist in the source
    secs = meta.section_references
    bad_secs = [s for s in secs if not section_in_text(s, text)]
    checks["sections_verified"] = f"{len(secs) - len(bad_secs)}/{len(secs)}"
    checks["sections_score"] = 1.0 if not secs else round(1 - len(bad_secs) / len(secs), 2)
    weights["sections_score"] = 1.5
    if bad_secs:
        issues.append(f"section reference(s) not found in source: {', '.join(bad_secs[:8])}")
        critical = True

    # 3. Dates must exist in the source
    src_dates = set(rules.find_dates(text))
    date_score, n_dates = 1.0, 0
    for label, d in (("publication_date", meta.publication_date), ("effective_date", meta.effective_date)):
        if d:
            n_dates += 1
            ok = d in src_dates
            checks[f"{label}_in_source"] = ok
            if not ok:
                date_score -= 0.5
                issues.append(f"{label} {d.isoformat()} not found in source text")
                critical = True
    if not meta.publication_date:
        issues.append("publication date could not be determined")
    checks["dates_score"] = max(0.0, date_score)
    weights["dates_score"] = 1.5

    # 4. Numbers / dates / sections stated in the summary must occur in the source
    stext = " ".join([summary.plain_summary, *summary.key_points, *summary.conditions,
                      *summary.eligibility, *summary.exceptions, summary.action_required or ""])
    unsupported: list[str] = []
    src_amounts = _amount_values(text)
    for m in AMOUNT_RE.finditer(stext):
        v = _digits(m[1]).rstrip("0").rstrip(".") + (m[2] or "").lower()
        if v not in src_amounts:
            unsupported.append(m[0])
    src_pcts = {_digits(m[1]) for m in PCT_RE.finditer(text)}
    unsupported += [m[0] for m in PCT_RE.finditer(stext) if _digits(m[1]) not in src_pcts]
    for m in DATE_IN_SUMMARY_RE.finditer(stext):
        ds = rules.find_dates(m[0])
        if ds and ds[0] not in src_dates:
            unsupported.append(m[0])
    for s in set(rules.extract_sections(stext)):
        if not section_in_text(s, text):
            unsupported.append(f"section {s}")
    checks["summary_facts_unsupported"] = unsupported
    checks["summary_facts_score"] = 1.0 if not unsupported else max(0.0, 1 - 0.34 * len(unsupported))
    weights["summary_facts_score"] = 2.0
    if unsupported:
        issues.append(f"summary states facts not found in source: {', '.join(unsupported[:6])}")
        critical = True

    # 5. Evidence quotes (online mode) must be verbatim in the source
    if summary.evidence:
        scores = [quote_supported(q, tnorm) for q in summary.evidence]
        weak = [q for q, s in zip(summary.evidence, scores) if s < 0.85]
        checks["evidence_score"] = round(sum(scores) / len(scores), 2)
        weights["evidence_score"] = 1.5
        if weak:
            issues.append(f"{len(weak)} evidence quote(s) not found verbatim in source")

    # 6. Summary completeness
    words = len(summary.plain_summary.split())
    comp = 1.0
    if words < 25:
        comp -= 0.5; issues.append(f"summary is very short ({words} words)")
    if not summary.key_points:
        comp -= 0.3; issues.append("no key points extracted")
    if summary.truncated:
        comp -= 0.2; issues.append("long document: summary based on leading sections only")
    checks["completeness_score"] = max(0.0, comp)
    weights["completeness_score"] = 1.0

    # 7. Classification confidence / agreement with rules
    rule_type, _ = rules.classify_doc_type(text)
    checks["doc_type_rule_agrees"] = rule_type == meta.doc_type
    cls = meta.doc_type_confidence if rule_type == meta.doc_type else meta.doc_type_confidence * 0.6
    checks["classification_score"] = round(cls, 2)
    weights["classification_score"] = 1.0
    if cls < 0.5:
        issues.append(f"uncertain document type ({meta.doc_type.value}, confidence {cls:.2f})")

    # 8. LLM second opinion (online only)
    if llm is not None and not llm.offline:
        v = verify_with_llm(llm, summary, text)
        if v:
            checks["llm_verification"] = v
            checks["llm_verification_score"] = float(v.get("score") or 0)
            weights["llm_verification_score"] = 2.0
            if v.get("misstatements"):
                critical = True
                issues.append("LLM verifier found misstatements: " + "; ".join(map(str, v["misstatements"]))[:300])
            if v.get("unsupported_claims"):
                issues.append("LLM verifier found unsupported claims: " +
                              "; ".join(map(str, v["unsupported_claims"]))[:300])

    score = sum(float(checks[k]) * w for k, w in weights.items()) / sum(weights.values())
    score = round(score, 3)
    if not summary.plain_summary.strip() or score < 0.4:
        status = "failed"
    elif critical or score < threshold:
        status = "needs_review"
    else:
        status = "passed"
    return ValidationResult(score=score, status=status, checks=checks, issues=issues)
