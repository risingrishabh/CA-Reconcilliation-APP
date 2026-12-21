"""P4: MCA notifications from the Gazette of India, the Companies Act filter and the ROC filings table."""
from datetime import date

from taxagent import companylaw
from taxagent.sources.egazette import EGazetteMinistrySource, _months, parse_results

from .test_web import _get

ROW = """<table id="gvGazetteList"><tr><th>S. No.</th></tr>
<tr><td>1.</td><td><span>Ministry of Corporate Affairs</span></td><td>Not Applicable</td><td>Not Applicable</td>
<td><span id="gvGazetteList_lbl_Subject_0">The Companies (Listing of Equity Instruments in Permissible Jurisdictions) Amendment Rules 2026</span>
<br><br>(<span id="gvGazetteList_lbl_metadata_0">New Gazette, Impacted Rule : The Companies (Listing) Rules 2024, New Gazette,  ,
Applicable Section/Rule : Section 23(3) of the Companies Act, 2013, Date of Applicability : 03/11/2026, Impact : Actionable  </span>)</td>
<td>Extra Ordinary</td><td>Part II-Section 3-Sub-Section (i)</td><td>03-Nov-2026</td><td>04-Nov-2026</td>
<td>CG-DL-E-04112026-277682</td><td><input type="image" name="dl"></td></tr></table>"""


def test_gazette_result_rows():
    (r,) = parse_results(ROW)
    assert r["gazette_id"] == "CG-DL-E-04112026-277682" and r["issued"] == date(2026, 11, 3)
    assert r["pdf"] == "https://egazette.gov.in/WriteReadData/2026/277682.pdf"
    assert r["meta"]["Applicable Section/Rule"].startswith("Section 23(3)")
    ref = EGazetteMinistrySource("egazette_mca", None)._ref(r)
    assert ref.law_domain.value == "company_law" and ref.external_id == r["gazette_id"]
    assert ref.category == "MCA notifications (Rules / G.S.R.)" and ref.authoritative
    assert _months(date(2025, 11, 5), date(2026, 2, 1)) == [(2025, 11), (2025, 12), (2026, 1), (2026, 2)]


def test_roc_facts_cite_provisions():
    forms = {r["form"] for r in companylaw.ROC_FORMS}
    for need in ["AOC-4", "AOC-4 XBRL", "MGT-7 / MGT-7A", "ADT-1", "DIR-3 KYC Web", "DPT-3", "MSME-1", "PAS-6", "BEN-2", "CSR-2",
                 "INC-20A", "LLP Form 8", "LLP Form 11"]:
        assert need in forms
    for r in companylaw.ROC_FORMS:
        for f in r["due"]:
            assert f["src"] and f["quote"] and f["where"], r["form"]     # every due date names its provision

    class Repo:
        def query(self, sql, args):
            return [{"document_id": 9, "document_number": None, "title": "Companies Act, 2013", "url": "u",
                     "publication_date": None, "clean_text": "shall be filed  within thirty days of the date of annual general meeting"}]
    c = {}
    ok = companylaw.check(Repo(), companylaw.ROC_FORMS[0]["due"][0], c)
    bad = companylaw.check(Repo(), companylaw.ROC_FORMS[0]["due"][1], c)
    assert (ok["state"], bad["state"]) == ("verified", "unverified")


def test_company_filter_and_roc_page(settings, repo):
    status, _, html, _ = _get(repo, settings, "/company")
    assert status == 200 and "ROC filings" in html and "AOC-4" in html and "LLP Form 11" in html
    assert "Check: Section 137(1)" in html                 # no Act in this library: the provision to check is shown
    status, _, html, _ = _get(repo, settings, "/laws?domain=company_law")
    assert status == 200 and "Not in the library yet" in html and "/company" in html
    status, _, html, _ = _get(repo, settings, "/?domain=company_law")
    assert status == 200 and "Gazette of India" in html
