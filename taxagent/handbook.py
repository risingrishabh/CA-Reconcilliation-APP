"""Filing guide: what a CA needs to file income tax returns for one assessment year, in short cards.

The content is written by hand, kept short, and grouped by taxpayer type. The figures are not trusted blindly:
each card lists the terms that must appear in the official portal pages it summarises (collected by the
`incometax_portal_guides` / `incometax_portal_itr` sources). The page shows which ones the current official text
still contains, so a change on the portal shows up as "verify" instead of silently going stale. Figures the
portal pages do not state are listed under `unverified` and shown as "check in the Act".
"""
from __future__ import annotations

import re

AY = "2026-27"
FY = "2025-26"
LAW_NOTE = ("Returns for AY 2026-27 (FY 2025-26) are filed under the Income-tax Act, 1961 with ITR-1 to ITR-7. "
            "From tax year 2026-27 (returns due in 2027) the Income-tax Act, 2025 and Income-tax Rules, 2026 apply.")

INDIVIDUAL_GUIDES = ["Salaried Employees", "Business / Profession", "Senior / Super Senior Citizen", "Non Resident",
                     "Hindu Undivided Family (HUF)"]

# Each card: groups (taxpayer filter keys, "all" = every tab), title, applies (one line), table (headers, rows),
# points (at most 4), forms [(form, what, when)], itrs, sources (portal guide categories / ITR names the figures
# are checked against), checks (terms that must appear there), unverified (stated from the Act, not the portal).
CARDS: list[dict] = [
    dict(groups=["individual_huf"], title="New or old tax regime",
         applies="Individuals, HUFs (and AOP / BOI / AJP). The new regime applies unless the taxpayer opts out.",
         table=(["", "New regime (default, s. 115BAC)", "Old regime (opt out)"], [
             ["No tax up to", "Rs 4,00,000", "Rs 2,50,000 (Rs 3 lakh at 60+, Rs 5 lakh at 80+)"],
             ["Rebate u/s 87A (residents)", "Up to Rs 60,000: no tax if taxable income is up to Rs 12 lakh",
              "Up to Rs 12,500: no tax if taxable income is up to Rs 5 lakh"],
             ["Highest surcharge", "25%", "37%"],
             ["Deductions (80C, 80D, HRA, home-loan interest)", "Mostly not allowed (80CCD(2) is)", "Allowed"],
             ["How to choose", "Nothing to file",
              "No business income: tick it in the ITR each year. Business income: Form 10-IEA by the due date"]]),
         points=["Business taxpayers who leave the new regime can come back to it only once in a lifetime.",
                 "Work out the tax both ways before filing: the new regime is not always cheaper.",
                 "Cess of 4% is added to tax plus surcharge under both regimes."],
         forms=[("Form 10-IEA", "Opt out of the new regime (business / profession income)", "On or before the ITR due date")],
         itrs=["ITR-1", "ITR-2", "ITR-3", "ITR-4"], sources=INDIVIDUAL_GUIDES,
         checks=["115BAC", "4,00,000", "2,50,000", "60,000", "12,00,000", "12,500", "5,00,000", "37%", "10-IEA",
                 "80CCD(2)", "4%"]),
    dict(groups=["individual_huf"], title="Slab rates under the new regime",
         applies="Individuals of any age, HUFs, AOP / BOI / AJP, for AY 2026-27.",
         table=(["Taxable income", "Tax"], [
             ["Up to Rs 4 lakh", "Nil"], ["Rs 4 - 8 lakh", "5%"], ["Rs 8 - 12 lakh", "10%"], ["Rs 12 - 16 lakh", "15%"],
             ["Rs 16 - 20 lakh", "20%"], ["Rs 20 - 24 lakh", "25%"], ["Above Rs 24 lakh", "30%"]]),
         points=["Old regime: 5% from Rs 2.5 lakh to Rs 5 lakh, 20% up to Rs 10 lakh, 30% above.",
                 "Surcharge: 10% above Rs 50 lakh, 15% above Rs 1 crore, 25% above Rs 2 crore (old regime: "
                 "37% above Rs 5 crore)."],
         forms=[], itrs=[], sources=INDIVIDUAL_GUIDES,
         checks=["8,00,000", "16,00,000", "20,00,000", "24,00,000", "10,00,000", "50 lakhs", "1 Crore"]),
    dict(groups=["individual_huf"], title="Which return to file",
         applies="Individuals and HUFs.",
         table=(["Return", "Use it when"], [
             ["ITR-1 (Sahaj)", "Resident individual, total income up to Rs 50 lakh: salary, up to two house properties, "
                               "interest and other sources, LTCG u/s 112A up to Rs 1.25 lakh"],
             ["ITR-2", "No business or profession income, but not eligible for ITR-1"],
             ["ITR-3", "Income from business or profession (books of account)"],
             ["ITR-4 (Sugam)", "Resident individual / HUF / firm (not LLP) with presumptive income (44AD / 44ADA / 44AE), "
                               "total income up to Rs 50 lakh"]]),
         points=["ITR-1 and ITR-4 are not allowed for a director, anyone holding unlisted shares, anyone with foreign "
                 "assets or income, or anyone with losses brought forward or to carry forward."],
         forms=[("Form 16 / 16A", "TDS certificates from employer / deductors", "Collect before filing"),
                ("Form 67", "Foreign tax credit", "On or before the ITR due date")],
         itrs=["ITR-1", "ITR-2", "ITR-3", "ITR-4"], sources=INDIVIDUAL_GUIDES,
         checks=["50 lakh", "1,25,000", "Director", "unlisted equity shares", "Form 67"]),
    dict(groups=["individual_huf", "non_company"], title="Presumptive income (no full books)",
         applies="Resident individuals, HUFs and firms (not LLPs). Filed in ITR-4, or ITR-3 / ITR-5.",
         table=(["Section", "Who", "Income to declare"], [
             ["44AD", "Small business, turnover up to Rs 2 crore (Rs 3 crore if cash receipts are 5% or less)",
              "8% of turnover; 6% of digital receipts"],
             ["44ADA", "Professionals (doctors, lawyers, CAs, engineers...), receipts up to Rs 50 lakh "
                       "(Rs 75 lakh if cash receipts are 5% or less)", "50% of receipts"],
             ["44AE", "Goods carriage owners (up to 10 vehicles)",
              "Rs 1,000 per tonne per month (heavy vehicles); Rs 7,500 per vehicle per month (others)"]]),
         points=["Declaring less than these rates needs books of account and a tax audit."],
         forms=[], itrs=["ITR-4", "ITR-3"], sources=["Business / Profession", "Firm / LLP"],
         checks=["44AD", "44ADA", "44AE"],
         unverified=["The rates and turnover limits (the portal pages name the sections only)"]),
    dict(groups=["company"], title="Domestic company: choose the regime",
         applies="Indian companies, filed in ITR-6 (ITR-7 for section 11 / 139(4A)-(4D) cases).",
         table=(["Regime", "Rate", "Surcharge", "MAT", "Form"], [
             ["Normal, turnover up to Rs 400 crore", "25%", "7% above Rs 1 cr, 12% above Rs 10 cr", "Applies", "-"],
             ["Normal, other companies", "30%", "7% / 12%", "Applies", "-"],
             ["Section 115BA (older manufacturing)", "25%", "7% / 12%", "Applies", "10-IB"],
             ["Section 115BAA", "22%", "Flat 10%", "Exempt", "10-IC"],
             ["Section 115BAB (new manufacturing)", "15% business, 22% other", "Flat 10%", "Exempt", "10-ID"]]),
         points=["115BAA / 115BAB give up most deductions (80JJAA and 80M stay) and cannot be withdrawn.",
                 "MAT: 15% of book profit when normal tax is lower (report in Form 29B).",
                 "Check unused MAT credit and deductions before moving to 115BAA.",
                 "Cess of 4% on tax plus surcharge."],
         forms=[("Form 3CA / 3CB - 3CD", "Tax audit report u/s 44AB", "One month before the ITR due date"),
                ("Form 29B", "MAT report u/s 115JB", "One month before the ITR due date"),
                ("Form 3CEB", "Transfer pricing report u/s 92E", "One month before the ITR due date"),
                ("Form 10-IC / 10-ID", "Opt for 115BAA / 115BAB", "On or before the ITR due date")],
         itrs=["ITR-6", "ITR-7"], sources=["Domestic Company"],
         checks=["400 crores", "115BA", "115BAA", "22%", "115BAB", "10-IB", "10-IC", "10-ID", "7%", "12%", "10%",
                 "80JJAA", "80M", "29B", "3CEB", "3CA-3CD"]),
    dict(groups=["company"], title="Foreign company",
         applies="Companies that are not domestic companies, filed in ITR-6.",
         table=(["Item", "Rule"], [
             ["Tax rate", "35% (50% on royalty / technical fees under agreements of 1961-1976)"],
             ["Surcharge", "2% above Rs 1 crore, 5% above Rs 10 crore; cess 4%"],
             ["MAT", "15% of book profit, unless Explanation 4 to s. 115JB applies"]]),
         points=["A lower tax-treaty (DTAA) rate can apply, with a tax residency certificate."],
         forms=[("Form 3CEB", "Transfer pricing report", "One month before the ITR due date")],
         itrs=["ITR-6"], sources=["Foreign Company"], checks=["35%", "50%", "2%", "5%", "Explanation 4"],
         unverified=["The tax-treaty (DTAA) point"]),
    dict(groups=["non_company"], title="Partnership firm / LLP",
         applies="Firms and LLPs, filed in ITR-5 (a resident firm on presumptive income may use ITR-4).",
         table=(["Item", "Rule"], [
             ["Tax rate", "Flat 30%"], ["Surcharge", "12% above Rs 1 crore; cess 4%"],
             ["AMT (s. 115JC)", "18.5% of adjusted total income when normal tax is lower"]]),
         points=["AMT matters mainly when profit-linked deductions are claimed."],
         forms=[("Form 3CA / 3CB - 3CD", "Tax audit report u/s 44AB", "One month before the ITR due date")],
         itrs=["ITR-5", "ITR-4"], sources=["Firm / LLP"], checks=["30%", "12%", "18.5%", "115JC", "3CA-3CD"]),
    dict(groups=["non_company"], title="AOP / BOI, co-operatives and trusts",
         applies="Filed in ITR-5, or ITR-7 for trusts and institutions claiming exemption.",
         table=(["Entity", "Rule", "Form"], [
             ["AOP / BOI / AJP", "Same slabs as individuals; new regime by default", "10-IEA to opt out (business)"],
             ["Co-operative society, s. 115BAD", "22% + 10% surcharge, no AMT", "10-IF"],
             ["New manufacturing co-operative, s. 115BAE", "15%", "10-IFA"],
             ["Charitable / religious trust (s. 11, 12, 12AB, 10(23C))", "Exempt if 85% of income is applied to its objects",
              "Audit report 10B / 10BB"]]),
         points=["Trusts that are not exempt are taxed as an AOP."],
         forms=[("Form 10B / 10BB", "Audit report of trusts and institutions", "One month before the ITR due date")],
         itrs=["ITR-5", "ITR-7"], sources=["AOP / BOI / Trust / AJP"],
         checks=["10-IEA", "115BAE", "15%", "10-IFA", "85%", "10B"],
         unverified=["Section 115BAD and Form 10-IF (not on the portal's AOP page)"]),
    dict(groups=["all"], title="Special rates (all taxpayers)",
         applies="Taxed at these rates instead of slab rates.",
         table=(["Income", "Section", "Rate"], [
             ["Short-term gains on listed equity / equity funds", "111A", "20%"],
             ["Long-term gains on listed equity / equity funds", "112A", "12.5% above Rs 1.25 lakh"],
             ["Other long-term capital gains", "112", "12.5%"],
             ["Crypto / virtual digital assets", "115BBH", "30%, no deduction except cost, no set-off of losses"]]),
         points=["Surcharge on gains u/s 111A, 112, 112A and on dividends is capped at 15%."],
         forms=[], itrs=[], sources=INDIVIDUAL_GUIDES, checks=["111A", "112A", "1,25,000", "15%"],
         unverified=["The rates in this table and section 115BBH (the portal pages state the 15% cap only)"]),
    dict(groups=["all"], title="Filing steps",
         applies="The order of work for every return.",
         table=(["Step", "What to do"], [
             ["1. Reconcile", "Download AIS, TIS and Form 26AS; match TDS / TCS and reported income before computing."],
             ["2. Compare", "Compute tax under each option: new vs old regime, or normal + MAT vs 115BAA."],
             ["3. Forms first", "Regime forms (10-IEA / 10-IC / 10-ID) and audit reports (3CD, 29B, 3CEB, 10B) "
                                "before the ITR; audit reports one month before its due date."],
             ["4. Validate and file", "Prepare in the latest utility (check its version date), clear the "
                                      "validation rules, upload the JSON and e-verify within 30 days."]]),
         points=["Validation rules: Category A stops the upload; Category B uploads but brings a defect notice "
                 "u/s 139(9); Category D means a claim is dropped unless its form is filed (e.g. Form 10E for 89(1)).",
                 "Due dates u/s 139(1): 31 July (no audit), 31 October (audit), 30 November (transfer pricing).",
                 "Missed income can be added later by an updated return (ITR-U) within 48 months, with extra tax."],
         forms=[], itrs=[], sources=[*INDIVIDUAL_GUIDES, "Domestic Company", "ITR-1"],
         checks=["AIS", "26AS", "139(9)", "Category A", "Category B", "Category D", "10E"],
         unverified=["Due dates, the 30-day e-verification and ITR-U (not stated on the collected portal pages)"]),
]


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", (s or "").replace("₹", "")).lower()


def check(card: dict, texts: list[str]) -> tuple[list[str], list[str]]:
    """(found, missing) check terms of a card in the official texts it summarises."""
    hay = _norm(" ".join(texts))
    found = [t for t in card["checks"] if _norm(t) in hay]
    return found, [t for t in card["checks"] if t not in found]


def cards_for(group: str | None) -> list[dict]:
    return [c for c in CARDS if not group or group in c["groups"] or "all" in c["groups"]]


# ------------------------------------------------------------------ worked example (P7)
# Domestic company, AY 2026-27: normal regime (with MAT) against section 115BAA, on set figures. Every rate used is
# copied from the official portal page "Domestic Company" (incometax.gov.in, return-applicable); the example is only
# shown while each quoted phrase is still on the stored copy of that page.
EXAMPLE_RATES = {   # rate: phrase that must appear on the official page
    "normal": (0.25, "Total Turnover or Gross Receipts during the previous year 2020-21 does not exceed ₹ 400 crores 25%"),
    "baa": (0.22, "If opted for Section 115BAA of the Income Tax Act, 1961 22%"),
    "sur_normal": (0.07, "7% - Taxable income above ₹ 1 crore"),
    "sur_baa": (0.10, "10% - If Company opting for taxability u/s 115BAA"),
    "cess": (0.04, "Health and Education cess @ 4%"),
    "mat": (0.15, "Minimum Alternate Tax (MAT) at 15% of book profit"),
}
EXAMPLE = dict(total_income=5_00_00_000, book_profit=9_00_00_000)


def _inr(n: float) -> str:
    """Indian digit grouping: 13910000 -> 1,39,10,000."""
    s = f"{round(n):d}"
    head, tail = s[:-3], s[-3:]
    while len(head) > 2:
        tail, head = f"{head[-2:]},{tail}", head[:-2]
    return f"Rs {head + ',' if head else ''}{tail}"


def company_example(page_text: str) -> dict | None:
    """The worked example, or None when any quoted rate phrase is no longer on the official page."""
    hay = _norm(page_text)
    missing = [p for _, p in EXAMPLE_RATES.values() if _norm(p) not in hay]
    if missing:
        return {"missing": missing}
    r = {k: v[0] for k, v in EXAMPLE_RATES.items()}
    ti, bp = EXAMPLE["total_income"], EXAMPLE["book_profit"]

    def tax(base: float, rate: float, sur: float) -> list[float]:
        t = base * rate
        s = t * sur
        c = (t + s) * r["cess"]
        return [t, s, c, t + s + c]

    normal = tax(ti, r["normal"], r["sur_normal"])
    mat = tax(bp, r["mat"], r["sur_normal"])
    baa = tax(ti, r["baa"], r["sur_baa"])
    mat_applies = normal[0] < mat[0]                 # normal tax below 15% of book profit
    payable_normal = mat if mat_applies else normal
    rows = [
        ["Tax on income", f"25% of {_inr(ti)} = {_inr(normal[0])}", f"15% of {_inr(bp)} = {_inr(mat[0])}", f"22% of {_inr(ti)} = {_inr(baa[0])}"],
        ["Surcharge", f"7% = {_inr(normal[1])}", f"7% = {_inr(mat[1])}", f"10% = {_inr(baa[1])}"],
        ["Health and education cess 4%", _inr(normal[2]), _inr(mat[2]), _inr(baa[2])],
        ["Total", _inr(normal[3]), _inr(mat[3]), _inr(baa[3])],
    ]
    return {"rows": rows, "heads": ["", "Normal regime", "MAT (section 115JB)", "Section 115BAA"],
            "facts": [f"Domestic company, turnover in PY 2020-21 not above Rs 400 crore, total income {_inr(ti)} "
                      f"(the same under both regimes: no deductions that 115BAA would take away), book profit {_inr(bp)}."],
            "result": (f"Normal regime: normal tax {_inr(normal[0])} is less than 15% of book profit ({_inr(mat[0])}), so MAT is "
                       f"payable: {_inr(payable_normal[3])}." if mat_applies else
                       f"Normal regime: normal tax is not below 15% of book profit, so normal tax is payable: {_inr(normal[3])}.")
                      + f" Section 115BAA: {_inr(baa[3])}, and MAT does not apply. Difference: {_inr(payable_normal[3] - baa[3])} "
                        f"in favour of {'115BAA' if baa[3] < payable_normal[3] else 'the normal regime'} for this year.",
            "caveats": ["One year only. Not shown: MAT credit, marginal relief and the deductions given up under 115BAA: "
                        "work these out from the Act before advising a switch.",
                        "The 115BAA option and Form 10-IC are covered in the card above."],
            "phrases": [p for _, p in EXAMPLE_RATES.values()]}
