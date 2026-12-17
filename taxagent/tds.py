"""TDS and TCS: what the library holds from official CBDT sources, arranged for a deductor or collector.

Everything here is read from documents already stored, and shown as written with a link to its source:

* the CBDT forms table, FAQs and guidance notes (Income-tax Rules, 2026): the quarterly statements, certificates,
  challan-cum-statements and declarations, the section of each Act they fall under, and the due date each FAQ
  states;
* CBDT's pages for tax deductors and collectors on incometaxindia.gov.in (Income-tax Act, 1961): due dates for
  deposit and statements, consequences of default and the TCS rates, section by section as the page gives them;
* CBDT notifications and circulars on TDS / TCS (the "TDS / TCS" filter): Income Tax records that name a TDS or
  TCS provision or form.

What is not here is not guessed: CBDT's TDS rate chart opens in a viewer that refuses automated clients, and the
text of the Income-tax Act, 2025 is not published where it can be collected, so no TDS rate table is built.
"""
from __future__ import annotations

import re
from typing import Any

from .sources.itindia import GUIDE_PAGES, SITE, parse_panels

LAW_KEY = "tds-tcs"

# A TDS / TCS provision or form named in a document. Bare form numbers are left out except the TDS ones that mean
# the same in both sets of Rules (Form 16 or 13 of the 2026 Rules are other forms).
TDS_RE = re.compile(
    r"\b(?:TDS|TCS|tax deducted at source|deduction of tax at source|tax collected at source|"
    r"collection of tax at source|deductor|deductee)\b"
    r"|\bsections?\s+(?:19[2-6](?:-?[A-Z]{1,3})?|206A[AB]|206C(?:\([0-9A-Z]+\))?|206CC|206CCA|200A?|201|203A?)(?![0-9])"
    r"|\bsections?\s+39[2-9](?![0-9])"
    r"|\bForm\s+(?:No\.?\s*)?(?:24Q|26Q|27Q|27EQ|26Q[B-E]|15G|15H|16A|27D|24G)\b", re.I)

RATE_CHART_PAGE = f"{SITE}/tax-rates"

# The 1962 forms behind each part of the page (the 2026 form numbers come from CBDT's own table)
GROUPS = [
    ("returns", "Quarterly statements (returns)", {"24Q", "26Q", "27Q", "27EQ"}),
    ("certificates", "TDS / TCS certificates", {"16", "16A", "16B", "16C", "16D", "16E", "27D"}),
    ("challan", "Challan-cum-statements (property, rent, contract and professional fees, virtual digital assets)",
     {"26QB", "26QC", "26QD", "26QE"}),
    ("lower", "Lower or nil deduction or collection, and declarations for no deduction",
     {"13", "15G", "15H", "15C", "15D", "15E", "27C"}),
    ("other", "Other deductor and collector forms",
     {"24G", "26A", "26B", "27A", "27BA", "49B", "12B", "12BAA", "12BB", "12BBA", "15CA", "15CB", "15CC", "15CD"}),
]

# Sections of CBDT's deductor / collector pages, by heading
PANEL_TOPICS = [
    ("deposit", "Deposit of tax deducted or collected", r"^Due date for deposit|^Mode of (?:payment|deposit)"),
    ("statements", "Statements and their due dates",
     r"^Person liable to furnish|^Form for filing|^Quarter ending|^Due date of filing|^Furnishing of T[CD]S statement"),
    ("consequences", "Consequences of default", r"^Consequences|^Penalty$"),
    ("rates", "Rates (higher rate without PAN, TCS rates)", r"^TDS Rate$|^Category-\d|Higher Rate"),
]

_DUE_Q = re.compile(r"due date|time limit|when (?:should|is|to|must|can)|by when|within (?:what|how)|timeline", re.I)


def _iso(d) -> str | None:
    return d.date().isoformat() if hasattr(d, "date") else (d.isoformat() if d else None)


def old_forms(value: str) -> set[str]:
    """'26QB, 26QC, 26QD, 26QE' -> {...}; '15G, 15H.' -> {'15G', '15H'}; '49B(1)' -> {'49B'}."""
    return set(re.findall(r"\b\d{1,2}[A-Z]{0,4}\b", re.sub(r"\(\d+\)", "", (value or "").upper().replace("-", ""))))


def due_answer(text: str) -> str:
    """The answer to the FAQ's question on the due date or time limit, as written ('' if it has none)."""
    t = " ".join((text or "").split())
    starts = [m.start(1) for m in re.finditer(r"(?:^|\s)((?:Q\.?\s?)?\d{1,2}\s?[.:)]\s+(?=[A-Z]))", t)]
    for i, s in enumerate(starts):
        seg = t[s: starts[i + 1] if i + 1 < len(starts) else len(t)]
        q, _, a = seg.partition("?")
        if a and _DUE_Q.search(q):
            a = re.sub(r"^\s*(?:Ans(?:wer)?\.?\s*[:.-]?)\s*", "", a).strip()
            return (a[:900] + "…") if len(a) > 900 else a
    return ""


def tds_ids(repo) -> list[int]:
    """Income Tax records about TDS or TCS: a TDS provision or form in the title or summary, or at least two in the
    opening of the text (the operative part of a notification). The forms' own FAQs are on the TDS / TCS page."""
    rows = repo.query("""SELECT c.document_id, coalesce(c.title, '') || ' ' || coalesce(c.document_number, '') AS head,
                                coalesce(c.plain_summary, '') AS summary, left(coalesce(v.clean_text, ''), 2500) AS body
                         FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
                         WHERE c.law_domain = 'income_tax' AND c.doc_type NOT IN ('return_form', 'guide', 'act', 'rule')
                           AND c.source NOT IN ('incometaxindia_forms', 'incometaxindia_pages')""")
    out = []
    for r in rows:
        if TDS_RE.search(r["head"]) or TDS_RE.search(r["summary"]) or \
                len({m.group(0).lower() for m in TDS_RE.finditer(r["body"])}) >= 2:
            out.append(r["document_id"])
    return sorted(out)


def load(repo) -> dict[str, Any]:
    from . import formsmap
    fm = formsmap.load(repo)
    faq_ids = [f["faq_doc"] for f in fm["forms"] if f["faq_doc"]]
    texts = {r["document_id"]: r for r in repo.query(
        """SELECT c.document_id, v.clean_text, d.last_seen_at FROM v_current_documents c
           JOIN document_versions v ON v.id = c.version_id JOIN documents d ON d.id = c.document_id
           WHERE c.document_id = ANY(%s)""", (faq_ids,))} if faq_ids else {}
    groups = []
    taken = set()
    for key, label, olds in GROUPS:
        items = []
        for f in fm["forms"]:
            if f["form_2026"] in taken or not (old_forms(f["form_1962"]) & olds):
                continue
            taken.add(f["form_2026"])
            t = texts.get(f["faq_doc"]) or {}
            items.append({**f, "due": due_answer(t.get("clean_text") or ""),
                          "last_checked": _iso(t.get("last_seen_at"))})
        groups.append({"key": key, "label": label, "forms": items})
    tds_forms = {f["form_2026"] for g in groups for f in g["forms"]}

    def in_scope(row) -> bool:
        a, b = row["section_1961"] or "", row["section_2025"] or ""
        return bool(re.search(r"(?<![0-9])(19[2-6]|20[0-6])(?![0-9])", a) or re.search(r"(?<![0-9])39[2-9](?![0-9])", b)
                    or any(re.match(r"Form No\. (\S+)", x)[1] in tds_forms for x in row["forms"]))

    pages = []
    for d in repo.query("""SELECT c.document_id, c.title, d.url, d.last_seen_at, v.original_content
                           FROM v_current_documents c JOIN documents d ON d.id = c.document_id
                           JOIN document_versions v ON v.id = c.version_id
                           WHERE c.source = 'incometaxindia_pages' ORDER BY c.title DESC"""):
        panels = parse_panels(bytes(d["original_content"])) if d["original_content"] else []
        topics = []
        for key, label, rx in PANEL_TOPICS:
            chosen = [p for p in panels if re.search(rx, p["title"], re.I)]
            if chosen:
                topics.append({"key": key, "label": label, "panels": chosen})
        pages.append({"document_id": d["document_id"], "title": d["title"], "url": d["url"],
                      "last_checked": _iso(d["last_seen_at"]), "topics": topics})
    return {"groups": groups, "pages": pages, "section_map": [r for r in fm["section_map"] if in_scope(r)],
            "rate_chart_page": RATE_CHART_PAGE, "expected_pages": list(GUIDE_PAGES.values())}
