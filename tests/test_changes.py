"""P6: amendment history, superseded / rescinded links, the weekly change list, RSS and the digest."""
from datetime import date, datetime, timezone

from taxagent import changes as ch

from .test_web import _get

AMEND = """G.S.R. 123(E).— In exercise of the powers conferred by section 164 of the Central Goods and Services Tax Act,
2017, the Central Government hereby makes the following rules further to amend the Central Goods and Services Tax
Rules, 2017, namely:— 1. Short title. 2. In the Central Goods and Services Tax Rules, 2017 (hereinafter referred to as
the said rules), in rule 59, in sub-rule (6), for the words "for preceding two months", the words "for the preceding
month" shall be substituted; 3. In the said rules, after rule 31C, the following rule shall be inserted, namely:—
"31D. Value of supply in case of online money gaming."; 4. In the said rules, in rule 36, sub-rule (4) shall be
omitted. [F. No. CBIC-20006/1/2021-GST]"""


def test_parse_amendments():
    out = ch.amendments_in(AMEND)
    units = {a["unit"]: a for a in out}
    assert all(a["law"] == "Central Goods and Services Tax Rules, 2017" for a in out)
    sub = units["Rule 59"]["changes"][0]
    assert sub == {"kind": "substituted", "old": "for preceding two months", "new": "for the preceding month"}
    assert any(c["kind"] == "inserted" and c["new"].startswith("31D.") for a in out for c in a["changes"])
    assert any(c["kind"] == "omitted" for a in out for c in a["changes"])
    diff = ch.side_by_side(sub["old"], sub["new"])
    assert ("equal", "for", "for") in diff and any(op == "replace" for op, *_ in diff)


def test_notification_numbers():
    assert ch.num_key("Notification No. 01/2017-Central Tax (Rate)", "gst") == ("gst", 1, 2017, "Central Tax (Rate)")
    assert ch.num_key("No.20/2018-CT", "gst") == ("gst", 20, 2018, "Central Tax")
    assert ch.num_key("number 27/2022", "gst", "Integrated Tax") == ("gst", 27, 2022, "Integrated Tax")
    assert ch.first_sentence("Notice No. 5 is out. Second.") == "Notice No. 5 is out."


def test_feeds_and_digest():
    at = datetime(2026, 12, 15, 10, tzinfo=timezone.utc)
    items = [{"kind": "new", "document_id": 7, "document_number": "Notification No. 5/2026", "law_domain": "gst",
              "at": at, "line": "New. Amends rule 59.", "publication_date": date(2026, 12, 14)},
             {"kind": "import", "law_domain": "gst", "source": "x", "count": 3, "line": "First import: 3 records."}]
    xml = ch.rss(items, lambda i: f"https://e.test/doc-{i}.html", "https://e.test/")
    assert "<rss" in xml and "doc-7.html" in xml and xml.count("<item>") == 1
    md = ch.digest_md([(date(2026, 12, 14), {"gst": items})], {"gst": "GST"}, lambda i: f"doc-{i}.html")
    assert "## Week of 14 Dec 2026" in md and "[Notification No. 5/2026](doc-7.html)" in md


def test_change_pages(settings, repo):
    for path in ("/changes", "/amendments"):
        status, _, html, _ = _get(repo, settings, path)
        assert status == 200 and "What changed" in html
    status, ctype, body, _ = _get(repo, settings, "/changes.xml")
    assert status == 200 and "rss" in ctype and b"<rss" in body
    status, ctype, body, _ = _get(repo, settings, "/digest.md")
    assert status == 200 and body.startswith(b"# Tax Law Library")
