"""Income Tax completeness (P1): CBDT forms under the 2026 Rules, their FAQs and guidance notes, the section map
read from the FAQs, the Act 2025 FAQs, and robots.txt wildcard rules."""
import json

from taxagent import formsmap, verify
from taxagent.ai.llm import LLMClient
from taxagent.fetch import Robots
from taxagent.pipeline import Pipeline
from taxagent.sources.itindia import (ACT_2025_PAGE, FORMS_PAGE, IncomeTaxIndiaSource, clean_link,
                                      parse_faq_header, split_sections)

from .test_web import DictFetcher, _get, _make_pdf

G = "https://www.incometaxindia.gov.in/documents/d/guest"


def _forms_page() -> bytes:
    rows = [("1", "3BB", "Monthly statement by a stock exchange of modified client codes", "form-1-faqs", "fn-1"),
            ("26", "3CD", "Statement of particulars to be furnished under section 63 (tax audit report)", "form-26-faqs", "fn-26"),
            ("99", "New Form", "Statement under a new provision", "form-99-faqs", "fn-99")]
    trs = "".join(f"<tr><td>{a}</td><td>{b}</td><td>{c}</td><td><a href='/documents/d/guest/{d}?t=1'>click here</a></td>"
                  f"<td><a href='/documents/d/guest/{e}'>click here</a></td></tr>" for a, b, c, d, e in rows)
    return (f"<html><body><main><table><tr><th>Form No. (IT Rules 2026)</th><th>Form No. (IT Rules 1962)</th>"
            f"<th>Description</th><th>FAQ's</th><th>Guidance Notes</th></tr>{trs}</table></main></body></html>").encode()


def _faq(new, old, s61, s25, r62, r26):
    return _make_pdf([f"Form No. {new} - Frequently Asked Questions (synthetic FAQ {new})",
                      f"Name of form as per I.T. Rules, 1962 Form {old}", f"Name of form as per I.T. Rules, 2026 Form No. {new}",
                      f"Corresponding section of I.T. Act, 1961 {s61}", f"Corresponding section of I.T. Act, 2025 {s25}",
                      f"Corresponding Rule of I.T. Rules, 1962 {r62}", f"Corresponding Rule of I.T. Rules, 2026 {r26}",
                      f"1. What is Form No. {new}? Ans: This form is a statement furnished under the Income-tax Rules, 2026.",
                      "It is furnished electronically on the e-filing portal of the Income Tax Department for each tax year."])


def routes():
    note = lambda n: _make_pdf([f"Guidance note on Form No. {n} under the Income-tax Rules, 2026 (synthetic note {n}).",
                                "The form is furnished electronically by the person responsible, in the manner",
                                "specified by the Principal Director General of Income-tax (Systems)."])
    return {
        FORMS_PAGE: _forms_page(),
        f"{G}/form-1-faqs": _faq(1, "3BB", "43(5)", "66(33)", "6DDA", "Rule 4"),
        f"{G}/form-26-faqs": _faq(26, "3CD", "44AB", "63", "6G", "Rule 43"),
        f"{G}/form-99-faqs": _faq(99, "New Form", "Not applicable", "397(3)(f)", "Not applicable", "Rule 210"),
        f"{G}/fn-1": note(1), f"{G}/fn-26": note(26), f"{G}/fn-99": note(99),
        ACT_2025_PAGE: (b"<html><body><a href='/documents/20117/43120/FAQs-on-Transition-Provisions.pdf/abc?version=1.0&t=9'>"
                        b"FAQs on Transition Provisions under Section 536</a><a href='/income-tax-act'>Act 1961</a></body></html>"),
        "https://www.incometaxindia.gov.in/documents/20117/43120/FAQs-on-Transition-Provisions.pdf/abc": _make_pdf(
            ["Clarificatory FAQs related to transition provisions under section 536 of the Income-tax Act, 2025.",
             "Q1. Which Act applies to the previous year 2025-26? Ans: The Income-tax Act, 1961 applies.",
             "Q2. Which Act applies from tax year 2026-27? Ans: The Income-tax Act, 2025 applies."]),
    }


def _sources(f):
    return [IncomeTaxIndiaSource("incometaxindia_forms", f, "forms"), IncomeTaxIndiaSource("incometaxindia_faqs", f, "faqs")]


def test_robots_wildcards_are_honoured():
    r = Robots("User-agent: *\nDisallow: /search\nDisallow: /*?t=\nDisallow: /*&t=\nAllow: /search/help$\n"
               "\nUser-agent: OtherBot\nDisallow: /\n")
    ua = "TaxResearchAgent/0.1"
    assert r.allowed(ua, "https://x/documents/a.pdf") and not r.allowed(ua, "https://x/documents/a.pdf?t=12")
    assert not r.allowed(ua, "https://x/a?v=1&t=2") and not r.allowed(ua, "https://x/search?q=1")
    assert r.allowed(ua, "https://x/search/help") and not r.allowed(ua, "https://x/search/help/more")
    assert not r.allowed("OtherBot/1.0", "https://x/anything")
    assert clean_link("/documents/d/guest/form-1-faqs?t=1&download=true") == f"{G}/form-1-faqs"


def test_faq_header_parsing():
    h = parse_faq_header("Form No. 1 - FAQs Name of form as per I.T. Rules, 1962 Form 3BB Name of form as per I.T. Rules, "
                         "2026 Form No. 1 Corresponding section of I.T. Act, 1961 43(5) Corresponding section of I.T. Act, "
                         "2025 66(33) Corresponding Rule of I.T. Rules, 1962 6DDA Corresponding Rule of I.T. Rules, 2026 "
                         "Rule 4 1. What is Form No. 1? Ans: ...")
    assert h == {"form_1962": "Form 3BB", "form_2026": "Form No. 1", "section_1961": "43(5)", "section_2025": "66(33)",
                 "rule_1962": "6DDA", "rule_2026": "Rule 4"}
    assert split_sections("139(1), 139(4) and 139(5)") == ["139(1)", "139(4)", "139(5)"]
    assert split_sections("Not applicable") == [] and split_sections("NA") == []


def test_forms_faqs_and_section_map(settings, repo):
    f = DictFetcher(routes())
    st = Pipeline(settings, repo, LLMClient(settings), _sources(f)).run()
    assert st["error"] == 0 and st["new"] == 8, st                   # table + 3 FAQs + 3 notes + 1 Act FAQ
    assert not any("?t=" in c for c in f.calls)                       # robots-disallowed query never requested
    data = formsmap.load(repo)
    forms = {x["form_2026"]: x for x in data["forms"]}
    assert forms["26"]["form_1962"] == "3CD" and forms["26"]["section_1961"] == "44AB" and forms["26"]["section_2025"] == "63"
    assert forms["26"]["rule_2026"] == "Rule 43" and forms["26"]["faq_doc"] and forms["26"]["note_doc"]
    smap = {(r["section_1961"], r["section_2025"]): r for r in data["section_map"]}
    assert set(smap) == {("43(5)", "66(33)"), ("44AB", "63"), (None, "397(3)(f)")}
    row = smap[("44AB", "63")]
    assert row["status"] == "official" and row["source_url"] == f"{G}/form-26-faqs" and row["forms"] == ["Form No. 26 (was 3CD)"]

    page = _get(repo, settings, "/forms")[2]
    assert "Section map" in page and '"section_1961": "44AB"' in page and "FAQs on Transition Provisions" in page
    sm = json.loads(_get(repo, settings, "/section_map.json")[2])
    assert all({"section_1961", "section_2025", "subject", "source_url", "status"} <= set(r) for r in sm)
    laws = _get(repo, settings, "/laws?domain=income_tax")[2]
    assert "Open Forms &amp; sections" in laws

    recs = {r["number"]: r for r in verify.records(repo)}
    faq = recs["Form No. 26 FAQs"]
    assert faq["law"] == "income-tax" and faq["type"] == "faq" and faq["issued_by"] == "CBDT"
    assert faq["source_url"] == f"{G}/form-26-faqs" and faq["last_checked"]

    # Second sync: nothing changed on the site, nothing is downloaded again.
    n = len(f.calls)
    st2 = Pipeline(settings, repo, LLMClient(settings), _sources(f)).run()
    assert st2["new"] == 0 and st2["error"] == 0 and len(f.calls) == n + 2      # only the two listing pages


def test_paged_news_list_uses_posting_date_and_file_number():
    from taxagent.sources.base import ListingSource
    row = ('<div class="views-row"><span>{d}</span><div class="d-flex"><p>CBDT has rescinded Notification S.O. 96(E) '
           'dated 7 January 2009, vide this notification. <a href="/files/{f}">Click here</a></p></div></div>')
    p1 = "<html><body>" + row.format(d="16-Dec-2026", f="Notification-No-165-2026.pdf") + "</body></html>"
    p2 = "<html><body>" + row.format(d="16-Dec-2026", f="Notification-No-165-2026.pdf") + \
         row.format(d="24-Apr-2026", f="Notification%20No.58_2026.pdf") + "</body></html>"
    f = DictFetcher({"https://p/news": p1.encode(), "https://p/news?page=%2C1": p2.encode()})
    src = ListingSource("t", f, ["https://p/news", "https://p/news?page=%2C1"], [r"\.pdf"], title_must_match="CBDT",
                        row_class="views-row", date_pattern=r"\b\d{2}-[A-Z][a-z]{2}-\d{4}\b")
    refs = list(src.discover())
    assert [r.external_id for r in refs] == ["Notification No. 165/2026", "Notification No. 58/2026"]   # no repeat
    assert [str(r.listed_date) for r in refs] == ["2026-12-16", "2026-04-24"]                           # not 2009


def test_blank_fields_in_faq_header_stay_blank():
    h = parse_faq_header("Form 99 - FAQs Name of form as per I.T. Rules, 1962 Form 35 Name of form as per I.T. Rules, 2026 "
                         "Corresponding section of I.T. Act, 1961 249 Corresponding section of I.T. Act, 2025 "
                         "Corresponding Rule of I.T. Rules, 1962 45 Corresponding Rule of I.T. Rules, 2026 "
                         "1. What is Form 99? Form 99 is ...")
    assert h["section_1961"] == "249" and h["section_2025"] == "" and h["rule_1962"] == "45" and h["rule_2026"] == ""
    assert h["form_2026"] == ""
