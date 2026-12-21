"""Companies Act and ROC filings (P4).

The yearly filings a company (and an LLP) makes with the Registrar of Companies: who files, the due date, the filing
fee and the additional fee for late filing. Every value is tied to the provision that states it and to the exact
words there; when the page is built the words are looked up in the official texts stored in the library (the
Companies Act, 2013, its Rules, and MCA notifications from the Gazette of India). Found: the value shows its source.
Not found: the value shows "unverified" and the provision to check. Nothing is filled from memory as verified.

mca.gov.in refuses automated access (HTTP 403), and the Gazette's search only covers recent years, so the Act and the
2014 Rules as first published are not collected automatically. Download them from mca.gov.in (Acts & Rules) and put
the PDFs in data/inbox: the values then verify against them on the next Sync.
"""
from __future__ import annotations

import re
from typing import Any

from .gstguide import _norm

ACT = ("title", r"^Companies Act,? 2013")
LLP_ACT = ("title", r"^Limited Liability Partnership Act,? 2008")
FEES = ("title", r"Companies \(?Registration Offices and Fees\)?")
AUDIT = ("title", r"Companies \(?Audit and Auditors\)?")
MGMT = ("title", r"Companies \(?Management and Administration\)?")
DIRS = ("title", r"Companies \(?Appointment and Qualification of Directors\)?")
DEPOSITS = ("title", r"Companies \(?Acceptance of Deposits\)?")
PAS = ("title", r"Companies \(?Prospectus and Allotment of Securities\)?")
SBO = ("title", r"Companies \(?Significant Beneficial Owners\)?")
CSR = ("title", r"Companies \(?Corporate Social Responsibility Policy\)?")
XBRL = ("title", r"Companies \(?Filing of Documents and Forms in Extensible Business Reporting Language")
MSME = ("title", r"Specified Companies \(?Furnishing of information about payment to micro and small enterprise")
INC = ("title", r"Companies \(?Incorporation\)?")
LLP_RULES = ("title", r"Limited Liability Partnership Rules")
ANY = ("any", "")          # any Companies Act text in the library (e.g. an amendment notification)
UNVERIFIED = None


def F(value: str, src: tuple[str, str] | None = None, quote: str | None = None, where: str = "") -> dict:
    return {"value": value, "src": src, "quote": quote, "where": where}


NORMAL_FEE = F("By nominal share capital: under ₹1 lakh ₹200; ₹1 lakh to under ₹5 lakh ₹300; ₹5 lakh to under ₹25 lakh "
               "₹400; ₹25 lakh to under ₹1 crore ₹500; ₹1 crore or more ₹600 (companies without share capital ₹200)",
               FEES, "less than 1,00,000", "Rule 12 and Annexure, Table of Fees")
ADDL_DAY = F("₹100 a day of delay", FEES, "100 per day", "Rule 12, Annexure; Section 403")
ADDL_MULT = F("A multiple of the normal fee by the length of delay: up to 30 days 2x; 30–60 days 4x; 60–90 days 6x; "
              "90–180 days 10x; over 180 days 12x", FEES, "Upto 30 days", "Rule 12, Annexure")

ROC_FORMS: list[dict[str, Any]] = [
    {"form": "AOC-4", "what": "Financial statements (balance sheet, profit and loss, auditor's and Board's reports)",
     "variants": "AOC-4 CFS for consolidated financial statements; AOC-4 XBRL for companies that must file in XBRL",
     "who": F("Every company", ACT, "shall be filed with the Registrar", "Section 137(1)"),
     "due": [F("Within 30 days of the annual general meeting", ACT,
               "within thirty days of the date of annual general meeting", "Section 137(1)"),
             F("One Person Company: within 180 days from the close of the financial year", ACT,
               "within a period of one hundred eighty days from the closure of the financial year",
               "Section 137(1), proviso")],
     "fee": NORMAL_FEE, "additional": ADDL_DAY},
    {"form": "AOC-4 XBRL", "what": "Financial statements in XBRL format",
     "who": F("Listed companies and their Indian subsidiaries; companies with paid-up capital of ₹5 crore or more or "
              "turnover of ₹100 crore or more; companies that must prepare Ind AS statements", XBRL,
              "paid up capital of five crore rupees or above", "Rule 3"),
     "due": [F("Same as AOC-4: within 30 days of the annual general meeting", ACT,
               "within thirty days of the date of annual general meeting", "Section 137(1)")],
     "fee": NORMAL_FEE, "additional": ADDL_DAY},
    {"form": "MGT-7 / MGT-7A", "what": "Annual return (MGT-7A for One Person Companies and small companies)",
     "who": F("Every company; MGT-7A for One Person Companies and small companies", MGMT,
              "Form No. MGT-7A", "Rule 11(1)"),
     "due": [F("Within 60 days of the annual general meeting (or of the date it should have been held)", ACT,
               "within sixty days from the date on which the annual general meeting is held", "Section 92(4)")],
     "fee": NORMAL_FEE, "additional": ADDL_DAY},
    {"form": "ADT-1", "what": "Notice of appointment of the auditor",
     "who": F("Every company appointing an auditor (by the company, not the auditor)", AUDIT,
              "the company shall file a notice of such appointment with the Registrar", "Rule 4(2)"),
     "due": [F("Within 15 days of the meeting in which the auditor is appointed", AUDIT,
               "within fifteen days of the meeting in which the auditor is appointed", "Rule 4(2); Section 139(1)")],
     "fee": NORMAL_FEE, "additional": ADDL_MULT},
    {"form": "DIR-3 KYC Web", "what": "KYC of every individual holding a Director Identification Number (DIN)",
     "variants": "Rule 12A substituted from 31 December 2025: the yearly DIR-3 KYC became a KYC every third financial year",
     "who": F("Every individual who holds a DIN as on 31 March of a financial year", DIRS,
              "Every individual who holds a Director Identification Number as on the 31st March of a financial year",
              "Rule 12A(1), as substituted by the Amendment Rules, 2025"),
     "due": [F("By 30 June after every third consecutive financial year", DIRS,
               "on or before the 30th June of the immediately following every third consecutive financial year",
               "Rule 12A(1), as substituted by the Amendment Rules, 2025"),
             F("Within 30 days of a change in personal mobile number, email address or residential address", DIRS,
               "within a period of thirty days of such change", "Rule 12A(2), as substituted by the Amendment Rules, 2025")],
     "fee": F("Nil when filed within the Rule 12A(1) timeline; ₹500 for each filing for a change under Rule 12A(2)", FEES,
              "500 (for every filing)", "Annexure, item VII, as substituted by the Amendment Rules, 2026"),
     "additional": F("A fee applies when filed late or to reactivate the DIN: the amount is not legible in the stored text of "
                     "the Amendment Rules, 2026; check the notification", UNVERIFIED, None,
                     "Annexure, item VII(ii), Companies (Registration Offices and Fees) Amendment Rules, 2026")},
    {"form": "DPT-3", "what": "Return of deposits, and of money received that is not a deposit",
     "who": F("Every company other than a Government company", DEPOSITS,
              "Every company to which these rules apply shall on or before the 30th day of June", "Rule 16"),
     "due": [F("On or before 30 June every year (figures as at 31 March)", DEPOSITS,
               "on or before the 30th day of June, of every year", "Rule 16")],
     "fee": NORMAL_FEE, "additional": ADDL_MULT},
    {"form": "MSME-1", "what": "Half-yearly return of amounts due to micro and small enterprises for more than 45 days",
     "who": F("Companies that owe micro or small enterprise suppliers for more than 45 days from acceptance of goods or "
              "services", MSME, "exceed forty five days", "Order, paragraph 2"),
     "due": [F("For April–September: by 31 October; for October–March: by 30 April", MSME,
               "by 31st October for the period from April to September", "Order, paragraph 2")],
     "fee": F("Nil", UNVERIFIED), "additional": F("Not prescribed; penalty under Section 405(4)", ACT, "405", "Section 405(4)")},
    {"form": "PAS-6", "what": "Reconciliation of share capital audit report (half-yearly)",
     "who": F("Unlisted public companies; private companies other than small companies (from the dates in Rule 9B)",
              PAS, "every unlisted public company", "Rules 9A and 9B"),
     "due": [F("Within 60 days from the end of each half-year (30 September and 31 March)", PAS,
               "within sixty days from the conclusion of each half year", "Rule 9A(8)")],
     "fee": NORMAL_FEE, "additional": ADDL_MULT},
    {"form": "BEN-2", "what": "Return of significant beneficial owners",
     "who": F("A company that receives a declaration in BEN-1 from a significant beneficial owner", SBO,
              "Form No. BEN-2", "Rule 5(1)"),
     "due": [F("Within 30 days of receiving the declaration in BEN-1", SBO,
               "within a period of thirty days from the date of receipt of declaration", "Rule 5(1)")],
     "fee": NORMAL_FEE, "additional": ADDL_MULT},
    {"form": "CSR-2", "what": "Report on corporate social responsibility",
     "who": F("Every company covered by Section 135(1) (net worth ₹500 crore, turnover ₹1,000 crore or net profit "
              "₹5 crore)", CSR, "Form CSR-2", "Rule 12(1B)"),
     "due": [F("As an addendum to AOC-4 / AOC-4 XBRL for the same financial year", CSR,
               "as an addendum to Form AOC-4", "Rule 12(1B)")],
     "fee": NORMAL_FEE, "additional": ADDL_DAY},
    {"form": "INC-20A", "what": "Declaration for commencement of business",
     "who": F("Companies with share capital incorporated on or after 2 November 2018", ACT,
              "commence any business or exercise any borrowing powers", "Section 10A(1)"),
     "due": [F("Within 180 days of incorporation", ACT, "within a period of one hundred and eighty days of the date "
               "of incorporation", "Section 10A(1)(a)")],
     "fee": NORMAL_FEE,
     "additional": F("Penalty of ₹50,000 on the company and ₹1,000 a day (up to ₹1 lakh) on each officer in default",
                     ACT, "fifty thousand rupees", "Section 10A(2)")},
    {"form": "LLP Form 11", "what": "Annual return of a limited liability partnership",
     "who": F("Every LLP", LLP_ACT, "annual return duly authenticated", "Section 35(1)"),
     "due": [F("Within 60 days of the end of the financial year (30 May)", LLP_RULES,
               "within sixty days of closure of its financial year", "Rule 25(1)")],
     "fee": F("By contribution: ₹50 to ₹200", LLP_RULES, "Form 11", "Annexure 'A'"),
     "additional": F("₹100 a day of delay", LLP_RULES, "100 per day", "Annexure 'A'")},
    {"form": "LLP Form 8", "what": "Statement of account and solvency of an LLP",
     "who": F("Every LLP", LLP_ACT, "Statement of Account and Solvency", "Section 34(2)"),
     "due": [F("Within 30 days from the end of six months of the financial year (30 October)", LLP_RULES,
               "within a period of thirty days from the end of six months of the financial year", "Rule 24(4)")],
     "fee": F("By contribution: ₹50 to ₹200", LLP_RULES, "Form 8", "Annexure 'A'"),
     "additional": F("₹100 a day of delay", LLP_RULES, "100 per day", "Annexure 'A'")},
]

# The V3 (new MCA21) forms and extension circulars: general circulars are published on mca.gov.in only (not in the
# Gazette), so they are listed from the library when present and otherwise shown as a gap.
V3_KEYWORDS = (r"V3|version 3|MCA21|extension of time|without (any )?additional fee|relaxation of additional fee|"
               r"following (e-?forms?|forms?) shall be substituted|following e-?form shall be substituted")


def _lookup(repo, src: tuple[str, str], quote: str | None, cache: dict) -> dict | None:
    key = (src, quote if src[0] == "any" else None)
    if key in cache:
        return cache[key]
    base = """SELECT c.document_id, c.document_number, c.title, c.url, c.publication_date, v.clean_text
              FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
              WHERE c.law_domain='company_law'"""
    if src[0] == "title":
        rows = repo.query(base + " AND c.title ~* %s ORDER BY c.publication_date NULLS LAST, c.document_id LIMIT 20",
                          (src[1],))
    else:
        rows = repo.query(base + " AND v.clean_text ILIKE %s ORDER BY c.publication_date DESC NULLS LAST LIMIT 5",
                          (f"%{quote or ''}%",)) if quote else []
    docs = [dict(r, text=_norm(r.pop("clean_text"))) for r in rows]
    cache[key] = docs
    return docs


def check(repo, fact: dict, cache: dict) -> dict:
    out = dict(fact)
    if not fact.get("src"):
        out["state"], out["why"] = "unverified", "Not yet tied to an official source in the library."
        return out
    docs = _lookup(repo, fact["src"], fact.get("quote"), cache)
    if not docs:
        names = {"any": "an MCA notification"}
        out["state"] = "unverified"
        out["why"] = f"Source not in the library: {names.get(fact['src'][0], fact['src'][1].strip('^').replace(chr(92), ''))}"
        return out
    q = _norm(fact.get("quote") or "")
    hit = next((d for d in docs if q and q in d["text"]), None)
    d = hit or docs[0]
    out["doc"] = {k: d[k] for k in ("document_id", "document_number", "title", "url", "publication_date")}
    if hit:
        out["state"] = "verified"
    else:
        out["state"], out["why"] = "unverified", "The quoted words were not found in the stored text."
    return out


def build(repo) -> list[dict]:
    cache: dict = {}
    out = []
    for r in ROC_FORMS:
        x = {k: r[k] for k in ("form", "what")}
        x["variants"] = r.get("variants", "")
        for k in ("who", "fee", "additional"):
            x[k] = check(repo, r[k], cache)
        x["due"] = [check(repo, f, cache) for f in r["due"]]
        out.append(x)
    return out


def v3_and_extensions(repo, since: str = "2025-04-01") -> list[dict]:
    return repo.query("""SELECT c.document_id, c.doc_type, c.document_number, c.title, c.publication_date, c.url
                         FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
                         WHERE c.law_domain='company_law' AND c.publication_date >= %s
                           AND (c.title ~* %s OR left(v.clean_text, 8000) ~* %s)
                         ORDER BY c.publication_date DESC, c.document_id DESC""", (since, V3_KEYWORDS, V3_KEYWORDS))


def notifications(repo, since: str = "2025-04-01") -> list[dict]:
    return repo.query("""SELECT c.document_id, c.doc_type, c.document_number, c.title, c.publication_date, c.url,
                                c.doc_category AS category
                         FROM v_current_documents c
                         WHERE c.law_domain='company_law' AND c.publication_date >= %s
                         ORDER BY c.publication_date DESC, c.document_id DESC""", (since,))


def rules_amended(repo, since: str = "2025-04-01") -> list[dict]:
    """MCA notifications since `since` that amend Rules (the Gazette's own subject line names them)."""
    return [r for r in notifications(repo, since) if re.search(r"\bRules\b|\bRule\b", r["title"] or "")
            and re.search(r"Amendment|Amend", r["title"] or "", re.I)]
