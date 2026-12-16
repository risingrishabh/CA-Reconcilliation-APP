"""Deterministic legal-text heuristics.

Used two ways:
1. As the offline fallback when no LLM is configured.
2. As an independent cross-check on LLM output during validation (a section
   number the model cites must actually occur in the source, etc.).
"""
from __future__ import annotations

import re
from datetime import date

from ..models import DocType, DocumentMetadata, Summary
from ..sources.base import MONTHS, find_document_number, parse_date

# ------------------------------------------------------------------ sections
SEC_TOKEN = r"\d{1,3}[A-Z]{0,4}(?:\(\s*[0-9A-Za-z]{1,5}\s*\))*"
SECTION_RE = re.compile(
    rf"\b(?:sections?|u/s\.?|sec\.)\s+({SEC_TOKEN}(?:\s*(?:,|and|or|&)\s*{SEC_TOKEN}(?![\w(])(?!\s+(?:day|[A-Z][a-z]+\s+\d{{4}})))*)", re.I)
CLAUSE_OF_SECTION_RE = re.compile(
    rf"\b(?:clause|sub-section|sub-clause)\s*\(\s*([0-9A-Za-z]{{1,5}})\s*\)\s*of\s+section\s+({SEC_TOKEN})", re.I)
RULE_RE = re.compile(rf"\brules?\s+({SEC_TOKEN}(?:\s*(?:,|and|&)\s*{SEC_TOKEN})*)\b(?!\s*,?\s*\d{{4}})", re.I)
AY_RE = re.compile(r"\b(?:assessment\s+years?|A\.?Y\.?)\s*(\d{4})\s*[-–]\s*(\d{2,4})", re.I)
FY_RE = re.compile(r"\b(?:financial\s+years?|F\.?Y\.?|previous\s+year)\s*(\d{4})\s*[-–]\s*(\d{2,4})", re.I)
ACT_RE = re.compile(r"\b((?:Income[- ]tax|Finance|Black Money[^,.]{0,60}|Direct Tax Vivad se Vishwas)\s+"
                    r"(?:\(No\.\s*\d+\)\s+)?Act,?\s*(?:of\s+)?(\d{4}))", re.I)
FORM_RE = re.compile(r"\bForm\s+(?:No\.?\s*)?([0-9]{1,3}[A-Z]{0,3}(?:-[A-Z0-9]+)?)\b")


def _norm_sec(tok: str) -> str:
    tok = re.sub(r"\s+", "", tok)
    m = re.match(r"(\d+)([A-Za-z]*)(.*)", tok)
    return (m[1] + m[2].upper() + m[3]) if m else tok


def extract_sections(text: str) -> list[str]:
    found: list[str] = []
    for m in CLAUSE_OF_SECTION_RE.finditer(text):
        found.append(f"{_norm_sec(m[2])}({m[1]})")
    for m in SECTION_RE.finditer(text):
        group = m[1]
        # Expand "194C and 194J", "139, 143(1) and 144"
        for tok in re.split(r"\s*(?:,|\band\b|\bor\b|&)\s*", group):
            tok = tok.strip()
            if re.fullmatch(SEC_TOKEN, tok) and not re.fullmatch(r"(19|20)\d{2}", tok):
                found.append(_norm_sec(tok))
    seen, out = set(), []
    for s in found:
        if s not in seen:
            seen.add(s); out.append(s)
    return out


def extract_rules(text: str) -> list[str]:
    out: list[str] = []
    for m in RULE_RE.finditer(text):
        for tok in re.split(r"\s*(?:,|\band\b|&)\s*", m[1]):
            tok = _norm_sec(tok.strip())
            if tok and re.fullmatch(SEC_TOKEN, tok) and not re.fullmatch(r"(19|20)\d{2}", tok) and tok not in out:
                out.append(tok)
    return out


def _years(rx: re.Pattern, text: str) -> list[str]:
    out = []
    for m in rx.finditer(text):
        a, b = m[1], m[2]
        b = b[-2:]
        if int(b) == (int(a) + 1) % 100:
            y = f"{a}-{b}"
            if y not in out:
                out.append(y)
    return out


# --------------------------------------------------------------------- dates
LEGAL_DATE_RE = re.compile(
    r"(\d{1,2})(?:st|nd|rd|th)?\s+day\s+of\s+([A-Za-z]{3,9}),?\s+(\d{4})", re.I)


def _legal_date(m: re.Match) -> date | None:
    mo = MONTHS.get(m[2][:3].lower())
    try:
        return date(int(m[3]), mo, int(m[1])) if mo else None
    except ValueError:
        return None


def find_dates(text: str) -> list[date]:
    out = [d for m in LEGAL_DATE_RE.finditer(text) if (d := _legal_date(m))]
    for chunk in re.split(r"[\n;]", text):
        d = parse_date(chunk)
        if d:
            out.append(d)
    return out


EFFECTIVE_RE = re.compile(
    r"(?:come\s+into\s+force|with\s+effect\s+from|w\.e\.f\.?|effective\s+(?:from|date)|"
    r"shall\s+be\s+deemed\s+to\s+have\s+come\s+into\s+force)\s*(?:on|from)?\s*(?:the\s+)?"
    r"([^;]{0,60})", re.I)
DATED_RE = re.compile(r"(?:dated|date\s*:|New\s+Delhi,?\s*(?:the)?|Dated\s+the)\s*[:,-]?\s*([^\n]{0,50})", re.I)


def find_effective_date(text: str) -> date | None:
    for m in EFFECTIVE_RE.finditer(" ".join(text.split())):
        frag = m[1]
        lm = LEGAL_DATE_RE.search(frag)
        d = _legal_date(lm) if lm else parse_date(frag)
        if d:
            return d
    return None


def find_publication_date(text: str) -> date | None:
    head = text[:3000]
    for m in DATED_RE.finditer(head):
        lm = LEGAL_DATE_RE.search(m[1])
        d = _legal_date(lm) if lm else parse_date(m[1])
        if d:
            return d
    ds = find_dates(head)
    return ds[0] if ds else None


# --------------------------------------------------------------- doc type
TYPE_RULES: list[tuple[DocType, list[str]]] = [
    (DocType.PRESS_RELEASE, [r"\bpress\s+release\b", r"press\s+information\s+bureau"]),
    (DocType.CIRCULAR, [r"\bcircular\s+no\.?", r"\bcircular\b"]),
    (DocType.NOTIFICATION, [r"\bnotification\s+no\.?", r"\b[GS]\.\s*S?\.?\s*R\.?\s*\d+|\bS\.O\.\s*\d+",
                            r"in\s+exercise\s+of\s+the\s+powers\s+conferred", r"\bgazette\s+of\s+india\b"]),
    (DocType.ORDER, [r"\border\s+under\s+section\s+119", r"\bF\.\s*No\..*\border\b"]),
    (DocType.RULE, [r"\bincome[- ]tax\s+rules,?\s+19\d\d\b.*\brule\s+1\b", r"^\s*rule\s+\d+[A-Z]*\.\s"]),
    (DocType.ACT, [r"\bbe\s+it\s+enacted\s+by\s+parliament", r"\barrangement\s+of\s+sections\b",
                   r"\bchapter\s+[IVXL]+\b.*\bchapter\s+[IVXL]+\b"]),
    (DocType.FAQ, [r"\bfrequently\s+asked\s+questions\b", r"\bFAQs?\b"]),
]


def classify_doc_type(text: str, hint: DocType | None = None) -> tuple[DocType, float]:
    head = text[:4000]
    scores: dict[DocType, int] = {}
    for dt, pats in TYPE_RULES:
        for p in pats:
            if re.search(p, head, re.I | re.S | re.M):
                scores[dt] = scores.get(dt, 0) + 1
    # Notifications amending the Rules are notifications, not the Rules themselves.
    if DocType.NOTIFICATION in scores and DocType.RULE in scores:
        scores.pop(DocType.RULE)
    if not scores:
        return (hint, 0.5) if hint else (DocType.OTHER, 0.2)
    best = max(scores, key=lambda k: (scores[k], k == hint))
    conf = min(0.95, 0.55 + 0.15 * scores[best] + (0.1 if best == hint else 0))
    return best, round(conf, 2)


# ------------------------------------------------------------ tax category
def _sec_num(sec: str) -> tuple[int, str]:
    m = re.match(r"(\d+)([A-Z]*)", sec)
    return (int(m[1]), m[2]) if m else (0, "")


def categories_for_section(sec: str) -> list[str]:
    n, suf = _sec_num(sec)
    if n == 10:
        return ["exemptions"]
    if n in (11, 12, 13) or (n == 80 and suf == "G"):
        return ["charitable_trusts"] + (["deductions"] if n == 80 else [])
    if 15 <= n <= 17:
        return ["income_from_salary"]
    if 22 <= n <= 27:
        return ["income_from_house_property"]
    if 28 <= n <= 44:
        return ["business_and_profession"]
    if 45 <= n <= 55:
        return ["capital_gains"]
    if 56 <= n <= 59:
        return ["income_from_other_sources"]
    if n == 80 and suf:
        return ["deductions"]
    if n == 92 or 90 <= n <= 94:
        return ["international_taxation_and_transfer_pricing"]
    if n == 115 and suf.startswith("BA"):
        return ["tax_rates_and_regime"]
    if n == 115 and suf.startswith(("A", "B", "C", "D", "E", "F", "G", "H", "J", "U", "V")):
        return ["tax_rates_and_regime"]
    if 139 <= n <= 140:
        return ["return_filing"]
    if 142 <= n <= 158:
        return ["assessment_and_reassessment"]
    if 190 <= n <= 206:
        return ["tds_tcs"]
    if 207 <= n <= 219 or (n == 234 and suf in ("A", "B", "C")):
        return ["advance_tax_and_interest"]
    if 234 <= n <= 234 and suf in ("E", "F"):
        return ["appeals_and_penalties"]
    if 246 <= n <= 275:
        return ["appeals_and_penalties"]
    if 119 <= n <= 138 or 282 <= n <= 298:
        return ["procedure_and_administration"]
    return []


CATEGORY_KEYWORDS = {
    "income_from_salary": ["salary", "salaries", "perquisite", "employer", "standard deduction"],
    "income_from_house_property": ["house property", "annual value", "let out"],
    "business_and_profession": ["business", "profession", "depreciation", "presumptive"],
    "capital_gains": ["capital gain", "cost of acquisition", "indexation", "long-term capital", "short-term capital"],
    "income_from_other_sources": ["other sources", "dividend", "interest income", "gift"],
    "deductions": ["deduction under chapter vi-a", "section 80c", "section 80d", "deduction"],
    "exemptions": ["exempt", "exemption"],
    "tds_tcs": ["tax deducted at source", "deduction of tax at source", "tds", "tcs", "collection at source",
                "deductor"],
    "advance_tax_and_interest": ["advance tax", "interest under section 234", "234a", "234b", "234c"],
    "return_filing": ["return of income", "due date for furnishing", "itr", "belated return", "updated return"],
    "assessment_and_reassessment": ["assessment", "reassessment", "scrutiny", "faceless"],
    "appeals_and_penalties": ["appeal", "penalty", "prosecution", "tribunal", "condonation"],
    "international_taxation_and_transfer_pricing": ["transfer pricing", "dtaa", "double taxation", "non-resident",
                                                    "arm's length", "equalisation levy"],
    "charitable_trusts": ["charitable", "trust", "religious", "12a", "12ab", "80g"],
    "tax_rates_and_regime": ["new tax regime", "115bac", "rates of income-tax", "surcharge", "cess"],
    "procedure_and_administration": ["cbdt", "pan", "aadhaar", "e-filing", "jurisdiction", "condone",
                                     "form no", "verification"],
}


def classify_categories(text: str, sections: list[str]) -> list[str]:
    scores: dict[str, float] = {}
    for s in sections:
        for c in categories_for_section(s):
            scores[c] = scores.get(c, 0) + 2
    low = text.lower()
    for cat, kws in CATEGORY_KEYWORDS.items():
        for kw in kws:
            n = low.count(kw)
            if n:
                scores[cat] = scores.get(cat, 0) + min(n, 5) * 0.5
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    top = [c for c, s in ranked if s >= max(1.5, ranked[0][1] * 0.35)][:3] if ranked else []
    return top or ["other"]


# ----------------------------------------------------------- metadata
def extract_metadata(text: str, hint: DocType | None = None, title: str | None = None) -> DocumentMetadata:
    dt, conf = classify_doc_type(text, hint)
    sections = extract_sections(text)
    acts = []
    for m in ACT_RE.finditer(text):
        a = re.sub(r"\s+", " ", m[1]).strip()
        a = re.sub(r"(?i)^income tax", "Income-tax", a)
        if a not in acts:
            acts.append(a)
    issuer = None
    if re.search(r"central\s+board\s+of\s+direct\s+taxes|CBDT", text[:5000], re.I):
        issuer = "Central Board of Direct Taxes (CBDT)"
    elif re.search(r"ministry\s+of\s+finance", text[:5000], re.I):
        issuer = "Ministry of Finance"
    supersedes = [find_document_number(m[0]) or m[0] for m in re.finditer(
        r"(?:in\s+supersession\s+of|supersed\w*|modif\w*\s+to|amend\w*)\s+[^.]{0,30}?"
        r"(?:circular|notification)\s+no\.?\s*[A-Z]?\d+\s*/\s*\d{4}", text, re.I)]
    return DocumentMetadata(
        doc_type=dt, doc_type_confidence=conf, title=_guess_title(text, prefer_subject=True) or title,
        document_number=find_document_number(text[:3000]),
        tax_categories=classify_categories(text, sections),
        section_references=sections[:40], rule_references=extract_rules(text)[:20],
        acts_referenced=acts[:10], publication_date=find_publication_date(text),
        effective_date=find_effective_date(text), assessment_years=_years(AY_RE, text),
        financial_years=_years(FY_RE, text), issuing_authority=issuer,
        amends_or_supersedes=list(dict.fromkeys(supersedes))[:10],
        keywords=list(dict.fromkeys(f"Form {f}" for f in FORM_RE.findall(text)))[:10])


def _guess_title(text: str, prefer_subject: bool = False) -> str | None:
    m = re.search(r"(?:\b(?:subject|sub\.?)\s*:|\bsubject\s*[-–])\s*(.{10,300}?)"
                  r"(?:\s+-\s*reg\.?|\n\n|\.\s+(?=[A-Z][a-z])|\n\d+\.\s)",
                  text, re.I | re.S)
    if m:
        return " ".join(m[1].split()).rstrip(" -")
    m = re.search(r"(?:may\s+be\s+called|shall\s+be\s+called)\s+the\s+(.{8,150}?)[.,]", text, re.I)
    if m:
        return " ".join(m[1].split())
    if prefer_subject:
        m = re.search(r"hereby\s+(notifies|specifies|makes|amends)\s+(.{10,160}?)[,.;]", " ".join(text.split()), re.I)
        if m:
            return (m[1] + " " + m[2]).capitalize()
        return None
    for ln in text.splitlines():
        if 20 < len(ln) < 200 and not HEADERISH.search(ln):
            return ln.strip()
    return None


# ------------------------------------------------------------- summary
SENT_SPLIT = re.compile(r"(?<=[.;:])\s+(?=[A-Z(\"'])")


HEADERISH = re.compile(r"(?i)government of india|ministry of finance|department of revenue|central board of "
                       r"direct taxes\)?$|^notification$|^circular|synthetic test fixture|under secretary|^f\.\s*no|^new delhi")


def _blocks(text: str) -> list[str]:
    """Re-join hard-wrapped lines into paragraphs; keep headings/letterhead as separate blocks."""
    blocks, cur = [], []
    for ln in text.splitlines():
        ln = ln.strip()
        heading = (not ln or ln.isupper() or HEADERISH.search(ln)
                   or (len(ln) < 60 and len(ln.split()) < 5 and not re.search(r"[.,;:\-]$", ln)))
        new_para = bool(re.match(r"\(?\d{1,2}[.)]\s|\([a-z]{1,4}\)\s|(S\.\s?O\.|G\.\s?S\.\s?R\.)\s*\d", ln))
        if heading or new_para:
            if cur:
                blocks.append(" ".join(cur)); cur = []
            if heading:
                if ln:
                    blocks.append("#" + ln)
                continue
        cur.append(ln)
    if cur:
        blocks.append(" ".join(cur))
    return blocks


def sentences(text: str) -> list[str]:
    out = []
    for b in _blocks(text):
        if b.startswith("#"):
            continue
        for sent in SENT_SPLIT.split(b):
            sent = re.sub(r"^\(?\d{1,2}[.)]\s*(\(\d+\)\s*)?", "", sent.strip())
            sent = re.sub(r"^(S\.\s?O\.|G\.\s?S\.\s?R\.)\s*[\w()]+\.?\s*[-–]+\s*", "", sent)
            letters = [c for c in sent if c.isalpha()]
            if (25 < len(sent) < 600 and not HEADERISH.search(sent)
                    and sum(c.isupper() for c in letters) < 0.5 * max(len(letters), 1)):
                out.append(sent)
    return out


def extractive_summary(text: str, meta: DocumentMetadata) -> Summary:
    sents = sentences(text)
    key_verbs = re.compile(r"\b(has\s+decided|hereby|notif(?:y|ies)|extend\w*|clarif\w*|"
                           r"specif(?:y|ies)|amend\w*|prescrib\w*|condon\w*|relax\w*|exempt\w*)\b", re.I)
    cond_re = re.compile(r"\b(subject\s+to|provided\s+that|on\s+the\s+condition|conditions?|if\s+the|"
                         r"only\s+where|shall\s+be\s+required)\b", re.I)
    elig_re = re.compile(r"\b(eligible|shall\s+be\s+allowed|entitled|applicable\s+to|applies\s+to|"
                         r"in\s+the\s+case\s+of)\b", re.I)
    exc_re = re.compile(r"\b(shall\s+not\s+apply|except|excluding|not\s+be\s+(?:allowed|eligible|applicable)|"
                        r"other\s+than|does\s+not\s+apply)\b", re.I)
    key = [s for s in sents if key_verbs.search(s)][:5] or sents[:3]
    label = meta.doc_type.value.replace("_", " ")
    num = f" ({meta.document_number})" if meta.document_number else ""
    secs = ", ".join(meta.section_references[:5])
    opening = f"This {label}{num}"
    if meta.issuing_authority:
        opening += f" issued by the {meta.issuing_authority}"
    if secs:
        act = "the GST Acts" if getattr(meta.law_domain, "value", meta.law_domain) == "gst" else "the Income-tax Act"
        opening += f" concerns section(s) {secs} of {act}"
    opening += "."
    body = " ".join(_simplify(s) for s in key[:2])
    eff = f" It is effective from {meta.effective_date:%d %B %Y}." if meta.effective_date else ""
    return Summary(
        plain_summary=(opening + " " + body + eff).strip(),
        key_points=[_simplify(s) for s in key],
        conditions=[_simplify(s) for s in sents if cond_re.search(s)][:6],
        eligibility=[_simplify(s) for s in sents if elig_re.search(s)][:6],
        exceptions=[_simplify(s) for s in sents if exc_re.search(s)][:6],
        who_is_affected=None, action_required=None)


SIMPLE = [(r"\bhereinafter referred to as\b", "called"), (r"\bin exercise of the powers conferred by\b", "using powers under"),
          (r"\bnotwithstanding\b", "despite"), (r"\bthe said\b", "the"), (r"\bherein\b", "here"),
          (r"\bthereof\b", "of it"), (r"\bpursuant to\b", "under"), (r"\bprior to\b", "before"),
          (r"\bsubsequent to\b", "after"), (r"\bwith effect from\b", "from"), (r"\bin respect of\b", "for"),
          (r"\bassessee\b", "taxpayer")]


def _simplify(s: str) -> str:
    for a, b in SIMPLE:
        s = re.sub(a, b, s, flags=re.I)
    s = s.strip().rstrip(",")
    return s[:1].upper() + s[1:]
