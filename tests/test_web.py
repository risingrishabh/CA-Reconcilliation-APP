"""Tax Law Library viewer: pages render real pipeline output, the GST / Income Tax split, laws vs updates,
and the 'Sync now' API (including its same-origin protection)."""
import base64
import json
import threading

from taxagent.ai.llm import LLMClient
from taxagent.fetch import FetchResult
from taxagent.models import DocType, LawDomain
from taxagent.pipeline import Pipeline
from taxagent.sources.cbic import PORTAL, CbicGstSource

from .test_pipeline import _pipeline


def _get(repo, settings, path):
    from taxagent.web import handle
    llm = LLMClient(settings)
    status, ctype, body, headers = handle(path, repo, lambda q: llm.embed([q])[0])
    return status, ctype, body.decode("utf-8") if ctype.startswith("text/html") else body, headers


# ------------------------------------------------------------- fake CBIC portal
ACT_HTML = ("<html><body><h1>Central Goods and Services Tax Act, 2017</h1>" +
            "<p>SYNTHETIC TEST FIXTURE. Section 9. Levy and collection. There shall be levied a tax called the "
            "central goods and services tax on all intra-State supplies of goods or services.</p>" * 20 +
            "</body></html>").encode()


def _make_pdf(lines: list[str]) -> bytes:
    """A small synthetic text PDF (each GST fixture needs its own text, or de-duplication merges them)."""
    import io
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    y = 800
    for line in ["SYNTHETIC TEST FIXTURE - NOT AN OFFICIAL DOCUMENT", *lines]:
        c.drawString(40, y, line)
        y -= 18
    c.save()
    return buf.getvalue()


def _pdf_json(lines: list[str]):
    return json.dumps({"data": base64.b64encode(_make_pdf(lines)).decode()}).encode()


GST_BODY = ["In exercise of the powers conferred by section 164 of the Central Goods and Services Tax Act,",
            "2017 (12 of 2017), the Central Government, on the recommendations of the Council, hereby makes",
            "the following rules further to amend the Central Goods and Services Tax Rules, 2017."]


class DictFetcher:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, render_js=False):
        self.calls.append(url)
        if url not in self.routes:
            from taxagent.fetch import FetchError
            raise FetchError(f"{url}: HTTP 404")
        body = self.routes[url]
        return FetchResult(url, 200, body, "application/json")


def cbic_routes():
    api = f"{PORTAL}/api"
    act = {"id": 1000006, "actName": "Central Goods and Services Tax Act, 2017", "isActive": "Y",
           "issueDt": "2017-04-12T05:30:00+05:30", "amendDt": "2026-10-01T05:30:00+05:30",
           "contentFilePath": "tax_repository\\gst\\acts\\cgst.pdf", "contentHtmlFilePath": "tax_repository\\gst\\acts\\cgst.html"}
    notif = {"id": 1010838, "notificationNo": "08/2026- Central Tax", "notificationName": "Amendment in CGST Rules,2017.",
             "notificationCategory": "Central Tax", "notificationDt": "2026-11-25T05:30:00+05:30", "isActive": "Y",
             "docFilePath": "tax_repository\\gst\\notifications\\notfctn_08_centraltax.pdf"}
    corr = dict(notif, id=1010839, notificationNo="Corrigendum", notificationName="Corrigendum to notification 05/2026",
                docFilePath="tax_repository\\gst\\notifications\\corrigendum.pdf")
    circ = {"id": 1003357, "circularNo": "265/11/2026-GST", "circularName": "Clarification on classification",
            "circularCategory": "Circulars CGST", "circularDt": "2026-09-10T05:30:00+05:30", "isActive": "Y",
            "docFilePath": "tax_repository\\gst\\circulars\\Circular-265.pdf"}
    routes = {
        f"{api}/cbic-act-msts/fetchActs/1000001": json.dumps([act]).encode(),
        f"{api}/cbic-rule-msts/fetchRules/1000001": b"[]",
        f"{api}/cbic-notification-msts/fetchNotificationByCategory/1000001/Central%20Tax": json.dumps([notif, corr]).encode(),
        f"{api}/cbic-circular-msts/fetchAllCircularsByTaxId/1000001": json.dumps([circ]).encode(),
        f"{PORTAL}/content/html/tax_repository/gst/acts/cgst.html": ACT_HTML,
        f"{PORTAL}/content/pdf/tax_repository/gst/notifications/notfctn_08_centraltax.pdf": _pdf_json(
            ["Notification No. 08/2026-Central Tax, New Delhi, the 25th November, 2026", *GST_BODY,
             "1. These rules may be called the Central Goods and Services Tax (Eighth Amendment) Rules, 2026."]),
        f"{PORTAL}/content/pdf/tax_repository/gst/notifications/corrigendum.pdf": _pdf_json(
            ["Corrigendum to Notification No. 05/2026-Central Tax dated the 1st October, 2026", *GST_BODY[:2],
             "In rule 3, for the words 'thirty days', read 'sixty days'."]),
        f"{PORTAL}/content/pdf/tax_repository/gst/circulars/Circular-265.pdf": _pdf_json(
            ["Circular No. 265/11/2026-GST dated the 10th September, 2026",
             "Subject: Clarification regarding classification of certain goods under GST - reg.",
             "Representations have been received seeking clarification on the applicable rate of GST",
             "under the Central Goods and Services Tax Act, 2017 and the Integrated Goods and Services Tax Act."]),
    }
    return routes


def _cbic_sources(fetcher):
    return [CbicGstSource("cbic_gst_laws", fetcher, "laws"),
            CbicGstSource("cbic_gst_notifications", fetcher, "notifications", categories=["Central Tax"]),
            CbicGstSource("cbic_gst_circulars", fetcher, "circulars")]


def test_cbic_discovery_uses_publisher_metadata():
    f = DictFetcher(cbic_routes())
    laws, notes, circs = [list(s.discover()) for s in _cbic_sources(f)]
    assert laws[0].title == "Central Goods and Services Tax Act, 2017" and laws[0].hint_doc_type == DocType.ACT
    assert laws[0].law_domain == LawDomain.GST and laws[0].extra["amended"] == "2026-10-01"
    assert [n.external_id for n in notes] == ["Notification No. 08/2026-Central Tax", "Corrigendum (Central Tax)"]
    assert notes[0].category == "Central Tax" and str(notes[0].listed_date) == "2026-11-25"
    assert circs[0].external_id == "Circular No. 265/11/2026-GST" and circs[0].authoritative


def test_gst_sync_laws_updates_and_skip_unchanged(settings, repo):
    f = DictFetcher(cbic_routes())
    p = Pipeline(settings, repo, LLMClient(settings), _cbic_sources(f))
    st = p.run()
    assert st["new"] == 4 and st["error"] == 0, st
    rows = {r["document_number"] or r["title"]: r for r in repo.query("SELECT * FROM v_current_documents")}
    act = rows["Central Goods and Services Tax Act, 2017"]
    assert act["doc_type"] == "act" and act["law_domain"] == "gst" and act["law_status"] == "in_force"
    assert str(act["effective_date"]) == "2026-10-01" and {"cgst", "cgst_rate"} <= set(act["related_laws"])
    n = rows["Notification No. 08/2026-Central Tax"]
    assert n["doc_type"] == "notification" and n["doc_category"] == "Central Tax" and n["related_laws"] == ["cgst"]
    assert str(n["publication_date"]) == "2026-11-25"           # publisher's date, not the text's

    # The initial import is the back catalogue, not news.
    assert not any(r["is_new"] for r in rows.values())

    # Second sync: one notification was added on the portal. Only that one is downloaded, and it is NEW.
    downloads = len([c for c in f.calls if "/content/" in c])
    url = f"{PORTAL}/api/cbic-notification-msts/fetchNotificationByCategory/1000001/Central%20Tax"
    listing = json.loads(f.routes[url])
    listing.insert(0, dict(listing[0], id=1010900, notificationNo="09/2026- Central Tax",
                           notificationName="Seeks to extend the due date of FORM GSTR-3B.",
                           notificationDt="2026-12-01T05:30:00+05:30",
                           docFilePath="tax_repository\\gst\\notifications\\notfctn_09.pdf"))
    f.routes[url] = json.dumps(listing).encode()
    f.routes[f"{PORTAL}/content/pdf/tax_repository/gst/notifications/notfctn_09.pdf"] = _pdf_json(
        ["Notification No. 09/2026-Central Tax, New Delhi, the 1st December, 2026", *GST_BODY[:2],
         "the due date for furnishing the return in FORM GSTR-3B for November, 2026 is extended."])
    st2 = Pipeline(settings, repo, LLMClient(settings), _cbic_sources(f)).run()
    assert st2["new"] == 1 and st2["skipped_known"] == 4, st2
    assert len([c for c in f.calls if "/content/" in c]) == downloads + 1
    new = {r["document_number"] for r in repo.query("SELECT document_number FROM v_current_documents WHERE is_new")}
    assert new == {"Notification No. 09/2026-Central Tax"}


def test_pages_laws_updates_domain_filter(settings, repo, fake_fetcher):
    _pipeline(settings, repo, fake_fetcher).run()                       # Income Tax fixtures (synthetic)
    Pipeline(settings, repo, LLMClient(settings), _cbic_sources(DictFetcher(cbic_routes()))).run()   # GST

    st, _, html, _ = _get(repo, settings, "/")
    assert st == 200 and "GST" in html and "Income Tax" in html and "Sync now" in html

    st, _, html, _ = _get(repo, settings, "/laws?domain=gst")
    assert st == 200 and "Central Goods and Services Tax Act, 2017" in html
    _, _, html, _ = _get(repo, settings, "/laws?domain=income_tax")
    assert "Income-tax Act, 2025" in html                               # reported as missing, with what to do

    _, _, html, _ = _get(repo, settings, "/updates?domain=gst")
    assert "Notification No. 08/2026-Central Tax" in html and "Circular No. 99/2026" not in html
    _, _, html, _ = _get(repo, settings, "/updates?domain=income_tax&type=circular")
    assert "Circular No. 99/2026" in html and "Notification No. 97/2026" not in html
    _, _, html, _ = _get(repo, settings, "/updates?law=cgst")
    assert "Notification No. 08/2026-Central Tax" in html and "Circular No. 265/11/2026-GST" in html

    act_id = repo.query("SELECT document_id FROM v_current_documents WHERE doc_type='act'")[0]["document_id"]
    _, _, html, _ = _get(repo, settings, f"/doc/{act_id}")
    assert "Full text of the law" in html and "Levy and collection" in html
    assert "Notification No. 08/2026-Central Tax" in html               # related updates listed on the law

    doc_id = repo.query("SELECT document_id FROM v_current_documents WHERE document_number=%s",
                        ("Circular No. 99/2026",))[0]["document_id"]
    st, ctype, body, headers = _get(repo, settings, f"/doc/{doc_id}/original")
    assert st == 200 and ctype == "application/pdf" and body[:4] == b"%PDF"
    assert headers["Content-Security-Policy"] == "sandbox"

    st, _, html, _ = _get(repo, settings, "/search?q=due+date+audit+report+Form+10B+charitable+trust")
    assert st == 200 and "Circular No. 99/2026" in html
    for path in ("/review", "/runs", "/updates?page=2&year=2026&q=amend&new=1"):
        assert _get(repo, settings, path)[0] == 200
    assert _get(repo, settings, "/doc/999999")[0] == 404
    assert _get(repo, settings, "/doc/1?v=abc")[0] == 404
    assert _get(repo, settings, "/nope")[0] == 404


def test_values_are_html_escaped(settings, repo, fake_fetcher):
    _pipeline(settings, repo, fake_fetcher).run()
    repo.query("UPDATE document_metadata SET title='<script>alert(1)</script>' RETURNING version_id")
    repo.conn.commit()
    _, _, html, _ = _get(repo, settings, "/updates")
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


def test_sync_api_runs_in_background_and_rejects_cross_site(settings):
    from taxagent.web import SyncManager, handle_api
    release = threading.Event()

    def runner(progress, should_stop):
        progress({"phase": "process", "source": "cbic_gst_notifications", "done": 1, "total": 3,
                  "stats": {"new": 1}})
        release.wait(5)
        return {"status": "cancelled" if should_stop() else "completed", "new": 1, "changed": 0}

    sync = SyncManager(settings, runner=runner)
    ok = {"X-Requested-With": "taxagent", "Origin": "http://127.0.0.1:8000", "Host": "127.0.0.1:8000"}
    # A page on another site cannot trigger a run (no custom header / foreign origin).
    assert handle_api("POST", "/api/sync", {"Origin": "https://evil.example", "Host": "127.0.0.1:8000"}, sync)[0] == 403
    assert handle_api("POST", "/api/sync", dict(ok, Origin="https://evil.example"), sync)[0] == 403
    assert not sync.state.get("running")

    st, _, body, _ = handle_api("POST", "/api/sync", ok, sync)
    assert st == 200 and json.loads(body)["running"]
    handle_api("POST", "/api/sync", ok, sync)                                     # second press: no second run
    s = json.loads(handle_api("GET", "/api/sync/status", {}, sync)[2])
    assert s["running"] and s["source_label"] == "GST notifications (CBIC)" and s["total"] == 3
    handle_api("POST", "/api/sync/cancel", ok, sync)
    release.set()
    sync._thread.join(5)
    s = json.loads(handle_api("GET", "/api/sync/status", {}, sync)[2])
    assert not s["running"] and s["status"] == "cancelled" and "Last sync" in s["summary_html"]


def test_domain_detection_and_law_links():
    from taxagent.domain import detect_domain, related_law_keys
    assert detect_domain("In exercise of the powers conferred by section 164 of the Central Goods and Services "
                         "Tax Act, 2017, the Government ... CGST") == LawDomain.GST
    assert detect_domain("CBDT hereby notifies under section 10(46) of the Income-tax Act, 1961 for "
                         "assessment year 2026-27") == LawDomain.INCOME_TAX
    assert related_law_keys("notification", "x", "Central Tax (Rate)") == ["cgst_rate"]
    assert related_law_keys("notification", "x", "Integrated Tax") == ["igst"]
    assert related_law_keys("act", "Central Goods and Services Tax Act, 2017") == ["cgst", "cgst_rate"]
    assert related_law_keys("notification", "Income-tax (Eighth Amendment) Rules, 2026", None) == ["it2025"]


def test_html_made_of_several_joined_documents_keeps_all_text():
    """CBIC's consolidated Acts are one HTML file per section joined together (bare <head>, the title and table
    of contents, then <html><head></head><body>section</body></html><br><br>... per section). All of it counts."""
    from taxagent.extract.extractor import extract_html
    section = ("<html>\n <head>\n </head>\n <body>\n  <p><strong>Section %d. Heading %d.</strong> Provision number %d "
               "of the synthetic test act, with enough words to be a real section of law.</p>\n </body>\n</html><br><br>")
    doc = ("<head><style>a{color:black}</style></head>\n<h2>Union Territory Goods And Services Tax Act, 2017</h2>"
           "<table><tr><td>Section 1</td><td>Short title</td></tr></table>" + "".join(section % (i, i, i) for i in range(1, 30))
           # an amendment footnote that happens to use id="content", which looks like a page's main content
           + '<html><body><div id="content" contenteditable="true">[Section 9A. Utilisation of input tax credit. '
           + "Footnote text inserted by the amending Act. " * 10 + "]</div></body></html>")
    text = extract_html(doc.encode()).clean_text
    assert "Union Territory Goods And Services Tax Act, 2017" in text
    assert "Provision number 1 " in text and "Provision number 29 " in text


# ------------------------------------------------ fake Income Tax e-filing portal
def _guide_page(title: str, body: str) -> bytes:
    return (f"<html><body><nav><h2>Main navigation</h2><a href='/x'>Company</a></nav><h2>{title}</h2>"
            f"<article><p>SYNTHETIC TEST FIXTURE.</p>{body}</article><footer><h2>Footer</h2></footer>"
            "<script>alert(1)</script></body></html>").encode()


SALARIED = _guide_page("Salaried Individuals for AY 2026-27", (
    "<h2>Returns and Forms Applicable for Salaried Individuals for AY 2026-27</h2>"
    "<p>ITR-1 (SAHAJ) applies to a resident individual with total income up to Rs 50 lakh. ITR-2 applies to an "
    "individual not eligible for ITR-1.</p><h2>Forms Applicable (As per Income Tax Act,1961):</h2>"
    "<p>Form 16 from the employer. ITR-6 is not for individuals.</p>"
    "<h2>Tax Slabs for AY 2026-27</h2><table><tr><th>Income slab</th><th onclick='x()'>Rate</th></tr>"
    "<tr><td>Up to Rs 4,00,000</td><td>Nil</td></tr><tr><td colspan='2'>Rebate u/s 87A</td></tr></table>"
    "<p>Deductions under section 80C <a href='/iec/foportal/help/x'>more</a></p>" + "<p>Detail text.</p>" * 20))
COMPANY = _guide_page("Domestic Company for AY 2026-27", (
    "<h2>Returns and Forms Applicable</h2><p>ITR-6 for companies; ITR-7 for companies under section 139(4A).</p>"
    "<h2>Tax Slabs</h2><table><tr><td>Opted for Section 115BAA</td><td>22%</td></tr></table>"
    + "<p>Company detail text.</p>" * 20))


def _itr_row(n: int, desc: str, vfile: str) -> str:
    return (f'<div class="views-row"><div class="views-accordion-header"><a href="#itr {n}">ITR {n} </a></div>'
            f'<div class="views-field-field-income-tax-returns-descrip"><p>{desc}</p></div>'
            f'<div class="d-flex"><a href="/iec/foportal/sites/default/files/2026-08/ITR{n}.zip">Utility Excel Based</a>'
            f'<span class="gry-ft">(version 1.2) (3 MB)</span></div>'
            f'<div class="d-flex">Date of release of latest version of utility <span class="gry-ft">31-Jul-2026</span></div>'
            f'<div class="d-flex"><a href="{vfile}">Validations</a><span class="gry-ft">(500 KB)</span></div></div>')


def itportal_routes(vfile1="/iec/foportal/sites/default/files/2026-05/ITR1_Validation.pdf"):
    from taxagent.sources.itportal import DOWNLOADS, PORTAL as ITP
    downloads = ('<html><body><select name="field_assessment_year_taxonomy_t_target_id"><option>2027-28</option>'
                 '<option selected="selected">2026-27</option></select><div class="view-content">'
                 '<div class="views-row"><div class="views-accordion-header"><a href="#c">Common Offline Utility</a></div></div>'
                 + _itr_row(1, "For resident individuals with total income up to Rs.50 lakh.", vfile1)
                 + _itr_row(6, "For companies other than companies claiming exemption under section 11.",
                            "/iec/foportal/sites/default/files/2026-08/ITR6_Validation.pdf")
                 + "</div></body></html>").encode()
    return {
        f"{ITP}/iec/foportal/help/individual/return-applicable-1": SALARIED,
        f"{ITP}/iec/foportal/help/company/return-applicable": COMPANY,
        DOWNLOADS: downloads,
        f"{ITP}{vfile1}": _make_pdf(["ITR 1 - Validation Rules for AY 2026-27", "Rule 1: PAN must be valid.",
                                     "Category A rules: the return cannot be filed if they fail."]),
        f"{ITP}/iec/foportal/sites/default/files/2026-08/ITR6_Validation.pdf": _make_pdf(
            ["ITR 6 - Validation Rules for AY 2026-27", "Rule 1: CIN must be reported by a company.",
             "Category B rules: the return is processed with an adjustment."]),
    }


def _it_sources(fetcher):
    from taxagent.sources.itportal import IncomeTaxPortalSource
    pages = [("/iec/foportal/help/individual/return-applicable-1", "individual_huf", "Salaried Employees"),
             ("/iec/foportal/help/company/return-applicable", "company", "Domestic Company")]
    return [IncomeTaxPortalSource("incometax_portal_guides", fetcher, "guides", pages=pages),
            IncomeTaxPortalSource("incometax_portal_itr", fetcher, "itr")]


def test_income_tax_guides_and_itrs_by_taxpayer(settings, repo):
    f = DictFetcher(itportal_routes())
    guides, itrs = [list(s.discover()) for s in _it_sources(f)]
    assert [g.title for g in guides] == ["Salaried Individuals for AY 2026-27", "Domestic Company for AY 2026-27"]
    assert guides[0].extra["taxpayer_types"] == ["individual_huf"] and guides[0].extra["assessment_years"] == ["2026-27"]
    assert [i.title for i in itrs] == ["ITR-1 (SAHAJ) for AY 2026-27", "ITR-1: validation rules for AY 2026-27",
                                       "ITR-6 for AY 2026-27", "ITR-6: validation rules for AY 2026-27"]
    assert itrs[2].extra["taxpayer_types"] == ["company"] and str(itrs[0].listed_date) == "2026-07-31"

    st = Pipeline(settings, repo, LLMClient(settings), _it_sources(f)).run()
    assert st["new"] == 6 and st["error"] == 0, st
    rows = {r["title"]: r for r in repo.query("SELECT * FROM v_current_documents")}
    assert rows["Salaried Individuals for AY 2026-27"]["doc_type"] == "guide"
    assert rows["ITR-6 for AY 2026-27"]["taxpayer_types"] == ["company"]
    assert rows["ITR-1: validation rules for AY 2026-27"]["assessment_years"] == ["2026-27"]

    # Laws page, Income Tax: guides grouped by taxpayer with the ITRs each names; the filter narrows it.
    _, _, page, _ = _get(repo, settings, "/laws?domain=income_tax")
    assert "Tax law by taxpayer type" in page and "Salaried Employees" in page and "Domestic Company" in page
    assert "Validation rules" in page and "Statute text (for reference)" in page
    salaried_row = page.split("Salaried Employees")[1].split("</tr>")[0]
    assert "ITR-1" in salaried_row and "ITR-2" in salaried_row and "ITR-6" not in salaried_row
    _, _, page, _ = _get(repo, settings, "/laws?domain=income_tax&taxpayer=company")
    assert "Domestic Company" in page and "Salaried Employees" not in page
    assert "ITR-6 for AY 2026-27" in page and "ITR-1 (SAHAJ)" not in page

    # A guide is shown as formatted text: its slab table survives, scripts and handlers do not.
    gid = rows["Salaried Individuals for AY 2026-27"]["document_id"]
    _, _, page, _ = _get(repo, settings, f"/doc/{gid}")
    guide = page.split('<div class="card portal">')[1].split("<script>")[0]
    assert "<table>" in guide and "Up to Rs 4,00,000" in guide and 'colspan="2"' in guide
    assert "alert(1)" not in guide and "onclick" not in guide and "Main navigation" not in guide
    assert 'href="https://www.incometax.gov.in/iec/foportal/help/x"' in page
    assert "Return forms for this taxpayer" in page and "ITR-1 (SAHAJ) for AY 2026-27" in page

    # Overview counts guides and return forms (validation rules are not separate returns).
    _, _, page, _ = _get(repo, settings, "/?domain=income_tax")
    assert ">2</div><span>Taxpayer guides" in page and ">2</div><span>Return forms (ITR)" in page

    # Re-sync: unchanged pages are not processed again; a new validation-rules release is a new version.
    f2 = DictFetcher(itportal_routes(vfile1="/iec/foportal/sites/default/files/2026-09/ITR1_Validation_v2.pdf"))
    f2.routes["https://www.incometax.gov.in/iec/foportal/sites/default/files/2026-09/ITR1_Validation_v2.pdf"] = _make_pdf(
        ["ITR 1 - Validation Rules for AY 2026-27 version 2", "Rule 1: PAN must be valid.", "Rule 2: new rule."])
    st = Pipeline(settings, repo, LLMClient(settings), _it_sources(f2)).run()
    # the ITR-1 overview lists the new file link, so it is re-checked too (its text is unchanged: no new version)
    assert st["changed"] == 1 and st["new"] == 0 and st.get("skipped_known", 0) == 4, st


def test_safe_html_strips_active_content():
    from taxagent.web import _safe_html
    out = _safe_html(b'<html><body><article><p onclick="x()">Hi <a href="javascript:alert(1)">bad</a> '
                     b'<a href="https://example.org/a">ok</a></p><img src=x onerror=alert(1)><style>p{}</style>'
                     b'<iframe src="https://evil"></iframe><td rowspan="2" style="color:red">c</td></article></body></html>')
    assert "onclick" not in out and "javascript:" not in out and "<img" not in out and "<iframe" not in out
    assert "<style" not in out and "style=" not in out and 'href="https://example.org/a"' in out


def test_filing_guide_cards_are_checked_against_official_pages(settings, repo):
    from taxagent import handbook as hb
    card = {"checks": ["10-IC", "Rs 4,00,000", "115BAA"]}
    # spacing and the rupee sign do not matter ("Form 10- IC", "₹ 4,00,000"); a missing figure is reported
    assert hb.check(card, ["File Form 10- IC to opt", "up to ₹ 4,00,000"])[1] == ["Rs 4,00,000", "115BAA"]
    assert hb.check({"checks": ["4,00,000"]}, ["up to ₹ 4,00,000"]) == (["4,00,000"], [])

    _, _, page, _ = _get(repo, settings, "/guide")
    assert "Filing guide" in page and "not collected yet" in page          # empty library: nothing checked

    Pipeline(settings, repo, LLMClient(settings), _it_sources(DictFetcher(itportal_routes()))).run()
    _, _, page, _ = _get(repo, settings, "/guide?taxpayer=company")
    assert "Domestic company: choose the regime" in page and "New or old tax regime" not in page
    assert "Filing steps" in page                                         # cards for all taxpayers stay
    domestic = page.split("Domestic company: choose the regime")[1].split('<div class="card">')[0]
    assert "Verify:" in domestic and "10-IC" in domestic                   # the fixture page lacks these figures
    assert 'href="/doc/' in domestic                                      # ITR chips link to the collected ITR


def test_static_site_export(settings, repo, tmp_path):
    import re as _re
    from taxagent import web
    from taxagent.export import export_site
    f = DictFetcher({**cbic_routes(), **itportal_routes()})
    Pipeline(settings, repo, LLMClient(settings), [*_cbic_sources(f), *_it_sources(f)]).run()
    n = export_site(repo, tmp_path / "site")
    site = tmp_path / "site"
    assert not web.STATIC["on"]                                           # live viewer unaffected afterwards
    names = {p.name for p in site.iterdir()}
    docs = repo.query("SELECT document_id FROM v_current_documents")
    assert {f"doc-{d['document_id']}.html" for d in docs} <= names and n == len(names) - 5   # + .nojekyll, records.json, section_map.json, changes.xml, digest.md
    assert {"index.html", "guide.html", "laws-domain-income_tax.html", "updates.html", ".nojekyll"} <= names
    for p in site.glob("*.html"):
        html = p.read_text(encoding="utf-8")
        assert not _re.search(r'(href|action)="/(?!/)', html), p.name       # only relative links
        assert "/api/sync" not in html and "Sync now" not in html
        for target in _re.findall(r'href="([^"#:]+\.html)', html):
            assert target in names, (p.name, target)                     # no broken internal links
    upd = (site / "updates.html").read_text(encoding="utf-8")
    assert '"num": "Notification No. 08/2026-Central Tax"' in upd and "UPDATES_JS" not in upd
    doc = next(d["document_id"] for d in repo.query(
        "SELECT document_id FROM v_current_documents WHERE document_number LIKE 'Notification No. 08%%'"))
    page = (site / f"doc-{doc}.html").read_text(encoding="utf-8")
    assert 'href="https://taxinformation.cbic.gov.in/content/pdf/' in page   # original -> official file
