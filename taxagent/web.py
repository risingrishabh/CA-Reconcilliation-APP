"""Read-only results viewer on localhost:  python -m taxagent web   ->  http://127.0.0.1:8000

Standard library only (http.server). Pages:
  /                 documents with metadata, validation status and summary; filter by type / category
  /doc/<id>         one document: metadata, summary, validation checks, extracted text, version history
  /doc/<id>/original  the downloaded PDF / HTML as it was collected
  /search?q=...     semantic search (same embeddings as the `search` command)
  /review           human-review queue
  /runs             collection runs and their statistics
The viewer only reads; approving or rejecting reviews stays in the `review` command.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

log = logging.getLogger(__name__)

Response = tuple[int, str, bytes, dict[str, str]]


# ------------------------------------------------------------------ helpers
def _e(v: Any) -> str:
    return "" if v is None else escape(str(v))


def _list(items) -> list:
    if not items:
        return []
    if isinstance(items, str):
        try:
            items = json.loads(items)
        except ValueError:
            return [items]
    return list(items) if isinstance(items, (list, tuple)) else [items]


def _chips(items, cls: str = "chip") -> str:
    return " ".join(f'<span class="{cls}">{_e(i)}</span>' for i in _list(items)) or '<span class="muted">-</span>'


def _badge(status: str | None) -> str:
    s = status or "none"
    return f'<span class="badge b-{escape(s)}">{escape(s.replace("_", " "))}</span>'


def _score(v) -> str:
    return "" if v is None else f"{float(v):.2f}"


def _bullets(items) -> str:
    vals = _list(items)
    if not vals:
        return '<p class="muted">None</p>'
    out = []
    for i in vals:
        if isinstance(i, dict):
            i = "; ".join(f"{k}: {v}" for k, v in i.items())
        out.append(f"<li>{_e(i)}</li>")
    return "<ul>" + "".join(out) + "</ul>"


CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1d2430;--muted:#6b7280;--line:#e5e7eb;--accent:#1f5fbf}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
header{background:#14213d;color:#fff;padding:12px 28px;display:flex;gap:28px;align-items:center;flex-wrap:wrap}
header b{font-size:17px}header a{color:#cfd8ea;text-decoration:none}header a.on,header a:hover{color:#fff}
header form{margin-left:auto}header input{padding:6px 10px;border-radius:6px;border:0;width:260px}
main{max-width:1200px;margin:24px auto;padding:0 20px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:18px 20px;margin-bottom:18px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:0 0 10px}h3{font-size:14px;margin:14px 0 6px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:18px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 16px}.stat div{font-size:24px;font-weight:600}.stat span{color:var(--muted);font-size:13px}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:9px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;text-transform:uppercase;color:var(--muted);letter-spacing:.04em}tr:hover td{background:#fafbfc}
a{color:var(--accent)}.muted{color:var(--muted)}.small{font-size:13px}
.chip{display:inline-block;background:#eef2f8;border-radius:5px;padding:0 7px;margin:1px 0;font-size:13px}
.cat{background:#eaf6ef}.badge{display:inline-block;border-radius:999px;padding:1px 10px;font-size:12px;font-weight:600;white-space:nowrap}
.b-passed,.b-approved{background:#dcf5e3;color:#11643a}.b-needs_review,.b-pending{background:#fff1cc;color:#7a5200}
.b-failed,.b-rejected{background:#fde0e0;color:#962020}.b-not_required,.b-none{background:#eceff3;color:#4b5563}
dl{display:grid;grid-template-columns:200px 1fr;gap:6px 16px;margin:0}dt{color:var(--muted)}dd{margin:0}
pre{white-space:pre-wrap;background:#f8f9fb;border:1px solid var(--line);border-radius:8px;padding:14px;max-height:520px;overflow:auto;font-size:13px}
.filters{display:flex;gap:10px;align-items:center;margin-bottom:12px;flex-wrap:wrap}select,button{padding:5px 8px;border-radius:6px;border:1px solid var(--line);background:#fff}
.summary{font-size:15.5px}.ok{color:#11643a}.bad{color:#962020}blockquote{margin:6px 0;padding:4px 12px;border-left:3px solid var(--line);color:#374151}
"""


def _page(title: str, body: str, active: str = "", q: str = "") -> bytes:
    nav = "".join(f'<a href="{h}"{" class=on" if active == k else ""}>{t}</a>'
                  for k, h, t in [("docs", "/", "Documents"), ("review", "/review", "Review queue"),
                                  ("runs", "/runs", "Runs")])
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{_e(title)} - Tax Research Agent</title>
<style>{CSS}</style></head><body><header><b>Tax Research Agent</b>{nav}
<form action="/search"><input name="q" value="{_e(q)}" placeholder="Search documents..." aria-label="Search"></form></header>
<main>{body}</main></body></html>""".encode("utf-8")


def _html(title: str, body: str, active: str = "", q: str = "", status: int = 200) -> Response:
    return status, "text/html; charset=utf-8", _page(title, body, active, q), {}


# -------------------------------------------------------------------- pages
def page_index(repo, params: dict) -> Response:
    st = repo.stats()
    doc_type = params.get("type") or None
    category = params.get("category") or None
    where, args = [], []
    if doc_type:
        where.append("doc_type=%s"); args.append(doc_type)
    if category:
        where.append("%s = ANY(tax_categories)"); args.append(category)
    rows = repo.query("SELECT * FROM v_current_documents" + (" WHERE " + " AND ".join(where) if where else "")
                      + " ORDER BY publication_date DESC NULLS LAST, document_id DESC", tuple(args))
    types = [r["doc_type"] for r in repo.query(
        "SELECT DISTINCT doc_type FROM v_current_documents WHERE doc_type IS NOT NULL ORDER BY 1")]
    cats = [r["c"] for r in repo.query(
        "SELECT DISTINCT unnest(tax_categories) c FROM v_current_documents ORDER BY 1")]
    last = repo.query("SELECT id, status, finished_at FROM processing_runs ORDER BY id DESC LIMIT 1")

    def opts(vals, cur):
        return '<option value="">All</option>' + "".join(
            f'<option value="{_e(v)}"{" selected" if v == cur else ""}>{_e(v)}</option>' for v in vals)

    stats = "".join(f'<div class="stat"><div>{_e(v)}</div><span>{_e(k)}</span></div>' for k, v in [
        ("Documents", st["documents"]), ("Versions", st["versions"]), ("Summaries", st["summaries"]),
        ("Pending review", st["pending_review"]), ("Duplicates", st["duplicates"]),
        ("Last run", f"#{last[0]['id']} {last[0]['status']}" if last else "none")])
    trs = "".join(f"""<tr><td><a href="/doc/{r['document_id']}"><b>{_e(r['document_number'] or 'Document ' + str(r['document_id']))}</b></a>
      <div class="small">{_e(r['title'])}</div><div class="small muted">{_e((r['plain_summary'] or '')[:220])}{'...' if len(r['plain_summary'] or '') > 220 else ''}</div></td>
      <td>{_e(r['doc_type'])}</td><td>{_e(r['publication_date'])}</td><td>{_e(r['effective_date'])}</td>
      <td>{_chips(r['section_references'])}</td><td>{_chips(r['tax_categories'], 'chip cat')}</td>
      <td>{_badge(r['validation_status'])}<div class="small muted">{_score(r['validation_score'])}</div></td>
      <td>{'OCR' if r['ocr_used'] else ''}</td></tr>""" for r in rows)
    table = (f"""<table><thead><tr><th>Document</th><th>Type</th><th>Published</th><th>Effective</th><th>Sections</th>
      <th>Categories</th><th>Validation</th><th></th></tr></thead><tbody>{trs}</tbody></table>""" if rows else
             '<p class="muted">No documents yet. Run <code>python -m taxagent run</code> to collect some.</p>')
    body = f"""<div class="stats">{stats}</div><div class="card"><h2>Documents ({len(rows)})</h2>
      <form class="filters">Type <select name="type">{opts(types, doc_type)}</select>
      Category <select name="category">{opts(cats, category)}</select><button>Filter</button>
      {'<a href="/">Clear</a>' if where else ''}</form>{table}</div>"""
    return _html("Documents", body, "docs")


def page_document(repo, doc_id: int, params: dict) -> Response:
    vno = params.get("v")
    sql = """SELECT d.id AS document_id, d.url, d.detail_page_url, d.listing_title, d.first_seen_at, d.last_seen_at,
                    s.name AS source, v.*, v.id AS version_id, m.*, sm.*, sm.id AS summary_id,
                    sm.created_at AS summary_created_at
             FROM documents d JOIN sources s ON s.id=d.source_id
             JOIN document_versions v ON v.document_id=d.id AND """ + (
        "v.version_no=%s" if vno else "v.id=d.current_version_id") + """
             LEFT JOIN document_metadata m ON m.version_id=v.id
             LEFT JOIN summaries sm ON sm.version_id=v.id WHERE d.id=%s"""
    rows = repo.query(sql, (int(vno), doc_id) if vno else (doc_id,))
    if not rows:
        return _html("Not found", '<div class="card"><h1>Document not found</h1><a href="/">Back</a></div>', status=404)
    x = rows[0]
    hist = repo.history(x["url"])
    checks = x.get("validation_checks") or {}
    if isinstance(checks, str):
        checks = json.loads(checks)
    chk_rows = "".join(
        f"<tr><td>{_e(k)}</td><td>{_fmt_check(v)}</td></tr>" for k, v in checks.items()) if isinstance(checks, dict) else ""
    ev = "".join(f"<blockquote>{_e(i.get('quote') if isinstance(i, dict) else i)}</blockquote>"
                 for i in _list(x.get("evidence"))) or '<p class="muted">None</p>'
    hist_rows = "".join(f"""<tr><td><a href="/doc/{doc_id}?v={h['version_no']}">v{h['version_no']}</a>{' (current)' if h['is_current'] else ''}</td>
        <td>{_e(h['fetched_at'])}</td><td>{_e(h['superseded_at'])}</td><td>{_e(h['effective_date'])}</td>
        <td class="small">{_e(h['change_summary'])}</td></tr>""" for h in hist)
    meta = [("Type", f"{_e(x.get('doc_type'))} <span class='muted small'>(confidence {_score(x.get('doc_type_confidence'))})</span>"),
            ("Number", _e(x.get("document_number"))), ("Issuing authority", _e(x.get("issuing_authority"))),
            ("Published", _e(x.get("publication_date"))), ("Effective", _e(x.get("effective_date"))),
            ("Sections", _chips(x.get("section_references"))), ("Rules", _chips(x.get("rule_references"))),
            ("Acts", _chips(x.get("acts_referenced"))), ("Categories", _chips(x.get("tax_categories"), "chip cat")),
            ("Assessment years", _chips(x.get("assessment_years"))), ("Financial years", _chips(x.get("financial_years"))),
            ("Amends / supersedes", _chips(x.get("amends_or_supersedes"))), ("Keywords", _chips(x.get("keywords"))),
            ("Extracted by", _e(x.get("extracted_by")))]
    src = [("Official URL", f'<a href="{_e(x["url"])}" rel="noreferrer noopener" target="_blank">{_e(x["url"])}</a>'),
           ("Source", _e(x["source"])), ("Version", f"v{x['version_no']}{' (current)' if x['is_current'] else ' (superseded)'}"),
           ("Fetched", _e(x["fetched_at"])), ("Format", _e(x["mime_type"])), ("Pages", _e(x["page_count"])),
           ("OCR", f"yes, pages {_e(x['ocr_pages'])}" if x["ocr_used"] else "no"),
           ("Extraction quality", _score(x["extraction_quality"])),
           ("Extraction issues", _bullets(x.get("extraction_issues"))),
           ("Original file", f'<a href="/doc/{doc_id}/original?v={x["version_no"]}" target="_blank">open</a>'
            if x.get("original_content") is not None else '<span class="muted">not stored</span>')]
    dl = lambda pairs: "<dl>" + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in pairs) + "</dl>"
    summary = (f"""<div class="card"><h2>Summary {_badge(x.get('validation_status'))}
        <span class="small muted">score {_score(x.get('validation_score'))} | review: {_e(x.get('review_status'))} | model: {_e(x.get('model'))}</span></h2>
        <p class="summary">{_e(x.get('plain_summary'))}</p>
        <h3>Key points</h3>{_bullets(x.get('key_points'))}<h3>Conditions</h3>{_bullets(x.get('conditions'))}
        <h3>Eligibility</h3>{_bullets(x.get('eligibility'))}<h3>Exceptions</h3>{_bullets(x.get('exceptions'))}
        <h3>Who is affected</h3><p>{_e(x.get('who_is_affected')) or '<span class=muted>-</span>'}</p>
        <h3>Action required</h3><p>{_e(x.get('action_required')) or '<span class=muted>-</span>'}</p>
        <h3>Evidence quoted from the source</h3>{ev}</div>
        <div class="card"><h2>Validation</h2><h3>Issues</h3>{_bullets(x.get('validation_issues'))}
        {'<h3>Checks</h3><table>' + chk_rows + '</table>' if chk_rows else ''}
        {f"<h3>Reviewer</h3><p>{_e(x.get('reviewer'))}: {_e(x.get('review_notes'))}</p>" if x.get('reviewer') else ''}</div>"""
               if x.get("summary_id") else '<div class="card"><p class="muted">No summary for this version.</p></div>')
    body = f"""<p><a href="/">&larr; All documents</a></p>
      <div class="card"><h1>{_e(x.get('document_number') or x.get('listing_title') or 'Document ' + str(doc_id))}</h1>
      <p>{_e(x.get('title'))}</p></div>{summary}
      <div class="card"><h2>Extracted metadata</h2>{dl(meta)}</div>
      <div class="card"><h2>Source and extraction</h2>{dl(src)}</div>
      <div class="card"><h2>Extracted text</h2><details><summary>Show cleaned text ({len(x['clean_text'] or ''):,} characters)</summary>
      <pre>{_e(x['clean_text'])}</pre></details></div>
      <div class="card"><h2>Version history</h2><table><thead><tr><th>Version</th><th>Fetched</th><th>Superseded</th>
      <th>Effective</th><th>Changes</th></tr></thead><tbody>{hist_rows}</tbody></table></div>"""
    return _html(x.get("document_number") or "Document", body, "docs")


def _fmt_check(v) -> str:
    if isinstance(v, bool):
        return '<span class="ok">pass</span>' if v else '<span class="bad">fail</span>'
    if isinstance(v, dict):
        return "<br>".join(f"{_e(k)}: {_fmt_check(i)}" for k, i in v.items())
    if isinstance(v, (list, tuple)):
        return _e(", ".join(map(str, v))) if v else '<span class="muted">none</span>'
    return _e(v)


def page_original(repo, doc_id: int, params: dict) -> Response:
    vno = params.get("v")
    rows = repo.query("SELECT v.original_content, v.mime_type FROM document_versions v JOIN documents d ON d.id=v.document_id "
                      "WHERE d.id=%s AND " + ("v.version_no=%s" if vno else "v.id=d.current_version_id"),
                      (doc_id, int(vno)) if vno else (doc_id,))
    if not rows or rows[0]["original_content"] is None:
        return _html("Not found", '<div class="card"><h1>Original file not stored</h1></div>', status=404)
    mime = rows[0]["mime_type"] or "application/octet-stream"
    # Collected HTML is third-party content: show it sandboxed (no scripts, no same-origin access).
    headers = {"Content-Security-Policy": "sandbox", "X-Content-Type-Options": "nosniff"}
    return 200, mime, bytes(rows[0]["original_content"]), headers


def page_search(repo, embed: Callable[[str], list[float]], params: dict) -> Response:
    q = (params.get("q") or "").strip()
    if not q:
        return _html("Search", '<div class="card"><h1>Search</h1><p class="muted">Type a query in the search box.</p></div>')
    hits = repo.search(embed(q), k=10)
    items = "".join(f"""<tr><td><b>{_score(h['similarity'])}</b></td><td><a href="/doc/{_doc_id(repo, h['url'])}">
        {_e(h['document_number'] or h['title'])}</a> <span class="muted small">[{_e(h['doc_type'])}] {_e(h['kind'])}</span>
        <div class="small">{_e(h['title'])}</div><div class="small muted">{_e(h['content'][:300])}...</div></td></tr>"""
                    for h in hits)
    body = f"""<div class="card"><h1>Search: {_e(q)}</h1><p class="muted small">Semantic similarity over document text and summaries.</p>
      {'<table><thead><tr><th>Score</th><th>Match</th></tr></thead><tbody>' + items + '</tbody></table>' if hits else '<p>No matches.</p>'}</div>"""
    return _html("Search", body, q=q)


def _doc_id(repo, url: str) -> int:
    r = repo.query("SELECT id FROM documents WHERE url=%s", (url,))
    return r[0]["id"] if r else 0


def page_review(repo, params: dict) -> Response:
    rows = repo.review_queue(200)
    trs = "".join(f"""<tr><td><a href="/doc/{_doc_id(repo, r['url'])}">{_e(r['document_number'] or r['url'])}</a>
        <div class="small">{_e(r['title'])}</div></td><td>{_badge(r['validation_status'])}</td><td>{_score(r['validation_score'])}</td>
        <td>{_bullets(r['validation_issues'])}</td><td class="small">summary_id {r['summary_id']}</td></tr>""" for r in rows)
    body = f"""<div class="card"><h1>Review queue ({len(rows)})</h1>
      <p class="muted small">Summaries that did not pass validation. Approve or reject with
      <code>python -m taxagent review --approve ID --reviewer NAME</code>.</p>
      {'<table><thead><tr><th>Document</th><th>Status</th><th>Score</th><th>Issues</th><th></th></tr></thead><tbody>' + trs + '</tbody></table>'
       if rows else '<p>Nothing is waiting for review.</p>'}</div>"""
    return _html("Review queue", body, "review")


def page_runs(repo, params: dict) -> Response:
    runs = repo.query("SELECT * FROM processing_runs ORDER BY id DESC LIMIT 50")
    keys = ["discovered", "new", "changed", "unchanged", "duplicate", "error", "passed", "needs_review", "ocr_documents"]
    trs = ""
    for r in runs:
        st = r["stats"] or {}
        usage = st.get("llm_usage") or {}
        trs += (f"<tr><td>#{r['id']}</td><td>{_e(r['started_at'])}</td><td>{_badge(r['status'].split('_')[0] if r['status'] else None)}"
                f" <span class='small'>{_e(r['status'])}</span></td><td class='small'>{_e(', '.join(r['sources'] or []))}</td>"
                + "".join(f"<td>{_e(st.get(k, ''))}</td>" for k in keys)
                + f"<td class='small'>{_e(usage.get('model'))} {_e(usage.get('llm_calls'))}</td></tr>")
        errs = repo.query("SELECT stage, level, message, document_url FROM processing_logs WHERE run_id=%s "
                          "AND level IN ('warning','error') ORDER BY id LIMIT 20", (r["id"],))
        if errs:
            trs += "<tr><td></td><td colspan='14' class='small'>" + "<br>".join(
                f"<b>{_e(e['level'])}</b> [{_e(e['stage'])}] {_e(e['message'])} <span class='muted'>{_e(e['document_url'])}</span>"
                for e in errs) + "</td></tr>"
    head = "".join(f"<th>{k.replace('_', ' ')}</th>" for k in keys)
    body = f"""<div class="card"><h1>Runs</h1>{'<table><thead><tr><th>Run</th><th>Started</th><th>Status</th><th>Sources</th>' + head +
      '<th>AI</th></tr></thead><tbody>' + trs + '</tbody></table>' if runs else '<p>No runs yet.</p>'}</div>"""
    return _html("Runs", body, "runs")


# ------------------------------------------------------------------ routing
def handle(path_qs: str, repo, embed: Callable[[str], list[float]]) -> Response:
    """Route one GET request. Pure function of (path, repo), so it is easy to test."""
    parts = urlsplit(path_qs)
    params = {k: v[0] for k, v in parse_qs(parts.query).items()}
    path = parts.path.rstrip("/") or "/"
    if path == "/":
        return page_index(repo, params)
    if m := re.fullmatch(r"/doc/(\d+)", path):
        return page_document(repo, int(m.group(1)), params)
    if m := re.fullmatch(r"/doc/(\d+)/original", path):
        return page_original(repo, int(m.group(1)), params)
    if path == "/search":
        return page_search(repo, embed, params)
    if path == "/review":
        return page_review(repo, params)
    if path == "/runs":
        return page_runs(repo, params)
    return _html("Not found", '<div class="card"><h1>Page not found</h1><a href="/">Documents</a></div>', status=404)


def serve(settings, host: str = "127.0.0.1", port: int = 8000) -> None:
    from .ai.llm import LLMClient
    from .db import Repository

    with Repository(settings.database_url, settings.embedding_dim) as r:
        r.init_schema()
    llm = LLMClient(settings)
    embed_lock = threading.Lock()

    def embed(q: str) -> list[float]:
        with embed_lock:
            return llm.embed([q])[0]

    class Handler(BaseHTTPRequestHandler):
        server_version = "taxagent-web"

        def do_GET(self):  # noqa: N802
            try:
                # One short-lived connection per request: always fresh data, survives database restarts.
                with Repository(settings.database_url, settings.embedding_dim) as repo:
                    status, ctype, body, headers = handle(self.path, repo, embed)
            except Exception as e:  # noqa: BLE001
                log.exception("request failed: %s", self.path)
                status, ctype, headers = 500, "text/html; charset=utf-8", {}
                body = _page("Error", f'<div class="card"><h1>Something went wrong</h1><pre>{_e(e)}</pre>'
                                      '<p class="muted">Is the database running? Try <code>docker compose up -d</code>.</p></div>')
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            log.info("%s %s", self.address_string(), fmt % args)

    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"Results viewer running at http://{host}:{port}  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()

