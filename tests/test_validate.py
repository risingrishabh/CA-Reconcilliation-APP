from datetime import date

from taxagent.ai import rules
from taxagent.models import DocType, DocumentMetadata, ExtractedDocument, Summary
from taxagent.validate import quote_supported, section_in_text, validate

SRC = ("CIRCULAR NO. 7/2025\nNew Delhi, the 2nd day of June, 2025\nThe Board has decided to extend the due date "
       "for furnishing the return under section 139(1) to 15th September, 2025 for taxpayers with income up to "
       "Rs. 50,00,000, subject to the condition that tax is paid. The extension shall not apply to companies. "
       "This circular shall come into force on the 2nd day of June, 2025.")


def _ext():
    return ExtractedDocument(raw_text=SRC, clean_text=SRC, quality_score=0.95)


def test_good_summary_passes():
    meta = rules.extract_metadata(SRC)
    s = Summary(plain_summary="The CBDT has extended the due date for filing returns under section 139(1) to "
                              "15 September 2025 for taxpayers whose income is up to Rs. 50,00,000, provided "
                              "their tax is paid. Companies are not covered by the extension.",
                key_points=["Due date extended to 15 September 2025", "Not for companies"],
                evidence=["has decided to extend the due date for furnishing the return under section 139(1)"])
    v = validate(_ext(), meta, s)
    assert v.status == "passed", v.issues
    assert v.score > 0.8


def test_hallucinated_facts_are_flagged():
    meta = DocumentMetadata(doc_type=DocType.CIRCULAR, doc_type_confidence=0.9, section_references=["139(1)", "80C"],
                            publication_date=date(2025, 6, 2), effective_date=date(2025, 7, 1))
    s = Summary(plain_summary="The due date is extended to 30 November 2025 for income up to Rs. 75,00,000 and "
                              "a 10% rebate under section 87A is available for everyone affected by it.",
                key_points=["x"], evidence=["the board has abolished income tax for all salaried employees"])
    v = validate(_ext(), meta, s)
    assert v.status == "needs_review"
    text = " ".join(v.issues)
    assert "80C" in text and "effective_date" in text
    assert "75,00,000" in text and "10%" in text and "section 87A" in text
    assert "evidence" in text


def test_helpers():
    assert section_in_text("10(10D)", "clause (10D) of section 10")
    assert not section_in_text("10(23C)", "clause (10D) of section 10")
    assert quote_supported("decided to extend the due date for furnishing", SRC.lower()) == 1.0
