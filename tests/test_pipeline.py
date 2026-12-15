"""End-to-end pipeline tests against PostgreSQL + pgvector (offline AI mode)."""
import json

from taxagent.ai.llm import LLMClient
from taxagent.models import DocType
from taxagent.pipeline import Pipeline
from taxagent.sources.base import ListingSource

from .conftest import BASE


def _pipeline(settings, repo, fetcher):
    src = ListingSource("incometax_circulars", fetcher, [f"{BASE}/Pages/communications/circulars.aspx"],
                        [r"/communications/circular/", r"/communications/notification/"],
                        doc_type=DocType.CIRCULAR, download_dir=settings.download_dir)
    return Pipeline(settings, repo, LLMClient(settings), [src])


def test_full_run_then_rerun_then_amendment(settings, repo, fake_fetcher):
    p = _pipeline(settings, repo, fake_fetcher)
    st = p.run()
    assert st["status"] == "completed", st
    assert st["new"] == 3 and st["error"] == 0 and st["ocr_documents"] == 1

    docs = {r["document_number"]: r for r in repo.query("SELECT * FROM v_current_documents")}
    c = docs["Circular No. 99/2026"]
    assert c["doc_type"] == "circular"
    assert "12A" in c["section_references"] and "139(4A)" in c["section_references"]
    assert str(c["publication_date"]) == "2026-03-10"
    assert "charitable_trusts" in c["tax_categories"]
    n98 = docs["Notification No. 98/2026"]
    assert n98["doc_type"] == "notification" and n98["ocr_used"]
    assert str(n98["effective_date"]) == "2026-04-01"
    n97 = docs["Notification No. 97/2026"]
    assert "11UA" in repo.query("SELECT rule_references FROM document_metadata m JOIN documents d "
                                "ON d.current_version_id=m.version_id WHERE d.url LIKE %s",
                                ("%97-2026%",))[0]["rule_references"]
    assert n97["plain_summary"]

    # original bytes, embeddings, logs stored
    assert repo.query("SELECT count(*) n FROM document_versions WHERE original_content IS NOT NULL")[0]["n"] == 3
    assert repo.query("SELECT count(*) n FROM chunks WHERE embedding IS NOT NULL")[0]["n"] >= 6
    assert repo.query("SELECT count(*) n FROM processing_logs")[0]["n"] >= 4

    # Re-run: nothing changed
    st2 = p.run()
    assert st2["unchanged"] == 3 and st2["new"] == 0

    # The circular is amended at the same URL -> new version, old one kept
    fake_fetcher.routes[f"{BASE}/communications/circular/circular_99_2026.pdf"] = "circular_99_2026_v2.pdf"
    st3 = p.run()
    assert st3["changed"] == 1 and st3["unchanged"] == 2
    hist = repo.history(f"{BASE}/communications/circular/circular_99_2026.pdf")
    assert [h["version_no"] for h in hist] == [1, 2]
    assert [h["is_current"] for h in hist] == [False, True]
    assert hist[0]["superseded_at"] is not None and "added" in hist[1]["change_summary"]


def test_duplicate_content_under_new_url(settings, repo, fake_fetcher, routes):
    p = _pipeline(settings, repo, fake_fetcher)
    p.run()
    from taxagent.models import DocumentRef
    ref = DocumentRef(source="incometax_circulars", url=f"{BASE}/mirror/circular_99.pdf")
    fake_fetcher.routes[ref.url] = "circular_99_2026_v1.pdf"
    st = p.process_ref(p.sources[0], ref, repo.start_run("test", []))
    assert st["outcome"] == "duplicate"
    assert repo.stats()["duplicates"] == 1


def test_failures_are_logged_and_run_continues(settings, repo, fake_fetcher):
    del fake_fetcher.routes[f"{BASE}/communications/notification/notification_98_2026.pdf"]
    st = _pipeline(settings, repo, fake_fetcher).run()
    assert st["status"] == "completed_with_errors"
    assert st["new"] == 2 and st["error"] == 1
    logs = repo.query("SELECT stage, message FROM processing_logs WHERE level='error'")
    assert logs[0]["stage"] == "fetch" and "404" in logs[0]["message"]


def test_listing_unreachable_is_reported(settings, repo, fake_fetcher):
    fake_fetcher.routes.clear()
    st = _pipeline(settings, repo, fake_fetcher).run()
    assert "incometax_circulars" in st["source_errors"]


def test_semantic_search_and_review_queue(settings, repo, fake_fetcher):
    p = _pipeline(settings, repo, fake_fetcher)
    p.run()
    llm = LLMClient(settings)
    hits = repo.search(llm.embed(["due date audit report Form 10B charitable trust 12A"])[0], k=3)
    assert hits and hits[0]["document_number"] == "Circular No. 99/2026"
    hits = repo.search(llm.embed(["valuation rule 11UA merchant banker"])[0], k=3, doc_type="notification")
    assert hits[0]["document_number"] == "Notification No. 97/2026"
    statuses = {r["validation_status"] for r in repo.query("SELECT validation_status FROM summaries")}
    assert statuses <= {"passed", "needs_review", "failed"}
    q = repo.review_queue()
    if q:
        repo.set_review(q[0]["summary_id"], "approved", "tester", "checked against PDF")
        assert repo.query("SELECT review_status FROM summaries WHERE id=%s", (q[0]["summary_id"],))[0][
            "review_status"] == "approved"


def test_online_mode_with_mocked_openai(settings, repo, fake_fetcher, monkeypatch):
    """Simulates OpenAI responses (incl. a hallucination) to exercise the online code path."""
    settings.openai_api_key = "sk-test"
    llm = LLMClient(settings)

    def fake_chat(system, user, schema_hint=""):
        if "Classify this document" in user:
            return {"doc_type": "circular", "doc_type_confidence": 0.93, "document_number": "Circular No. 99/2026",
                    "tax_categories": ["charitable_trusts", "return_filing"],
                    "section_references": ["12A", "139(4A)", "999Z"],          # 999Z is hallucinated
                    "publication_date": "2026-03-10", "effective_date": "2026-03-10",
                    "assessment_years": ["2025-26"], "keywords": ["Form No. 10B"]}
        if "plain-language explanation" in user:
            return {"plain_summary": "CBDT has extended the due date for trusts and institutions to file the audit "
                                     "report in Form No. 10B for Assessment Year 2025-26 to 31 March 2026. It "
                                     "applies to trusts whose total income exceeds Rs. 5,00,000, provided the "
                                     "return is filed by the extended date. It does not apply where proceedings "
                                     "under section 148 have started.",
                    "key_points": ["Form 10B due date extended to 31 March 2026"],
                    "conditions": ["Return filed on or before the extended due date"],
                    "exceptions": ["Trusts facing section 148 proceedings"],
                    "evidence": ["has decided to extend the due date for furnishing the audit report in Form No. 10B"],
                    "model_confidence": 0.9}
        if "Check this AI summary" in user:
            return {"supported": True, "unsupported_claims": [], "misstatements": [], "omissions": [], "score": 0.95}
        return {}

    monkeypatch.setattr(llm, "chat_json", fake_chat)
    monkeypatch.setattr(llm, "embed", lambda texts: [[0.01] * settings.embedding_dim for _ in texts])
    src = ListingSource("incometax_circulars", fake_fetcher, [f"{BASE}/Pages/communications/circulars.aspx"],
                        [r"/communications/circular/"], doc_type=DocType.CIRCULAR)
    st = Pipeline(settings, repo, llm, [src]).run()
    assert st["new"] == 1
    row = repo.query("SELECT * FROM summaries")[0]
    assert row["model"] == settings.openai_model
    assert row["validation_status"] == "needs_review"               # because of 999Z
    assert any("999Z" in i for i in row["validation_issues"])
    assert row["validation_checks"]["llm_verification_score"] == 0.95
    assert json.loads(json.dumps(row["evidence"]))
