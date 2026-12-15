"""Generate the synthetic test fixtures in tests/fixtures/.

All fixture documents are SYNTHETIC samples written for testing. They imitate
the layout of CBDT circulars/notifications but are NOT real official documents.
Run:  python tests/make_fixtures.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

OUT = Path(__file__).parent / "fixtures"
OUT.mkdir(exist_ok=True)

BANNER = "SYNTHETIC TEST FIXTURE - NOT AN OFFICIAL DOCUMENT"

CIRCULAR_V1 = [
    BANNER,
    "CIRCULAR NO. 99/2026",
    "F. No. 000/00/2026-ITA-TEST",
    "Government of India, Ministry of Finance, Department of Revenue, Central Board of Direct Taxes",
    "New Delhi, the 10th day of March, 2026",
    "Subject: Extension of due date for filing of audit report in Form No. 10B under section 12A for "
    "Assessment Year 2025-26 - reg.",
    "1. Under clause (b) of sub-section (1) of section 12A of the Income-tax Act, 1961, a trust or institution "
    "is required to furnish the audit report in Form No. 10B one month prior to the due date for furnishing "
    "the return of income under sub-section (4A) of section 139.",
    "2. On consideration of difficulties reported by stakeholders, the Central Board of Direct Taxes, in exercise "
    "of its powers under section 119 of the Act, has decided to extend the due date for furnishing the audit "
    "report in Form No. 10B for the Assessment Year 2025-26 to the 31st day of March, 2026.",
    "3. The extension shall apply only to trusts and institutions whose total income exceeds Rs. 5,00,000 "
    "without giving effect to the provisions of sections 11 and 12, subject to the condition that the "
    "return of income is furnished on or before the extended due date.",
    "4. The extension shall not apply to any trust or institution in respect of which proceedings under "
    "section 148 have been initiated.",
    "5. This circular shall come into force on the 10th day of March, 2026.",
    "(Test Officer) Under Secretary to the Government of India",
]

CIRCULAR_V2 = CIRCULAR_V1[:7] + [
    CIRCULAR_V1[7].replace("31st day of March, 2026", "30th day of April, 2026"),
    CIRCULAR_V1[8], CIRCULAR_V1[9],
    "5. This circular, as modified, shall come into force on the 10th day of March, 2026.",
    CIRCULAR_V1[11],
]

SCANNED_NOTIFICATION = [
    BANNER,
    "MINISTRY OF FINANCE",
    "(Department of Revenue)",
    "(CENTRAL BOARD OF DIRECT TAXES)",
    "NOTIFICATION",
    "New Delhi, the 5th day of February, 2026",
    "Notification No. 98/2026",
    "S.O. 0000(E).- In exercise of the powers conferred by",
    "clause (46) of section 10 of the Income-tax Act, 1961,",
    "the Central Government hereby notifies the Test",
    "Housing Board, a body constituted by a State Act,",
    "for the purposes of the said clause in respect of the",
    "following specified income arising to that Board, namely:-",
    "(a) amount received as rent from allotted properties;",
    "(b) interest earned on bank deposits.",
    "2. This notification shall be effective subject to the",
    "conditions that the Board shall not engage in any",
    "commercial activity and shall file return of income",
    "in accordance with clause (g) of sub-section (4C) of",
    "section 139 of the Income-tax Act, 1961.",
    "3. This notification shall come into force on the",
    "1st day of April, 2026.",
]


def make_text_pdf(path: Path, paras: list[str]) -> None:
    doc = SimpleDocTemplate(str(path), pagesize=A4)
    styles = getSampleStyleSheet()
    story = []
    for p in paras:
        story.append(Paragraph(p, styles["Normal"]))
        story.append(Spacer(1, 8))
    doc.build(story)


def make_scanned_pdf(path: Path, lines: list[str]) -> None:
    """Image-only PDF (no text layer), like a scanned gazette page."""
    w, h = 1654, 2339  # A4 @ 200 dpi
    img = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 34)
    except OSError:
        font = ImageFont.load_default(size=34)
    y = 140
    for ln in lines:
        d.text((130, y), ln, fill=0, font=font)
        y += 62
    img.save(path, "PDF", resolution=200.0)


LISTING = """<!DOCTYPE html><html><head><title>Circulars</title></head><body>
<nav><a href="/">Home</a> <a href="/Pages/about.aspx">About us</a></nav>
<p>SYNTHETIC TEST FIXTURE of a circulars listing page.</p>
<table class="listing">
 <tr><th>No.</th><th>Date</th><th>Subject</th></tr>
 <tr><td>Circular No. 99/2026</td><td>10/03/2026</td>
     <td><a href="/communications/circular/circular_99_2026.pdf">Extension of due date for Form No. 10B for AY 2025-26</a></td></tr>
 <tr><td>Notification No. 98/2026</td><td>05/02/2026</td>
     <td><a href="/communications/notification/notification_98_2026.pdf">Notification under section 10(46)</a></td></tr>
 <tr><td>Notification No. 97/2026</td><td>20/01/2026</td>
     <td><a href="/communications/notification/notification-97-2026.htm">Notification amending rule 11UA</a></td></tr>
</table>
<footer><a href="/Pages/disclaimer.aspx">Disclaimer</a></footer>
</body></html>"""

BILINGUAL_HTML = """<!DOCTYPE html><html><head><title>Notification 97/2026</title></head><body>
<header>Income Tax Department</header>
<div id="content">
<p>SYNTHETIC TEST FIXTURE - NOT AN OFFICIAL DOCUMENT</p>
<p>भारत सरकार वित्त मंत्रालय राजस्व विभाग केन्द्रीय प्रत्यक्ष कर बोर्ड अधिसूचना</p>
<h2>MINISTRY OF FINANCE (Department of Revenue) (CENTRAL BOARD OF DIRECT TAXES)</h2>
<h3>NOTIFICATION</h3>
<p>New Delhi, the 20th day of January, 2026</p>
<p>Notification No. 97/2026</p>
<p>G.S.R. 000(E).- In exercise of the powers conferred by section 295 read with clause (viib) of sub-section (2)
of section 56 of the Income-tax Act, 1961, the Central Board of Direct Taxes hereby makes the following rules
further to amend the Income-tax Rules, 1962, namely:-</p>
<p>1. (1) These rules may be called the Income-tax (Test Amendment) Rules, 2026.
(2) They shall come into force on the 1st day of April, 2026.</p>
<p>2. In the Income-tax Rules, 1962, in rule 11UA, in sub-rule (2), the words "discounted free cash flow method"
shall be substituted by the words "discounted free cash flow method or comparable company multiple method",
provided that the valuation is determined by a merchant banker.</p>
<p>3. The amendment shall not apply to a company in respect of which the valuation report was obtained
before the date of commencement of these rules.</p>
<p>यह अधिसूचना 1 अप्रैल 2026 से लागू होगी।</p>
</div>
<footer>Copyright Income Tax Department</footer>
</body></html>"""

if __name__ == "__main__":
    make_text_pdf(OUT / "circular_99_2026_v1.pdf", CIRCULAR_V1)
    make_text_pdf(OUT / "circular_99_2026_v2.pdf", CIRCULAR_V2)
    make_scanned_pdf(OUT / "notification_98_2026_scanned.pdf", SCANNED_NOTIFICATION)
    (OUT / "listing_circulars.html").write_text(LISTING, encoding="utf-8")
    (OUT / "notification_97_2026.html").write_text(BILINGUAL_HTML, encoding="utf-8")
    print("fixtures written to", OUT)
