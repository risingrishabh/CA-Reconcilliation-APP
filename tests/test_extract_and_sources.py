from datetime import date

from taxagent.extract import extract_document
from taxagent.extract.clean import clean_text, quality_score
from taxagent.extract.extractor import ocr_available
from taxagent.models import DocType, DocumentRef, RawDocument
from taxagent.sources.base import ListingSource, ManualInboxSource, find_document_number

from .conftest import BASE, FIX


def _raw(name, mime):
    return RawDocument(ref=DocumentRef(source="t", url="u"), content=(FIX / name).read_bytes(), mime_type=mime)


def test_text_pdf_extraction(settings):
    e = extract_document(_raw("circular_99_2026_v1.pdf", "application/pdf"), settings)
    assert not e.ocr_used
    assert "CIRCULAR NO. 99/2026" in e.clean_text
    assert e.quality_score >= 0.8


def test_scanned_pdf_uses_ocr(settings):
    if not ocr_available():
        import pytest
        pytest.skip("tesseract not installed")
    e = extract_document(_raw("notification_98_2026_scanned.pdf", "application/pdf"), settings)
    assert e.ocr_used and e.ocr_pages == [1]
    assert "section 10" in e.clean_text and "Notification No. 98/2026" in e.clean_text


def test_html_extraction_drops_boilerplate_and_hindi(settings):
    e = extract_document(_raw("notification_97_2026.html", "text/html"), settings)
    assert "Copyright" not in e.clean_text            # footer removed
    assert "rule 11UA" in e.clean_text
    assert "अधिसूचना" not in e.clean_text
    assert any("Hindi" in i for i in e.quality_issues)


def test_clean_text_removes_repeated_headers_and_page_numbers():
    page = "GAZETTE OF INDIA : EXTRAORDINARY\nreal content line {}\nPage {} of 3"
    t = "\n".join(page.format(i, i) for i in range(1, 4))
    c, notes = clean_text(t)
    assert "GAZETTE" not in c and "Page 1 of 3" not in c and "real content line 2" in c
    assert notes


def test_quality_score_flags_garbage():
    assert quality_score("@@## $$%% ^^&& **(( ))__ ++== ~~``" * 20)[0] < 0.6
    assert quality_score("")[0] == 0.0


def test_listing_parser(fake_fetcher):
    src = ListingSource("incometax_circulars", fake_fetcher, [f"{BASE}/Pages/communications/circulars.aspx"],
                        [r"/communications/circular/", r"/communications/notification/"],
                        doc_type=DocType.CIRCULAR)
    refs = list(src.discover())
    assert len(refs) == 3                              # nav/footer links ignored
    r0 = refs[0]
    assert r0.external_id == "Circular No. 99/2026"
    assert r0.listed_date == date(2026, 3, 10)
    assert r0.url.endswith("circular_99_2026.pdf")


def test_document_number_formats():
    assert find_document_number("Notification No. 45/2024 dated") == "Notification No. 45/2024"
    assert find_document_number("CIRCULAR NO.3 / 2025") == "Circular No. 3/2025"


def test_manual_inbox(tmp_path):
    (tmp_path / "Circular_No_5_2025.pdf").write_bytes((FIX / "circular_99_2026_v1.pdf").read_bytes())
    (tmp_path / "Circular_No_5_2025.pdf.url").write_text("https://incometaxindia.gov.in/x.pdf")
    src = ManualInboxSource(tmp_path)
    refs = list(src.discover())
    assert refs[0].url == "https://incometaxindia.gov.in/x.pdf"
    assert src.download(refs[0]).mime_type == "application/pdf"
