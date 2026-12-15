"""PDF / HTML text extraction with OCR for scanned pages."""
from __future__ import annotations

import io
import logging
import re

from bs4 import BeautifulSoup

from ..config import Settings
from ..models import ExtractedDocument, RawDocument
from .clean import clean_text, fix_ocr_errors, quality_score

log = logging.getLogger(__name__)


def ocr_available() -> bool:
    try:
        import pytesseract
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def _ocr_page(pdf_bytes: bytes, index: int, lang: str, scale: float = 300 / 72) -> str:
    import pypdfium2 as pdfium
    import pytesseract

    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        image = pdf[index].render(scale=scale).to_pil().convert("L")
    finally:
        pdf.close()
    return pytesseract.image_to_string(image, lang=lang, config="--psm 6")


def extract_pdf(content: bytes, settings: Settings) -> ExtractedDocument:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content))
    texts, ocr_pages, issues = [], [], []
    can_ocr = ocr_available()
    for i, page in enumerate(reader.pages):
        try:
            t = page.extract_text() or ""
        except Exception as e:  # malformed page
            issues.append(f"page {i + 1}: text layer unreadable ({e.__class__.__name__})")
            t = ""
        if len(t.strip()) < settings.ocr_min_chars_per_page:
            if can_ocr:
                try:
                    ocr = _ocr_page(content, i, settings.ocr_lang)
                    if len(ocr.strip()) > len(t.strip()):
                        t = fix_ocr_errors(ocr)
                        ocr_pages.append(i + 1)
                except Exception as e:
                    issues.append(f"page {i + 1}: OCR failed ({e})")
            else:
                issues.append(f"page {i + 1}: looks scanned but Tesseract is not installed")
        texts.append(t)
    raw = "\n\n".join(texts)
    clean, notes = clean_text(raw)
    q, q_issues = quality_score(clean, len(reader.pages))
    if ocr_pages:
        q = round(q * 0.9, 2)          # OCR text is inherently less reliable
        notes.append(f"OCR used on page(s) {ocr_pages}")
    return ExtractedDocument(raw_text=raw, clean_text=clean, pages=len(reader.pages),
                             ocr_used=bool(ocr_pages), ocr_pages=ocr_pages,
                             quality_score=q, quality_issues=issues + q_issues + notes)


CONTENT_SELECTORS = ["article", "main", "#content", ".content", "#ctl00_PlaceHolderMain",
                     ".ms-rtestate-field", "#mainContent", ".container"]


def extract_html(content: bytes) -> ExtractedDocument:
    soup = BeautifulSoup(content, "lxml")
    for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "form", "iframe"]):
        tag.decompose()
    node = None
    for sel in CONTENT_SELECTORS:
        cand = soup.select_one(sel)
        if cand and len(cand.get_text(strip=True)) > 300:
            node = cand
            break
    node = node or soup.body or soup
    # Keep block structure: newline after block elements, table cells separated.
    for br in node.find_all("br"):
        br.replace_with("\n")
    for cell in node.find_all(["td", "th"]):
        cell.append(" | ")
    for blk in node.find_all(["p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"]):
        blk.append("\n")
    raw = node.get_text("")
    raw = re.sub(r"( \| )+\n", "\n", raw)
    clean, notes = clean_text(raw)
    q, q_issues = quality_score(clean, 1)
    return ExtractedDocument(raw_text=raw, clean_text=clean, pages=1,
                             quality_score=q, quality_issues=q_issues + notes)


def extract_document(doc: RawDocument, settings: Settings) -> ExtractedDocument:
    if doc.mime_type == "application/pdf" or doc.content[:5] == b"%PDF-":
        return extract_pdf(doc.content, settings)
    return extract_html(doc.content)
