"""TDS and TCS (P2): forms of the 2026 Rules with the due dates their CBDT FAQs state, CBDT's deductor and collector
pages shown section by section, the TDS / TCS filter and the tds-tcs law key on records."""
from taxagent import tds, verify
from taxagent.ai.llm import LLMClient
from taxagent.pipeline import Pipeline
from taxagent.sources.itindia import FORMS_PAGE, SITE, IncomeTaxIndiaSource, parse_faq_header, parse_panels

from .test_itindia import G
from .test_web import DictFetcher, _get, _make_pdf


def _panel(title, html):
    return f'<li class="group-item link-type">{title}</li><div class="d-none main-content">{html}</div>'


DEDUCTOR = ("<html><body><ul class='group-list'>"
            + _panel("Due date for deposit of TDS to the credit of Central Government",
                     "<table><tr><td>a) Where the amount is credited or paid in the month of March</td>"
                     "<td>On or before 30th day of April</td></tr></table>")
            + _panel("Consequences if default is made in payment of TDS",
                     "<p>at one and one-half per cent for every month or part of a month</p>"
                     "<script>alert(1)</script><a href='javascript:x()'>viewer</a>")
            + _panel("Meaning of TAN", "<p>TAN is a 10-digit number.</p>")
            + "</ul></body></html>").encode()
COLLECTOR = ("<html><body><ul class='group-list'>"
             + _panel("Category-1", "<table><tr><td>Scrap</td><td>1</td></tr></table>")
             + "</ul></body></html>").encode()


def _forms_page() -> bytes:
    rows = [("140", "26Q.", "Quarterly statement of deduction of tax under section 397(3)(b)", "form-140-faqs"),
            ("141", "26QB, 26QC, 26QD, 26QE", "Challan-cum-statement of deduction of tax under section 393(1)", "form-141-faqs"),
            ("1", "3BB", "Monthly statement by a stock exchange", "form-1-faqs")]
    trs = "".join(f"<tr><td>{a}</td><td>{b}</td><td>{c}</td><td><a href='/documents/d/guest/{d}'>click here</a></td><td></td></tr>"
                  for a, b, c, d in rows)
    return (f"<html><body><table><tr><th>Form No. (IT Rules 2026)</th><th>Form No. (IT Rules 1962)</th>"
            f"<th>Description</th><th>FAQ's</th><th>Guidance Notes</th></tr>{trs}</table></body></html>").encode()


def routes():
    return {
        FORMS_PAGE: _forms_page(),
        f"{G}/form-140-faqs": _make_pdf([
            "Form No. 140 - Frequently Asked Questions (synthetic)",
            "Name of form as per I.T. Rules, 1962 26Q Name of form as per I.T. Rules, 2026 140",
            "Corresponding section of I.T. Act, 1961 200(3) Corresponding section of I.T. Act, 2025 397(3)(b)",
            "1. What is Form No. 140? Ans: A quarterly statement of tax deducted other than on salary.",
            "4. What is the time limit for filing Form No. 140? Ans: Form No. 140 is to be filed quarterly: Q1 Apr - Jun",
            "31st July of the Financial Year.",
            "5. Who files it? Ans: Every deductor."]),
        # labels with "Income Tax" and the new year lost from the text layer, sections listed in different orders
        f"{G}/form-141-faqs": _make_pdf([
            "Form No. 141 - Frequently Asked Questions (synthetic)",
            "Name of form as per Income Tax Rules, 1962 26QB. 26QC, 26QD & 26QE Name of form as per Income Tax Rules,",
            "Corresponding Section of Income Tax Act, 1961 194-IA, 194-IB, 194M & 194S Corresponding section of Income",
            "Tax Act, 393(1) [Table: Sl. Nos. 2(i), 3(i), 6(ii) & 8(vi)] Corresponding Rule of Income Tax Rules, 1962",
            "30 & 31A Corresponding Rule of Income Tax Rules, 218 & 219",
            "1. What is Form No. 141? Ans: A single unified challan-cum-statement for these payments.",
            "16. What is the due date for filing Form No. 141? Ans: The due date is within 30 days from the end of the",
            "month in which tax is deducted."]),
        f"{G}/form-1-faqs": _make_pdf(["Form No. 1 - FAQs (synthetic)", "1. What is Form No. 1? Ans: A statement.",
                                       "It is furnished by a stock exchange each month on the portal of the department."]),
        f"{SITE}/tax-deductor": DEDUCTOR,
        f"{SITE}/tax-collector": COLLECTOR,
    }


def test_due_answer_and_form_numbers():
    t = ("1. What is Form No. 130? Ans: A certificate. 8. What is the due date for issuing Form No. 130? Ans: The due date "
         "for issuance of Form No. 130 is by the 15th June of the Financial Year. 9. If there is a mistake? Ans: Correct it.")
    assert tds.due_answer(t) == "The due date for issuance of Form No. 130 is by the 15th June of the Financial Year."
    assert tds.due_answer("1. What is it? Ans: A form.") == ""
    assert tds.old_forms("26QB, 26QC, 26QD, 26QE") == {"26QB", "26QC", "26QD", "26QE"}
    assert tds.old_forms("15G, 15H.") == {"15G", "15H"} and tds.old_forms("49B(1)") == {"49B"}
    assert tds.TDS_RE.search("no deduction of tax shall be made under section 393(1)")
    assert tds.TDS_RE.search("under section 194-IA of the Act") and tds.TDS_RE.search("Form No. 26QB")
    assert not tds.TDS_RE.search("section 3930 of something") and not tds.TDS_RE.search("section 1940")


def test_faq_header_with_income_tax_labels_and_lost_years():
    h = parse_faq_header("Name of form as per Income Tax Rules, 1962 26QB Name of form as per Income Tax Rules, "
                         "Corresponding Section of Income Tax Act, 1961 194-IA, 194M Corresponding section of Income Tax "
                         "Act, 393(1) [Table: Sl. Nos. 2(i), 3(i)] Corresponding Rule of Income Tax Rules, 1962 30 "
                         "Corresponding Rule of Income Tax Rules, 218 1. What is Form No. 141? Ans: ...")
    assert h["section_1961"] == "194-IA, 194M" and h["section_2025"] == "393(1) [Table: Sl. Nos. 2(i), 3(i)]"
    assert h["rule_1962"] == "30" and h["rule_2026"] == "218"


def test_parse_panels_keeps_sections_in_order():
    p = parse_panels(DEDUCTOR)
    assert [x["title"] for x in p][:2] == ["Due date for deposit of TDS to the credit of Central Government",
                                          "Consequences if default is made in payment of TDS"]
    assert "On or before 30th day of April" in p[0]["text"]


def test_tds_page_filter_and_records(settings, repo):
    f = DictFetcher(routes())
    srcs = [IncomeTaxIndiaSource("incometaxindia_forms", f, "forms"), IncomeTaxIndiaSource("incometaxindia_pages", f, "pages")]
    st = Pipeline(settings, repo, LLMClient(settings), srcs).run()
    assert st["error"] == 0, st
    data = tds.load(repo)
    groups = {g["key"]: g["forms"] for g in data["groups"]}
    assert [x["form_2026"] for x in groups["returns"]] == ["140"]
    assert groups["returns"][0]["due"].startswith("Form No. 140 is to be filed quarterly")
    ch = groups["challan"][0]
    assert ch["due"].startswith("The due date is within 30 days")
    assert ch["section_1961"] == "194-IA, 194-IB, 194M & 194S"
    # several sections on both sides: kept together as written, never paired by position
    rows = [r for r in data["section_map"] if "141" in " ".join(r["forms"])]
    assert len(rows) == 1 and rows[0]["section_2025"].startswith("393(1) [Table: Sl. Nos. 2(i), 3(i)")
    assert all("Form No. 1 " not in " ".join(r["forms"]) for r in data["section_map"])   # not a TDS form

    page = _get(repo, settings, "/tds")[2]
    assert "TDS &amp; TCS" in page and "Form No. 140" in page and "No TDS rate table yet" in page
    assert "On or before 30th day of April" in page and "Scrap" in page
    assert "<script>alert" not in page and "javascript:" not in page and "Meaning of TAN" not in page
    home = _get(repo, settings, "/?domain=tds")[2]
    assert "TDS / TCS" in home and "/tds" in home
    recs = {r["number"]: r for r in verify.records(repo)}
    assert recs["CBDT page: Tax Deductor"]["law"] == "tds-tcs" and recs["CBDT page: Tax Deductor"]["issued_by"] == "CBDT"
