"""P3: GSTN advisories, GST Council meetings and links, GSTAT, the GST rate finder, the returns guide and thresholds."""
import json

from taxagent import gstcouncil, gstguide, gstrates
from taxagent.ai.llm import LLMClient
from taxagent.pipeline import Pipeline
from taxagent.sources.gstportal import COUNCIL, GSTAT, GSTN, GstatSource, GstCouncilSource, GstnNewsSource, parse_meetings

from .test_web import DictFetcher, _get

PRINCIPAL = """NOTIFICATION NO. 9/2025-Central Tax (Rate) the rate of central tax of- (i) 2.5 per cent. in respect of goods
specified in Schedule I; (ii) 9 per cent. in respect of goods specified in Schedule II; (iii) 20 per cent. in respect of goods
specified in Schedule III; appended to this notification.
Schedule I – 2.5%
S. No. Chapter/Heading/Subheading/Tariff item Description of goods (1) (2) (3)
1. 0101 21 00, 0101 29 Live horses
2. 0402 Milk and cream, concentrated or containing added sugar
Explanation.- This entry covers 1 kg packs.
3. 2202 99 21 Fruit pulp based drinks
Schedule II – 9 %
(1) (2) (3)
1. 8703 Motor cars of 1200 cc
2. 2403 Other manufactured tobacco
Schedule III– 20%
(1) (2) (3)
1. 2402 Cigarettes
Explanation.— For the purposes of this notification, "tariff item" means 2.
2. This notification shall come into force with effect from the 22nd day of September, 2025."""

AMEND = """hereby makes the following amendments in the notification No. 9/2025- Central Tax (Rate), namely— In the said
notification, - (a) in Schedule I – 2.5%, (i) against S. No. 3, for the entry in column (2), the entry "2202 99 21, 2202 99 29"
shall be substituted; (b) in the Schedule II – 9%, after S. No. 1 and the entries relating thereto, the following serial number
and entries shall be inserted, namely: - "1A. 2403 19 21 Biris"; (c) the Schedule III – 20%, and the entries relating thereto
shall be omitted. 2. This notification shall come into force on the 1st day of February, 2026."""


def test_rate_schedules_and_amendments():
    sch = gstrates.parse_schedules(PRINCIPAL)
    assert {k: v["rate"] for k, v in sch.items()} == {"I": 2.5, "II": 9.0, "III": 20.0}
    assert [e["sno"] for e in sch["I"]["entries"]] == ["1", "2", "3"]      # the inner Explanation does not end Schedule I
    assert sch["I"]["entries"][0]["codes"] == "0101 21 00, 0101 29"
    assert gstrates.code_keys("0101 21 00, 0101 29") == ["01012100", "010129"]
    actions, unknown = gstrates.parse_amendment(AMEND)
    assert [a["op"] for a in actions] == ["substitute", "insert", "omit_schedule"] and not unknown
    note = {"notification": "19/2025-Central Tax (Rate)", "document_id": 9, "issued": "2025-12-31", "in_force": "2026-02-01"}
    assert gstrates.apply(sch, actions, note) == []
    assert sch["I"]["entries"][2]["codes"] == "2202 99 21, 2202 99 29"
    assert sch["I"]["entries"][2]["history"][0]["before"] == "2202 99 21"
    assert [e["sno"] for e in sch["II"]["entries"]] == ["1", "1A", "2"]
    assert all(e.get("omitted") for e in sch["III"]["entries"])


def test_rate_search_by_hsn_and_words():
    ix = {"entries": [
        {"schedule": "Schedule II", "sno": "1", "codes": "8703", "keys": ["8703"], "description": "Motor cars", "gst": 18.0},
        {"schedule": "Schedule I", "sno": "2", "codes": "87", "keys": ["87"], "description": "Tractors", "gst": 5.0},
        {"schedule": "Schedule I", "sno": "3", "codes": "0402", "keys": ["0402"], "description": "Milk", "gst": 5.0}],
        "old": {"entries": [{"codes": "8703", "keys": ["8703"], "description": "Motor cars", "gst": 28.0}]}}
    res = gstrates.search(ix, "8703 21 10")
    assert [e["codes"] for e in res["entries"]] == ["8703", "87"]          # most specific heading first
    assert res["old"][0]["gst"] == 28.0
    assert [e["codes"] for e in gstrates.search(ix, "milk")["entries"]] == ["0402"]


def test_council_recommendations_and_matching():
    pr = ("Recommendations of the 57th Meeting GST Council recommends removal of arrest provisions under GST "
          "GST Council recommends simplified GST registration for small sellers on e-commerce platforms "
          "Posted On: 08 OCT 2026 7:03PM by PIB Delhi The 57 Meeting of the GST Council was held today")
    recs = gstcouncil.recommendations(pr)
    assert recs == ["GST Council recommends removal of arrest provisions under GST",
                    "GST Council recommends simplified GST registration for small sellers on e-commerce platforms"]
    kw = gstcouncil.keywords(recs[1])
    assert "sellers" in kw and "council" not in kw
    near = "rule 14b provides a simplified gst registration mechanism for small sellers on e-commerce"
    far = "simplified " + "x " * 400 + " sellers"
    assert set(gstcouncil._near(near, kw)) >= {"simplified", "registration", "sellers"}
    assert len(gstcouncil._near(far, kw)) == 1


def test_meetings_table_parser():
    html = ("<table><tr><th>Meetings</th></tr><tr><td>56th GST Council Meeting</td><td>03-Sep-2025</td><td>New Delhi</td>"
            "<td><a href='/sites/default/files/Agenda/a56.pdf'>Agenda</a></td>"
            "<td><a href='/sites/default/files/Minutes/minutes_56th_gstcm.pdf'>Minutes</a></td></tr></table>")
    (m,) = parse_meetings(html)
    assert m["number"] == 56 and str(m["date"]) == "2025-09-03" and m["venue"] == "New Delhi"
    assert m["minutes"] == f"{COUNCIL}/sites/default/files/Minutes/minutes_56th_gstcm.pdf"


def _gst_routes():
    latest = {"data": [{"id": 694, "title": "Advisory on IMS", "module": "Returns", "content": "<p>IMS changes for GSTR-3B.</p>",
                        "date": "01/12/2026"}]}
    old = {i: {"data": [{"title": f"Advisory {i}", "content": f"<p>Text {i}</p>", "date": d}]}
           for i, d in [(693, "10/11/2026"), (692, "01/04/2025"), (691, "31/03/2025")]}
    routes = {f"{GSTN}/fomessage/newsupdates": json.dumps(latest).encode(),
              **{f"{GSTN}/fomessage/newsupdates/{i}": json.dumps(v).encode() for i, v in old.items()},
              f"{COUNCIL}/en/gst-council-meeting": (
                  "<table><tr><td>56th GST Council Meeting</td><td>03-Sep-2025</td><td>New Delhi</td><td></td>"
                  "<td><a href='/m56.pdf'>x</a></td></tr></table>").encode(),
              f"{COUNCIL}/en/gst-council-meeting?page=1": b"<table></table>",
              f"{GSTAT}/": b"<a href='/uploads/navigations/1GSTAT(Procedure)Rules2025.pdf'>GSTAT Procedure Rules 2025</a>",
              f"{GSTAT}/sop": b"<table></table>"}
    return routes


def test_sources_discover(tmp_path):
    f = DictFetcher(_gst_routes())
    refs = list(GstnNewsSource("gstn_advisories", f, cache_dir=tmp_path).discover())
    assert [r.external_id for r in refs] == ["GSTN advisory 694", "GSTN advisory 693", "GSTN advisory 692"]   # since 1 Apr 2025
    assert refs[0].hint_doc_type.value == "advisory" and refs[0].category == "GSTN advisory: Returns"
    assert (tmp_path / "gstn_news.json").exists()
    f.calls.clear()
    list(GstnNewsSource("gstn_advisories", f, cache_dir=tmp_path).discover())
    assert f.calls == [f"{GSTN}/fomessage/newsupdates"]                    # older items come from the cache
    (m,) = GstCouncilSource("gst_council_meetings", f).discover()
    assert m.title == "56th GST Council Meeting" and m.extra["minutes"] == f"{COUNCIL}/m56.pdf"
    (r,) = GstatSource("gstat", f).discover()
    assert r.hint_doc_type.value == "rule" and r.category == "GSTAT rules"


def test_returns_guide_facts_cite_sources():
    for r in gstguide.RETURNS:
        for f in [r["who"], r["frequency"], *r["due"], *r["late_fee"]]:
            assert (f["src"] is None) == (f["quote"] is None), (r["form"], f["value"])
    assert len(gstguide.RETURNS) == 13 and len(gstguide.THRESHOLDS) == 9

    class Repo:
        def query(self, sql, args):
            return [{"document_id": 6, "document_number": None, "title": "CGST Act", "url": "u", "publication_date": None,
                     "clean_text": "a late fee of one hundred rupees for every day during which such failure  continues"}]
    c = {}
    ok = gstguide.check(Repo(), gstguide.F("x", gstguide.ACT, "one hundred rupees for every day"), c)
    bad = gstguide.check(Repo(), gstguide.F("x", gstguide.ACT, "two hundred rupees"), c)
    none = gstguide.check(Repo(), gstguide.F("x"), c)
    assert (ok["state"], bad["state"], none["state"]) == ("verified", "unverified", "unverified")


def test_advisories_in_feed_and_gst_page(settings, repo, tmp_path):
    f = DictFetcher(_gst_routes())
    srcs = [GstnNewsSource("gstn_advisories", f, cache_dir=tmp_path), GstCouncilSource("gst_council_meetings", f)]
    Pipeline(settings, repo, LLMClient(settings), srcs).run()
    rows = repo.query("SELECT doc_type, document_number FROM v_current_documents ORDER BY document_number")
    assert sum(r["doc_type"] == "advisory" for r in rows) == 3 and any(r["doc_type"] == "meeting" for r in rows)
    status, _, html, _ = _get(repo, settings, "/updates?type=advisory")
    assert status == 200 and html.count('class="badge t-advisory">GSTN advisory') == 3
    status, _, html, _ = _get(repo, settings, "/gst")
    assert status == 200 and "Rate finder (goods)" in html and "GSTR-9C" in html and "56th GST Council meeting" in html
    assert "unverified" in html                       # no Act / Rules in this test library: facts cannot be checked


def test_rate_entries_survive_lowercase_chapter_and_inner_explanations():
    text = ("Schedule I – 2.5% (1) (2) (3) 1. 8907 Floating structures 2. Any chapter Parts of goods of heading 8901 "
            "3. 90 Coronary stents 4. 9018 Medical instruments Explanation.- For the purposes of this notification, x.")
    assert [e["sno"] for e in gstrates.parse_schedules(text)["I"]["entries"]] == ["1", "2", "3", "4"]
    nil = ("(1) (2) (3) 1. 1209 Seeds for sowing. Explanation: This entry does not cover seeds for other use "
           "2. 1210 Hop cones Explanation.- (i) definitions")
    assert [e["sno"] for e in gstrates.parse_entries(gstrates._exempt_table(nil))] == ["1", "2"]


def test_static_gst_page_keeps_rate_finder_links(settings, repo, tmp_path):
    from taxagent.export import Exporter
    from taxagent.web import STATIC
    ex = Exporter(repo, tmp_path)
    STATIC["on"] = True
    try:
        _, body = ex.render("/gst", {})
    finally:
        STATIC["on"] = False
    html = ex.rewrite(body.decode())
    assert "'<a hr'+'ef=\"'+(window.STATIC_SITE?'doc-'+id+'.html'" in html     # the script's link is left as written
