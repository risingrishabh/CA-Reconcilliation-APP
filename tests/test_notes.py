"""P7: plain-English notes (summary, CA action, who is affected, impact), the high-impact filter, the CA check label,
and the company worked example computed from the portal's own rates."""
import json
import re

from taxagent import handbook as hb
from taxagent import notes
from taxagent.ai.llm import LLMClient
from taxagent.pipeline import Pipeline

from .test_web import DictFetcher, _cbic_sources, _get, cbic_routes


def test_committed_notes_are_complete():
    data = json.loads(notes.PATH.read_text(encoding="utf-8"))["notes"]
    assert len(data) >= 60
    for url, n in data.items():
        assert url.startswith("https://"), url
        assert n["impact"] in notes.IMPACTS and n["applies_to"] and n["content_hash"]
        sentences = len(re.findall(r"(?<!No)(?<!\bS)(?<!cent)\.\"?\s+(?=[A-Z])", n["summary_plain"])) + 1
        assert sentences <= 3 and len(n["summary_plain"]) < 900, n["record_id"]   # 2-3 sentences
        assert len(n["ca_action"]) > 30, n["record_id"]
        assert all(t in notes.TAGS for t in n["applies_to"]), n["applies_to"]


def test_estimated_impact_from_title():
    assert notes.estimate("Notification No. 02/2026-Central Tax (Rate)", "Seeks to amend notification") == "high"
    assert notes.estimate("Circular No. 07/2026", "Extension of timelines for filing ITRs") == "high"
    assert notes.estimate("Notification No. 163/2026", "Specifies joint secretary (budget)") == "low"
    assert notes.estimate("Notification No. 139/2026", "Income-tax (Eighth Amendment) Rules") == "medium"


def test_note_state_and_ca_label(tmp_path, monkeypatch):
    p = tmp_path / "notes.json"
    p.write_text(json.dumps({"notes": {"https://x/n1.pdf": {"content_hash": "h1", "impact": "high", "applies_to": ["exporter"],
                                                             "summary_plain": "S.", "ca_action": "Do it."}}}))
    monkeypatch.setattr(notes, "PATH", p)
    row = {"url": "https://x/n1.pdf", "content_hash": "h1", "title": "Specifies an officer"}
    assert notes.for_row(row)["label"] == "AI summary, not yet checked by a CA"
    signed = notes.for_row({**row, "reviewer": "CA Mehta", "verified_hash": "h1", "verified_at": "2026-12-17"})
    assert signed["label"] == "AI summary, checked by CA (CA Mehta) on 2026-12-17"
    changed = notes.for_row({**row, "content_hash": "h2"})
    assert changed["state"] == "changed" and "Source changed" in changed["label"]
    other = notes.for_row({"url": "https://x/other.pdf", "content_hash": "z", "title": "Specifies an officer"})
    assert other == {"impact": "low", "impact_basis": "estimated"}


def test_company_example_uses_portal_rates_and_hides_when_they_change():
    page = " ".join(p for _, p in hb.EXAMPLE_RATES.values())
    ex = hb.company_example(page.replace("₹ ", "₹"))           # spacing / rupee sign do not matter
    totals = ex["rows"][-1]
    assert totals == ["Total", "Rs 1,39,10,000", "Rs 1,50,22,800", "Rs 1,25,84,000"]
    assert "MAT is payable: Rs 1,50,22,800" in ex["result"] and "Difference: Rs 24,38,800" in ex["result"]
    gone = hb.company_example(page.replace("@ 4%", "@ 5%"))
    assert gone == {"missing": ["Health and Education cess @ 4%"]}
    assert hb._inr(1234567) == "Rs 12,34,567" and hb._inr(999) == "Rs 999"


def test_notes_on_pages_feed_filter_and_records(settings, repo, tmp_path, monkeypatch):
    from taxagent import verify
    from taxagent.web import page_updates_static
    Pipeline(settings, repo, LLMClient(settings), _cbic_sources(DictFetcher(cbic_routes()))).run()
    n = repo.query("""SELECT c.document_id, c.url, v.content_hash FROM v_current_documents c
                      JOIN document_versions v ON v.id = c.version_id WHERE c.document_number=%s""",
                   ("Notification No. 08/2026-Central Tax",))[0]
    p = tmp_path / "notes.json"
    note = {"content_hash": n["content_hash"], "impact": "high", "applies_to": ["gst-registered"],
            "effective_date": "2026-12-01", "summary_plain": "Portal cancels registration when returns are filed.",
            "ca_action": "File all returns before applying to cancel."}
    p.write_text(json.dumps({"notes": {n["url"]: note}}))
    monkeypatch.setattr(notes, "PATH", p)

    _, _, html, _ = _get(repo, settings, f"/doc/{n['document_id']}")
    assert "Plain-English note" in html and "File all returns before applying to cancel." in html
    assert "AI summary, not yet checked by a CA" in html and "GST registered persons" in html
    assert "High impact" in html and "effective 01 Dec 2026" in html

    _, _, html, _ = _get(repo, settings, "/updates?impact=high")
    assert "Notification No. 08/2026-Central Tax" in html and "High impact only" in html
    high = {i for i, v in notes.impact_map(repo).items() if v["impact"] == "high"}
    listed = {int(i) for i in re.findall(r'href="/doc/(\d+)"', html)}
    assert listed and listed <= high

    static = page_updates_static(repo, {}).decode()
    data = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', static, re.S).group(1))
    assert next(r for r in data if r["id"] == n["document_id"])["imp"] == "high"
    assert all(r["imp"] in notes.IMPACTS for r in data) and 'name="impact"' in static

    rec = next(r for r in verify.records(repo) if r["document_id"] == n["document_id"])
    assert rec["impact"] == "high" and rec["ca_action"] == note["ca_action"] and rec["applies_to"] == ["gst-registered"]
    assert rec["effective_date"] == "2026-12-01" and rec["summary_checked"] == "AI summary, not yet checked by a CA"

    verify.mark_verified(repo, n["document_id"], "CA Test")
    _, _, html, _ = _get(repo, settings, f"/doc/{n['document_id']}")
    assert "AI summary, checked by CA (CA Test) on" in html

    p.write_text(json.dumps({"notes": {n["url"]: {**note, "content_hash": "older"}}}))
    _, _, html, _ = _get(repo, settings, f"/doc/{n['document_id']}")
    assert "Source changed since this note was written" in html and note["ca_action"] not in html
