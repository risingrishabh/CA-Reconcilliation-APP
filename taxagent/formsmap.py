"""Forms under the Income-tax Rules, 2026 and the section map between the Income-tax Acts of 1961 and 2025.

Both are read from official CBDT documents stored in the library (source ``incometaxindia_forms``):

* the forms table on incometaxindia.gov.in gives each 2026 form, the 1962 form it replaces, and its FAQ and
  guidance note;
* each form's FAQ opens with "Corresponding section of I.T. Act, 1961 / 2025" and "Corresponding Rule of I.T.
  Rules, 1962 / 2026". Those values, copied as written, are the section map. A row is ``official``: it is
  stated in the CBDT document it links to. Sections no form FAQ mentions are not in the map; nothing is
  inferred.
"""
from __future__ import annotations

import re
from typing import Any

from .sources.itindia import FORMS_PAGE, parse_faq_header, parse_forms_table, split_sections


def _iso(d) -> str | None:
    return d.date().isoformat() if hasattr(d, "date") else (d.isoformat() if d else None)


def load(repo) -> dict[str, Any]:
    table = repo.query("""SELECT c.document_id, v.original_content, d.last_seen_at FROM v_current_documents c
                          JOIN documents d ON d.id = c.document_id JOIN document_versions v ON v.id = c.version_id
                          WHERE c.source = 'incometaxindia_forms' AND c.url = %s""", (FORMS_PAGE,))
    docs = repo.query("""SELECT c.document_id, c.document_number, c.doc_category, d.url, d.last_seen_at,
                                left(v.clean_text, 3000) AS head
                         FROM v_current_documents c JOIN documents d ON d.id = c.document_id
                         JOIN document_versions v ON v.id = c.version_id
                         WHERE c.source = 'incometaxindia_forms' AND c.url <> %s""", (FORMS_PAGE,))
    faq_docs = repo.query("""SELECT c.document_id, c.title, d.url, c.publication_date FROM v_current_documents c
                             JOIN documents d ON d.id = c.document_id WHERE c.source = 'incometaxindia_faqs'
                             ORDER BY c.title""")
    rows = parse_forms_table(bytes(table[0]["original_content"])) if table and table[0]["original_content"] else []
    by_form: dict[str, dict] = {}
    for d in docs:
        m = re.match(r"Form No\. (\S+) (FAQs|guidance note)", d["document_number"] or "")
        if m:
            by_form.setdefault(m[1], {})["faq" if m[2] == "FAQs" else "note"] = d
    forms, smap = [], {}
    for r in rows:
        f = by_form.get(r["form_2026"], {})
        faq = f.get("faq")
        h = parse_faq_header(faq["head"]) if faq else {}
        item = {"form_2026": r["form_2026"], "form_1962": r["form_1962"], "description": r["description"],
                "section_1961": h.get("section_1961", ""), "section_2025": h.get("section_2025", ""),
                "rule_1962": h.get("rule_1962", ""), "rule_2026": h.get("rule_2026", ""),
                "faq_doc": faq["document_id"] if faq else None, "faq_url": r["faq_url"],
                "note_doc": f["note"]["document_id"] if f.get("note") else None, "note_url": r["note_url"]}
        forms.append(item)
        old, new = split_sections(item["section_1961"]), split_sections(item["section_2025"])
        if not old and not new:
            continue
        # One old and one new section: a pair. Several: the FAQ lists them without saying which goes with which
        # (Form 141 lists 194-IA, 194-IB, 194M, 194S and Sl. Nos. 2(i), 3(i), 6(ii), 8(vi) in different orders),
        # so they stay together as written.
        pairs = [(old[0], new[0])] if len(old) == 1 and len(new) == 1 else [
            (item["section_1961"] if old else "", item["section_2025"] if new else "")]
        for a, b in pairs:
            row = smap.setdefault((a, b), {
                "section_1961": a or None, "section_2025": b or None, "subject": r["description"], "forms": [],
                "source_url": r["faq_url"], "source_document_id": item["faq_doc"], "status": "official",
                "stated_in": "CBDT FAQ on the form", "last_checked": _iso(faq["last_seen_at"]) if faq else None})
            row["forms"].append(f"Form No. {r['form_2026']}" + (f" (was {r['form_1962']})" if r["form_1962"] else ""))
    section_map = sorted(smap.values(), key=lambda x: (_num(x["section_1961"]), x["section_1961"] or ""))
    return {"forms": forms, "section_map": section_map, "faqs": faq_docs,
            "table_doc": table[0]["document_id"] if table else None,
            "checked": _iso(table[0]["last_seen_at"]) if table else None}


def _num(s: str | None) -> tuple:
    m = re.match(r"(\d+)([A-Z]*)", s or "")
    return (int(m[1]), m[2]) if m else (10 ** 6, "")
