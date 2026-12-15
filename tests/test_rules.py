from datetime import date

from taxagent.ai import rules
from taxagent.models import DocType


def test_section_extraction_handles_lists_clauses_and_years():
    t = ("deduction under sections 80C and 80D, clause (10D) of section 10, u/s 194J, "
         "section 143(1), section 2024 of nothing")
    secs = rules.extract_sections(t)
    assert {"80C", "80D", "10(10D)", "194J", "143(1)"} <= set(secs)
    assert "2024" not in secs


def test_rule_references():
    assert rules.extract_rules("in rule 11UA and rules 2BB, 12; Income-tax Rules, 1962") == ["11UA", "2BB", "12"]


def test_dates_effective_and_publication():
    t = "New Delhi, the 12th day of March, 2025\nThis shall come into force on the 1st day of April, 2025."
    assert rules.find_publication_date(t) == date(2025, 3, 12)
    assert rules.find_effective_date(t) == date(2025, 4, 1)
    assert rules.find_effective_date("with effect from 01.10.2024 onwards") == date(2024, 10, 1)


def test_doc_type_classification():
    assert rules.classify_doc_type("CIRCULAR NO. 3/2025\nSubject: ...")[0] == DocType.CIRCULAR
    n = "NOTIFICATION\nS.O. 123(E).- In exercise of the powers conferred by section 10"
    assert rules.classify_doc_type(n)[0] == DocType.NOTIFICATION
    amend = ("NOTIFICATION G.S.R. 1(E) In exercise of the powers conferred ... to amend the Income-tax Rules, "
             "1962 ... rule 1 ...")
    assert rules.classify_doc_type(amend)[0] == DocType.NOTIFICATION
    assert rules.classify_doc_type("random text", DocType.ACT) == (DocType.ACT, 0.5)


def test_categories_from_sections_and_keywords():
    assert "tds_tcs" in rules.classify_categories("tax deducted at source", ["194J"])
    assert "capital_gains" in rules.classify_categories("long-term capital gain", ["112A"]) or \
        "capital_gains" in rules.classify_categories("long-term capital gain", ["54"])
    assert rules.classify_categories("", []) == ["other"]


def test_assessment_year_parsing():
    m = rules.extract_metadata("for Assessment Year 2025-26 and A.Y. 2024-2025; financial year 2024-25")
    assert m.assessment_years == ["2025-26", "2024-25"]
    assert m.financial_years == ["2024-25"]
