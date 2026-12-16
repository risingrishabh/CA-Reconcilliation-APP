"""Verification and trust (P8): records in the common schema, the CA's sign-off, source changes sending a record
back for review, link and hash checks, and the Source health page."""
import hashlib
import json
from contextlib import contextmanager

import pytest

from taxagent import verify, web
from taxagent.ai.llm import LLMClient
from taxagent.pipeline import Pipeline

from .test_web import DictFetcher, _cbic_sources, _get, _it_sources, cbic_routes, itportal_routes


def _sync(settings, repo, routes=None):
    f = DictFetcher(routes or {**cbic_routes(), **itportal_routes()})
    Pipeline(settings, repo, LLMClient(settings), [*_cbic_sources(f), *_it_sources(f)]).run()
    return f


class _Resp:
    def __init__(self, url, status, content=b""):
        self.url, self.status_code, self.content = url, status, content

    def close(self):
        pass


class LinkFetcher:
    """Stands in for Fetcher in check_links: answers from a dict of url -> (status, body)."""

    def __init__(self, answers, robots_block=()):
        self.answers, self.robots_block = answers, set(robots_block)
        self.s = type("S", (), {"http_timeout": 5})()
        self.session = self
        self.calls = []

    def allowed_by_robots(self, url):
        return url not in self.robots_block

    def _throttle(self, url):
        pass

    def head(self, url, **kw):
        self.calls.append(("HEAD", url))
        st, body = self.answers.get(url, (404, b""))
        return _Resp(url, st, body)

    def get(self, url, **kw):
        self.calls.append(("GET", url))
        st, body = self.answers.get(url, (404, b""))
        return _Resp(url, st, body)


def test_every_record_has_the_schema_fields_and_starts_unverified(settings, repo):
    _sync(settings, repo)
    recs = verify.records(repo)
    assert recs and len({r["id"] for r in recs}) == len(recs)                 # stable, unique ids
    need = ["id", "law", "type", "number", "title", "issued_by", "issue_date", "effective_date", "act_version",
            "sections", "rules", "forms", "applies_to", "summary_plain", "ca_action", "amends", "superseded_by",
            "status", "source_url", "source_pdf_hash", "language", "last_checked"]
    for r in recs:
        assert all(k in r for k in need), r
        assert r["source_url"].startswith("https://") and "#" not in r["source_url"]   # the official file itself
        assert r["last_checked"] and r["status"] == "unverified"
    n = next(r for r in recs if r["number"] == "Notification No. 08/2026-Central Tax")
    assert n["id"] == "cbic-notification-08-2026-central-tax" and n["law"] == "gst" and n["issue_date"] == "2026-11-25"
    assert n["source_url"].endswith(".pdf") and len(n["source_pdf_hash"]) == 64 and n["act_version"] == "CGST Act 2017"
    itr = next(r for r in recs if r["type"] == "form")
    assert itr["law"] == "income-tax" and itr["applies_to"]
    dates = [r["issue_date"] for r in recs if r["issue_date"]]
    assert dates == sorted(dates, reverse=True)                                 # newest first


def test_sign_off_and_source_change_sends_record_back(settings, repo):
    f = _sync(settings, repo)
    doc = repo.query("SELECT document_id FROM v_current_documents WHERE document_number LIKE 'Notification No. 08%%'")[0]["document_id"]
    with pytest.raises(ValueError):
        verify.mark_verified(repo, doc, "CA Test", status="valid")              # not a schema status
    with pytest.raises(ValueError):
        verify.mark_verified(repo, doc, "  ")                                     # reviewer required
    verify.mark_verified(repo, doc, "CA Test", notes="matches the PDF")
    r = verify.records(repo, document_id=doc)[0]
    assert r["status"] == "in-force" and r["verified_by"] == "CA Test" and r["verification"].startswith("verified")

    # The official PDF changes: the next sync stores a new version, and the record is unverified again.
    from .test_web import GST_BODY, _pdf_json
    pdf_url = r["source_url"]
    f.routes[pdf_url] = _pdf_json(["Notification No. 08/2026-Central Tax, New Delhi, the 25th November, 2026",
                                   *GST_BODY, "In the said notification, the figure 30 is substituted by 45."])
    with repo.conn.cursor() as cur:                                            # force the re-download
        cur.execute("UPDATE documents SET listing_fingerprint=NULL WHERE id=%s", (doc,))
    repo.conn.commit()
    Pipeline(settings, repo, LLMClient(settings), [*_cbic_sources(f), *_it_sources(f)]).run()
    r2 = verify.records(repo, document_id=doc)[0]
    assert r2["source_pdf_hash"] != r["source_pdf_hash"]
    assert r2["status"] == "unverified" and "changed" in r2["verification"]
    q = _get(repo, settings, "/review")[2]
    assert "source changed since verification" in q
    assert q.index("source changed since verification") < q.index("not yet verified by a CA")   # changed first


def test_link_and_hash_checks_and_health_page(settings, repo):
    _sync(settings, repo)
    recs = verify.records(repo)
    pdfs = [r for r in recs if r["source_url"].endswith(".pdf")]
    assert len(pdfs) >= 2
    good, broken = pdfs[0], pdfs[1]
    stored = {r["document_id"]: r["source_pdf_hash"] for r in recs}
    answers = {r["source_url"]: (200, b"") for r in recs}
    answers[broken["source_url"]] = (404, b"")
    lf = LinkFetcher(answers, robots_block=[recs[-1]["source_url"]] if recs[-1] not in (good, broken) else [])
    counts = verify.check_links(repo, lf)
    assert counts["broken"] == 1 and counts["ok"] >= 1 and all(m == "HEAD" for m, _ in lf.calls)
    assert len({u for _, u in lf.calls}) == len(lf.calls)                       # each link once (ITR page shared)
    h = verify.health(repo)
    assert [p["document_id"] for p in h["problems"] if p["result"] == "broken"] == [broken["document_id"]]
    page = _get(repo, settings, "/health")[2]
    assert "Source health" in page and "Links that need attention" in page and broken["source_url"][:60] in page
    assert "Disclaimer" in page and "check the official source" in page

    # Hash check: the served file differs from the stored copy -> flagged, and the record cannot be signed off
    answers = {r["source_url"]: (200, b"same") for r in recs}
    lf = LinkFetcher(answers)
    counts = verify.check_links(repo, lf, with_hash=True)
    assert counts["hash_changed"] == len([r for r in recs if r["source_url"].endswith(".pdf")])
    assert all(m == "GET" for m, _ in lf.calls)
    r = verify.records(repo, document_id=good["document_id"])[0]
    assert r["status"] == "unverified"
    with pytest.raises(ValueError, match="changed"):
        verify.mark_verified(repo, good["document_id"], "CA Test")
    assert hashlib.sha256(b"same").hexdigest() != stored[good["document_id"]]


def test_verify_api_and_document_page(settings, repo):
    _sync(settings, repo)
    doc = repo.query("SELECT document_id FROM v_current_documents WHERE doc_type='notification' LIMIT 1")[0]["document_id"]
    page = _get(repo, settings, f"/doc/{doc}")[2]
    assert "Last checked" in page and "not yet verified by a CA" in page and "Mark verified" in page

    @contextmanager
    def factory():
        yield repo
    ok = {"X-Requested-With": "taxagent", "Origin": "http://127.0.0.1:8000", "Host": "127.0.0.1:8000"}
    sync = web.SyncManager(settings, runner=lambda *a: {})
    body = json.dumps({"id": doc, "reviewer": "CA Test", "status": "superseded", "superseded_by": "09/2026"}).encode()
    assert web.handle_api("POST", "/api/verify", dict(ok, Origin="https://evil.example"), sync, factory, body)[0] == 403
    st, _, out, _ = web.handle_api("POST", "/api/verify", ok, sync, factory, body)
    assert st == 200 and json.loads(out)["ok"]
    r = verify.records(repo, document_id=doc)[0]
    assert r["status"] == "superseded" and r["superseded_by"] == "09/2026"
    page = _get(repo, settings, f"/doc/{doc}")[2]
    assert "verified by CA Test" in page and "Superseded by" in page
    bad = json.dumps({"id": doc, "reviewer": ""}).encode()
    assert web.handle_api("POST", "/api/verify", ok, sync, factory, bad)[0] == 400


def test_static_site_has_health_page_and_records(settings, repo, tmp_path):
    from taxagent.export import export_site
    _sync(settings, repo)
    export_site(repo, tmp_path / "site")
    site = tmp_path / "site"
    recs = json.loads((site / "records.json").read_text(encoding="utf-8"))
    assert recs and all(r["source_url"] and r["last_checked"] for r in recs)
    h = (site / "health.html").read_text(encoding="utf-8")
    assert 'href="records.json"' in h and "Mark verified" not in h
    idx = (site / "index.html").read_text(encoding="utf-8")
    assert 'href="health.html"' in idx and "Disclaimer" in idx
    doc = next(site.glob("doc-*.html")).read_text(encoding="utf-8")
    assert "Last checked" in doc and "Mark verified" not in doc and "/api/verify" not in doc
