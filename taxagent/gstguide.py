"""GST returns guide and thresholds (P3).

Every due date, limit and amount is tied to an official document already in the library (the CGST Act, the CGST
Rules or a CBIC notification) and to the exact words that state it there. When the page is built the words are
looked up in the stored text: found, the fact shows its source; not found (the text changed or was never there),
the fact shows "unverified". Facts not yet tied to a source say so ("unverified") and are never filled from memory.

Amounts are those of the CGST Act and CBIC notifications; the State / UT GST Acts have their own.
"""
from __future__ import annotations

import re
from typing import Any

# source keys -> how to find the document in the library
ACT = ("title", "Central Goods and Services Tax Act, 2017")
RULES = ("title", "Central Goods and Services Tax Rules, 2017")


def N(num: str) -> tuple[str, str]:
    """A CBIC notification by number, e.g. N("83/2020-Central Tax")."""
    return ("number", num)


def F(value: str, src: tuple[str, str] | None = None, quote: str | None = None, where: str = "") -> dict:
    return {"value": value, "src": src, "quote": quote, "where": where}


UNVERIFIED = None

RETURNS: list[dict[str, Any]] = [
    {"form": "GSTR-1", "what": "Details of outward supplies",
     "who": F("Every registered person other than composition taxpayers, ISDs, non-residents and TDS/TCS deductors",
              RULES, "Every registered person, other than a person referred to in", "Rule 59(1)"),
     "frequency": F("Monthly; quarterly for those who opted for QRMP", RULES, "for the month or the quarter, as the case may be",
                    "Rule 59(1)"),
     "due": [F("11th of the following month (monthly filers)", N("83/2020-Central Tax"),
               "till the eleventh day of the month succeeding such tax period"),
             F("13th of the month after the quarter (QRMP)", N("83/2020-Central Tax"),
               "shall be extended till the thirteenth day of the month succeeding such tax period")],
     "late_fee": [F("₹100 a day, up to ₹5,000 (CGST Act)", ACT,
                    "one hundred rupees for every day during which such failure continues subject to a maximum amount of five thousand rupees",
                    "Section 47(1)"),
                  F("Reduced amounts by turnover (₹250 for nil returns under CGST)", N("20/2021-Central Tax"),
                    "Registered persons who have nil outward supplies in the tax period Two hundred and fifty rupees")]},
    {"form": "IFF", "what": "Invoice Furnishing Facility: B2B invoices in the first two months of a quarter (QRMP only)",
     "who": F("QRMP taxpayers who choose to report B2B invoices monthly", RULES,
              "may furnish the details of such outward supplies", "Rule 59(2)"),
     "frequency": F("Months 1 and 2 of the quarter (optional)"),
     "due": [F("13th of the following month", UNVERIFIED)],
     "late_fee": [F("None for IFF itself", UNVERIFIED)]},
    {"form": "GSTR-1A", "what": "Amendment of GSTR-1 for the same tax period, before GSTR-3B is filed",
     "who": F("A taxpayer who filed GSTR-1 and wants to add or correct details", N("12/2024-Central Tax"),
              "as amended in FORM GSTR-1A if any"),
     "frequency": F("Optional, per tax period"),
     "due": [F("After filing GSTR-1 and before filing GSTR-3B of the same period", UNVERIFIED)],
     "late_fee": [F("Not applicable", UNVERIFIED)]},
    {"form": "GSTR-3B", "what": "Summary return and payment of tax",
     "who": F("Every registered person other than composition taxpayers, ISDs, non-residents and TDS/TCS deductors",
              N("82/2020-Central Tax"), "shall furnish a return in FORM GSTR-3B", "Rule 61(1) as substituted"),
     "frequency": F("Monthly; quarterly for QRMP"),
     "due": [F("20th of the following month (monthly filers)", N("82/2020-Central Tax"),
               "on or before the twentieth day of the month succeeding such tax period"),
             F("22nd of the month after the quarter (QRMP, Category 1 States/UTs)", N("82/2020-Central Tax"),
               "twenty-second day of the month succeeding such quarter"),
             F("24th of the month after the quarter (QRMP, Category 2 States/UTs)", N("82/2020-Central Tax"),
               "twenty-fourth day of the month succeeding such quarter")],
     "late_fee": [F("₹100 a day, up to ₹5,000 (CGST Act)", ACT,
                    "one hundred rupees for every day during which such failure continues subject to a maximum amount of five thousand rupees",
                    "Section 47(1)"),
                  F("Reduced amounts by turnover", N("19/2021-Central Tax"), "late fee under section 47 of the said Act")]},
    {"form": "GSTR-9", "what": "Annual return",
     "who": F("Every registered person other than ISDs, TDS/TCS deductors, casual and non-resident taxable persons; "
              "optional for turnover up to ₹2 crore", N("15/2025-Central Tax"),
              "aggregate turnover in any financial year is up to two crore rupees"),
     "frequency": F("Yearly"),
     "due": [F("31 December after the end of the financial year", ACT,
               "on or before the thirty-first day of December following the end of such financial year", "Section 44")],
     "late_fee": [F("₹100 a day, up to 0.25% of turnover in the State/UT (CGST Act)", ACT,
                    "subject to a maximum of an amount calculated at a quarter per cent. of his turnover in the State or Union territory",
                    "Section 47(2)")]},
    {"form": "GSTR-9C", "what": "Self-certified reconciliation statement",
     "who": F("Registered persons with aggregate turnover above ₹5 crore in the year", RULES,
              "whose aggregate turnover during a financial year exceeds five crore rupees", "Rule 80(3)"),
     "frequency": F("Yearly, with GSTR-9"),
     "due": [F("31 December after the end of the financial year", RULES,
               "along with the annual return referred to in sub-rule (1), on or before the thirty-first day of December",
               "Rule 80(3)")],
     "late_fee": [F("Charged with GSTR-9 under section 47(2)", ACT, "quarter per cent", "Section 47(2)")]},
    {"form": "CMP-08", "what": "Statement for payment of self-assessed tax (composition)",
     "who": F("Composition taxpayers (section 10)", RULES, "furnish [a statement in", "Rule 62"),
     "frequency": F("Quarterly"),
     "due": [F("18th of the month after the quarter", UNVERIFIED)],
     "late_fee": [F("See section 47(1)", ACT, "one hundred rupees for every day", "Section 47(1)")]},
    {"form": "GSTR-4", "what": "Annual return of composition taxpayers",
     "who": F("Composition taxpayers (section 10)", RULES, "furnish a return in FORM GSTR-4", "Rule 62"),
     "frequency": F("Yearly"),
     "due": [F("30 April after the end of the financial year", RULES, "thirtieth day of April following the end of the financial year",
               "Rule 62")],
     "late_fee": [F("See section 47(1)", ACT, "one hundred rupees for every day", "Section 47(1)")]},
    {"form": "GSTR-5", "what": "Return of a non-resident taxable person",
     "who": F("Registered non-resident taxable persons", ACT, "Every registered non-resident taxable person shall", "Section 39(5)"),
     "frequency": F("Monthly"),
     "due": [F("Within 13 days after the month ends, or 7 days after registration ends, whichever is earlier", ACT,
               "within [thirteen] days after the end of a calendar month or within seven days after the last day of the period of registration",
               "Section 39(5)")],
     "late_fee": [F("See section 47(1)", ACT, "one hundred rupees for every day", "Section 47(1)")]},
    {"form": "GSTR-6", "what": "Return of an Input Service Distributor",
     "who": F("Input Service Distributors", ACT, "Every taxable person registered as an Input Service Distributor shall", "Section 39(4)"),
     "frequency": F("Monthly"),
     "due": [F("Within 13 days after the month ends", ACT, "a return, electronically, within thirteen days after the end of such month",
               "Section 39(4)")],
     "late_fee": [F("See section 47(1)", ACT, "one hundred rupees for every day", "Section 47(1)")]},
    {"form": "GSTR-7", "what": "Return for tax deducted at source (section 51)",
     "who": F("Persons required to deduct TDS under section 51", ACT, "Every registered person required to deduct tax at source under the provisions of", "Section 39(3)"),
     "frequency": F("Monthly"),
     "due": [F("Within 10 days after the month ends", ACT, "for the month in which such deductions have been made within ten days after the end of such month", "Section 39(3)")],
     "late_fee": [F("See section 47(1)", ACT, "one hundred rupees for every day", "Section 47(1)")]},
    {"form": "GSTR-8", "what": "Statement of tax collected at source by e-commerce operators (section 52)",
     "who": F("E-commerce operators who collect TCS", ACT, "the amount collected under sub-section (1) during a month", "Section 52(4)"),
     "frequency": F("Monthly"),
     "due": [F("Within 10 days after the month ends", ACT, "during a month, in such form and manner , within ten days after the end of such month",
               "Section 52(4)")],
     "late_fee": [F("See section 47(1)", ACT, "one hundred rupees for every day", "Section 47(1)")]},
    {"form": "ITC-04", "what": "Goods sent to and received from job workers",
     "who": F("Principals who send goods to job workers", RULES, "shall be included in FORM GST ITC-04", "Rule 45(3)"),
     "frequency": F("Half-yearly or yearly, by turnover", UNVERIFIED),
     "due": [F("25th of the month after the period", RULES, "on or before the twenty-fifth day of the month succeeding", "Rule 45(3)")],
     "late_fee": [F("Not specified in the sources checked", UNVERIFIED)]},
]

THRESHOLDS: list[dict[str, Any]] = [
    {"topic": "Registration", "fact": F("Aggregate turnover above ₹20 lakh (₹10 lakh in special category States)", ACT,
                                        "from ten lakh rupees to such amount, not exceeding twenty lakh rupees", "Section 22(1)")},
    {"topic": "Registration (goods only)", "fact": F("Exempt up to ₹40 lakh for suppliers of goods only (with exceptions)",
                                                     N("10/2019-Central Tax"),
                                                     "whose aggregate turnover in the financial year does not exceed forty lakh rupees")},
    {"topic": "Composition (goods)", "fact": F("Turnover up to ₹1.5 crore in the preceding year", N("14/2019-Central Tax"),
                                               "did not exceed one crore and fifty lakh rupees")},
    {"topic": "Composition (services, section 10(2A))", "fact": F("Turnover up to ₹50 lakh in the preceding year", ACT,
                                                                   "did not exceed fifty lakh rupees", "Section 10(2A)")},
    {"topic": "QRMP scheme", "fact": F("Aggregate turnover up to ₹5 crore in the preceding year", N("84/2020-Central Tax"),
                                       "having an aggregate turnover of up to five crore rupees in the preceding financial year")},
    {"topic": "E-invoice", "fact": F("Aggregate turnover above ₹5 crore in any year from 2017-18 (from 1 August 2023)",
                                     N("10/2023-Central Tax"), "the words \"five crore rupees\" shall be substituted")},
    {"topic": "E-way bill", "fact": F("Consignment value above ₹50,000", RULES,
                                      "consignment value of goods carried in the conveyance is more than fifty thousand rupees",
                                      "Rule 138")},
    {"topic": "GSTR-9 optional", "fact": F("Annual return not required for turnover up to ₹2 crore (FY 2024-25 onwards)",
                                           N("15/2025-Central Tax"),
                                           "aggregate turnover in any financial year is up to two crore rupees")},
    {"topic": "GSTR-9C", "fact": F("Required above ₹5 crore aggregate turnover", RULES,
                                   "whose aggregate turnover during a financial year exceeds five crore rupees", "Rule 80(3)")},
]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("‖", '"').replace("―", '"').replace("“", '"').replace("”", '"')).lower()


def _lookup(repo, src: tuple[str, str], cache: dict) -> dict | None:
    if src in cache:
        return cache[src]
    kind, val = src
    if kind == "title":
        rows = repo.query("""SELECT c.document_id, c.document_number, c.title, c.url, c.publication_date, v.clean_text
                             FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
                             WHERE c.law_domain='gst' AND c.title = %s ORDER BY c.document_id LIMIT 1""", (val,))
    else:
        a, b = val.split("/", 1)
        rows = repo.query("""SELECT c.document_id, c.document_number, c.title, c.url, c.publication_date, v.clean_text
                             FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
                             WHERE c.law_domain='gst' AND c.doc_type='notification'
                               AND c.document_number ~* %s ORDER BY c.document_id LIMIT 1""",
                          (rf"(^|[^0-9])0?{int(a)}/{re.escape(b)}$",))
    doc = dict(rows[0], text=_norm(rows[0].pop("clean_text"))) if rows else None
    cache[src] = doc
    return doc


def check(repo, fact: dict, cache: dict) -> dict:
    """The fact with its source and state: verified (words found), unverified (no source or words not found)."""
    out = dict(fact)
    if not fact.get("src"):
        out["state"], out["why"] = "unverified", "Not yet tied to an official source in the library."
        return out
    doc = _lookup(repo, fact["src"], cache)
    if not doc:
        out["state"], out["why"] = "unverified", f"Source not in the library: {fact['src'][1]}"
        return out
    out["doc"] = {k: doc[k] for k in ("document_id", "document_number", "title", "url", "publication_date")}
    if fact.get("quote") and _norm(fact["quote"]) in doc["text"]:
        out["state"] = "verified"
    else:
        out["state"], out["why"] = "unverified", "The quoted words were not found in the stored text."
    return out


def build(repo) -> dict[str, Any]:
    cache: dict = {}
    rets = []
    for r in RETURNS:
        x = {"form": r["form"], "what": r["what"]}
        for k in ("who", "frequency"):
            x[k] = check(repo, r[k], cache)
        for k in ("due", "late_fee"):
            x[k] = [check(repo, f, cache) for f in r[k]]
        rets.append(x)
    return {"returns": rets, "thresholds": [{"topic": t["topic"], "fact": check(repo, t["fact"], cache)} for t in THRESHOLDS]}


def latest_changes(repo, form: str, limit: int = 3) -> list[dict]:
    """Most recent notifications, circulars and GSTN advisories that name the form."""
    pat = rf"\m{re.escape(form)}\M" if form != "IFF" else r"Invoice Furnishing Facility|\mIFF\M"
    return repo.query("""SELECT c.document_id, c.doc_type, c.document_number, c.title, c.publication_date
                         FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
                         WHERE c.law_domain='gst' AND c.doc_type IN ('notification','circular','advisory')
                           AND c.publication_date IS NOT NULL
                           AND (c.title ~* %s OR left(v.clean_text, 20000) ~* %s)
                         ORDER BY c.publication_date DESC, c.document_id DESC LIMIT %s""", (pat, pat, limit))
