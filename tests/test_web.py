"""Results viewer: every page renders from a real pipeline run (offline AI mode)."""
from taxagent.ai.llm import LLMClient

from .test_pipeline import _pipeline


def _get(repo, settings, path):
    from taxagent.web import handle
    llm = LLMClient(settings)
    status, ctype, body, headers = handle(path, repo, lambda q: llm.embed([q])[0])
    return status, ctype, body.decode("utf-8") if ctype.startswith("text/html") else body, headers


def test_pages_render_pipeline_results(settings, repo, fake_fetcher):
    _pipeline(settings, repo, fake_fetcher).run()

    st, _, html, _ = _get(repo, settings, "/")
    assert st == 200
    for n in ("Circular No. 99/2026", "Notification No. 97/2026", "Notification No. 98/2026"):
        assert n in html
    assert "12A(1)" in html and "badge b-" in html

    st, _, html, _ = _get(repo, settings, "/?type=notification")
    assert st == 200 and "Notification No. 97/2026" in html and "Circular No. 99/2026" not in html

    doc_id = repo.query("SELECT document_id FROM v_current_documents WHERE document_number=%s",
                        ("Circular No. 99/2026",))[0]["document_id"]
    st, _, html, _ = _get(repo, settings, f"/doc/{doc_id}")
    assert st == 200
    assert "Form No. 10B" in html                       # summary / extracted text
    assert "Extracted metadata" in html and "Version history" in html and "Validation" in html

    st, ctype, body, headers = _get(repo, settings, f"/doc/{doc_id}/original")
    assert st == 200 and ctype == "application/pdf" and body[:4] == b"%PDF"
    assert headers["Content-Security-Policy"] == "sandbox"

    st, _, html, _ = _get(repo, settings, "/search?q=due+date+audit+report+Form+10B+charitable+trust")
    assert st == 200 and "Circular No. 99/2026" in html

    for path in ("/review", "/runs"):
        st, _, html, _ = _get(repo, settings, path)
        assert st == 200
    assert _get(repo, settings, "/doc/999999")[0] == 404
    assert _get(repo, settings, "/nope")[0] == 404


def test_values_are_html_escaped(settings, repo, fake_fetcher):
    _pipeline(settings, repo, fake_fetcher).run()
    repo.query("UPDATE document_metadata SET title='<script>alert(1)</script>' RETURNING version_id")
    repo.conn.commit()
    _, _, html, _ = _get(repo, settings, "/")
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
