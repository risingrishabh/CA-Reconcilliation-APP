"""Results viewer on localhost:  python -m taxagent web   ->  http://127.0.0.1:8000

Standard library only (http.server). Pages:
  /                    overview per law (GST / Income Tax): counts, what is new, coverage notes
  /laws                Acts and Rules, current version, last update, related notifications; for Income Tax, the
                       filing law by taxpayer type (?taxpayer=individual_huf|company|non_company|professional):
                       returns and forms, slabs and regimes, deductions, ITR-1..7 and their validation rules
  /guide               Filing guide: short cards per taxpayer type (regimes, rates, forms, which ITR, steps), each
                       checked against the official portal page it summarises
  /updates             notifications and circulars: filter by law, type, category, year, text, "new only"
  /doc/<id>            one document: summary, metadata, full text, versions; for a law, its related updates
  /doc/<id>/original   the collected PDF / HTML
  /search?q=...        semantic search
  /forms               Forms under the Income-tax Rules, 2026 with the 1962 forms they replace, and the section map
                       between the Income-tax Acts of 1961 and 2025 (from the CBDT form FAQs); searchable
  /health              Source health: link checks of every record's official source, verification status
  /review, /runs       review queue (records to verify, summaries to check) and run history
  POST /api/verify     sign off one record (local viewer only)
  POST /api/sync, POST /api/sync/cancel, GET /api/sync/status   "Sync now": run the agent in the background
Every page takes ?domain=gst|income_tax to show one body of law.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlsplit

from .domain import LAW_KEY_LABELS
from .models import GUIDE_DOC_TYPES, LAW_DOC_TYPES, LAW_DOMAIN_LABELS, TAXPAYER_GROUPS, UPDATE_DOC_TYPES

log = logging.getLogger(__name__)

Response = tuple[int, str, bytes, dict[str, str]]
DOMAINS = ("gst", "income_tax", "company_law")
# Law filters: the bodies of law, and TDS / TCS (Income Tax records on a TDS or TCS provision or form)
FILTERS = (*DOMAINS, "tds")
_TDS: dict = {"ids": []}


def _tds_load(repo) -> None:
    from . import notes, tds
    _TDS["ids"] = tds.tds_ids(repo)
    _IMP["map"] = notes.impact_map(repo)


# Impact of every notification / circular: from its plain-English note (P7), else estimated from number and title
_IMP: dict = {"map": {}}


def _high_ids() -> list[int]:
    return sorted(i for i, v in _IMP["map"].items() if v["impact"] == "high")


def _impact_badge(doc_id: int) -> str:
    from .notes import IMPACT_HELP
    v = _IMP["map"].get(doc_id)
    if not v:
        return ""
    est = v["impact_basis"] == "estimated"
    return (f'<span class="badge i-{v["impact"]}" title="{_e(IMPACT_HELP[v["impact"]])}'
            f'{" (estimated from the title)" if est else ""}">{v["impact"].capitalize()}{" (est.)" if est else ""}</span>')
PAGE_SIZE = 50
# Set by the static-site export (python -m taxagent export-site): no server, so no sync, search or review.
STATIC: dict[str, Any] = {"on": False, "generated": ""}
NEW_DAYS = 7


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


def _date(v) -> str:
    return "" if not v else (v.strftime("%d %b %Y") if hasattr(v, "strftime") else _e(v))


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


def _domain_badge(d: str | None) -> str:
    return f'<span class="dom d-{_e(d or "other")}">{_e({**LAW_DOMAIN_LABELS, "tds": "TDS / TCS"}.get(d or "other", d))}</span>'


def _q(params: dict, **over) -> str:
    """Query string from current params with overrides (None removes a key)."""
    p = {k: v for k, v in params.items() if v not in (None, "")}
    for k, v in over.items():
        if v in (None, ""):
            p.pop(k, None)
        else:
            p[k] = v
    return ("?" + urlencode(p)) if p else ""


def _domain(params: dict) -> str | None:
    d = params.get("domain")
    return d if d in FILTERS else None


def _taxpayer(params: dict) -> str | None:
    t = params.get("taxpayer")
    return t if t in TAXPAYER_GROUPS else None


_SAFE_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr", "ul", "ol", "li", "table", "thead", "tbody", "tfoot",
              "tr", "td", "th", "caption", "strong", "b", "em", "i", "u", "sup", "sub", "small", "a", "blockquote",
              "dl", "dt", "dd", "span", "div", "section", "article", "pre", "code"}


def _safe_html(content: bytes | memoryview | None) -> str:
    """Collected portal HTML reduced to plain formatting tags (tables kept): no scripts, styles, forms or
    attributes other than http(s) links and table spans, so it can be shown inline."""
    from bs4 import BeautifulSoup
    if content is None:
        return ""
    soup = BeautifulSoup(bytes(content), "lxml")
    root = soup.find("article") or soup.body or soup
    for t in root.find_all(["script", "style", "noscript", "iframe", "object", "embed", "form", "input", "button",
                            "select", "textarea", "img", "svg", "link", "meta", "base"]):
        t.decompose()
    for t in root.find_all(True):
        if t.name not in _SAFE_TAGS:
            t.unwrap()
            continue
        href = t.get("href") if t.name == "a" else None
        span = {k: t.get(k) for k in ("colspan", "rowspan") if str(t.get(k) or "").isdigit()}
        t.attrs = dict(span)
        if href and re.match(r"https?://", href):
            t.attrs.update(href=href, target="_blank", rel="noreferrer noopener")
    return root.decode_contents() if root is not soup else str(soup)


CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1d2430;--muted:#6b7280;--line:#e5e7eb;--accent:#1f5fbf}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
header{background:#14213d;color:#fff;padding:10px 28px;display:flex;gap:22px;align-items:center;flex-wrap:wrap}
header b{font-size:17px}header nav a{color:#cfd8ea;text-decoration:none;margin-right:18px}header nav a.on,header nav a:hover{color:#fff}
header form{margin-left:auto}header input{padding:6px 10px;border-radius:6px;border:0;width:230px}
.seg{display:inline-flex;border:1px solid #3b4a6b;border-radius:8px;overflow:hidden}.seg a{color:#cfd8ea;text-decoration:none;padding:4px 12px;font-size:14px}
.seg a.on{background:#fff;color:#14213d;font-weight:600}
.syncbar{background:#fff;border-bottom:1px solid var(--line);padding:8px 28px;display:flex;gap:14px;align-items:center;flex-wrap:wrap;font-size:14px}
.syncbar button{background:var(--accent);color:#fff;border:0;border-radius:6px;padding:6px 14px;font-weight:600;cursor:pointer}
.syncbar button.cancel{background:#fff;color:#962020;border:1px solid #e8b4b4}.syncbar button:disabled{opacity:.6;cursor:default}
progress{width:220px;height:10px}
main{max-width:1240px;margin:22px auto;padding:0 20px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:18px 20px;margin-bottom:18px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:0 0 10px}h3{font-size:14px;margin:14px 0 6px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:18px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin:10px 0}
.stat{background:#f8f9fb;border:1px solid var(--line);border-radius:10px;padding:10px 14px;text-decoration:none;color:inherit}.stat div{font-size:22px;font-weight:600}.stat span{color:var(--muted);font-size:13px}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;text-transform:uppercase;color:var(--muted);letter-spacing:.04em}tr:hover td{background:#fafbfc}
a{color:var(--accent)}.muted{color:var(--muted)}.small{font-size:13px}.nowrap{white-space:nowrap}
.chip{display:inline-block;background:#eef2f8;border-radius:5px;padding:0 7px;margin:1px 0;font-size:13px}
.cat{background:#eaf6ef}.badge,.dom,.new{display:inline-block;border-radius:999px;padding:1px 9px;font-size:12px;font-weight:600;white-space:nowrap}
.new{background:#1f5fbf;color:#fff}.d-gst{background:#efe7fb;color:#5b2a9e}.d-income_tax{background:#e3f0fb;color:#0f4c81}.d-other{background:#eceff3;color:#4b5563}.d-company_law{background:#fdecdc;color:#8a3d00}.st-superseded,.st-rescinded{background:#fde0e0;color:#962020}
table.diff{table-layout:fixed;width:100%}table.diff td{vertical-align:top;width:50%}.diff del{background:#fde0e0;text-decoration:line-through}.diff ins{background:#dcf5e3;text-decoration:none}
details.unit{border-top:1px solid #e5e7eb;padding:4px 0}details.unit>summary{cursor:pointer}.week h3{margin-top:14px}.d-tds{background:#e6f4ea;color:#1e6b3a}
.t-advisory{background:#e0ecff;color:#1d4ed8}.t-notice{background:#efe3ff;color:#6b21a8}.t-press_release{background:#e3f6ec;color:#166534}
.unverified{background:#fff1cc;color:#7a5200}.src{display:block;color:#4b5563}
.i-high{background:#fde0e0;color:#962020}.i-medium{background:#fff1cc;color:#7a5200}.i-low{background:#eceff3;color:#4b5563}
.pnote{border-left:4px solid var(--accent)}.pnote .lbl{font-size:12.5px;color:var(--muted)}.pnote .tag{display:inline-block;background:#eef2f8;border-radius:5px;padding:0 7px;margin:2px 3px 2px 0;font-size:13px}
.b-passed,.b-approved,.b-in_force,.b-completed{background:#dcf5e3;color:#11643a}.b-needs_review,.b-pending,.b-running,.b-cancelled{background:#fff1cc;color:#7a5200}
.b-failed,.b-rejected,.b-repealed{background:#fde0e0;color:#962020}.b-not_required,.b-none{background:#eceff3;color:#4b5563}
dl{display:grid;grid-template-columns:200px 1fr;gap:6px 16px;margin:0}dt{color:var(--muted)}dd{margin:0}
pre{white-space:pre-wrap;background:#f8f9fb;border:1px solid var(--line);border-radius:8px;padding:14px;max-height:640px;overflow:auto;font-size:13.5px;line-height:1.55}
.filters{display:flex;gap:10px;align-items:center;margin-bottom:12px;flex-wrap:wrap}select,button,input[type=text]{padding:5px 8px;border-radius:6px;border:1px solid var(--line);background:#fff}
.summary{font-size:15.5px}.ok{color:#11643a}.bad{color:#962020}blockquote{margin:6px 0;padding:4px 12px;border-left:3px solid var(--line);color:#374151}
.note{background:#fffbea;border:1px solid #f3e3a1;border-radius:8px;padding:10px 14px;font-size:14px;margin-bottom:14px}
.pager{display:flex;gap:10px;align-items:center;margin-top:12px}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin:6px 0 14px}.tabs a{border:1px solid var(--line);border-radius:999px;padding:4px 14px;text-decoration:none;color:var(--ink);background:#fff;font-size:14px}
.tabs a.on{background:#0f4c81;border-color:#0f4c81;color:#fff;font-weight:600}
.itr{display:inline-block;background:#e3f0fb;color:#0f4c81;border-radius:5px;padding:0 7px;margin:1px 2px 1px 0;font-size:13px;font-weight:600;text-decoration:none}
.portal{font-size:14.5px;line-height:1.6}.portal table{margin:8px 0 16px;border:1px solid var(--line)}.portal td,.portal th{border:1px solid var(--line);padding:6px 9px}
.portal h1{font-size:20px}.portal h2{font-size:17px;margin:22px 0 8px;border-bottom:1px solid var(--line);padding-bottom:4px}.portal h3{text-transform:none;letter-spacing:0;color:var(--ink);font-size:15px}
details>summary{cursor:pointer;font-weight:600}
.disclaimer{font-size:13px;color:var(--muted);border-top:1px solid var(--line);padding:12px 2px 30px;margin-top:8px}
.vbox{display:flex;gap:16px;flex-wrap:wrap;font-size:13.5px;margin-top:8px}.vbox span b{font-weight:600}
.v-verified{background:#dcf5e3;color:#11643a}.v-unverified{background:#eceff3;color:#4b5563}.v-changed{background:#fde0e0;color:#962020}
.verify{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:10px}
"""

FOOTER = ('<footer class="disclaimer"><b>Disclaimer:</b> Reference only. Summaries and extracted fields are produced '
          'automatically; check the official source linked on every record before you rely on it for filing or '
          'advice.</footer>')

SYNC_JS = """
(function(){
  const bar=document.getElementById('sync');if(!bar)return;
  const btn=document.getElementById('syncbtn'),cancel=document.getElementById('synccancel'),
        msg=document.getElementById('syncmsg'),prog=document.getElementById('syncprog');
  let timer=null,wasRunning=false;
  function fmt(n){return (n||0).toLocaleString('en-IN')}
  function render(s){
    if(s.running){
      btn.disabled=true;btn.textContent='Syncing\\u2026';cancel.hidden=false;prog.hidden=false;
      if(s.total){prog.max=s.total;prog.value=s.done}else{prog.removeAttribute('value')}
      const st=s.stats||{};
      msg.textContent=(s.cancel_requested?'Stopping after this document\\u2026 ':'')+
        'Source '+(s.source_no||0)+' of '+(s.sources||0)+': '+(s.source_label||s.source||'')+
        (s.total?' \\u2014 '+fmt(s.done)+' / '+fmt(s.total):' \\u2014 looking for documents')+
        ' \\u00b7 new '+fmt(st.new)+', changed '+fmt(st.changed)+', unchanged '+fmt(st.unchanged)+', errors '+fmt(st.error)+
        (s.current?' \\u00b7 '+s.current:'');
      wasRunning=true;schedule(2000);
    }else{
      btn.disabled=false;btn.textContent='Sync now';cancel.hidden=true;prog.hidden=true;
      msg.innerHTML=s.summary_html||'';
      if(wasRunning){wasRunning=false;msg.innerHTML+=' <a href="">Refresh page</a>'}
    }
  }
  function poll(){fetch('/api/sync/status',{cache:'no-store'}).then(r=>r.json()).then(render).catch(()=>schedule(5000))}
  function schedule(ms){clearTimeout(timer);timer=setTimeout(poll,ms)}
  function post(url){return fetch(url,{method:'POST',headers:{'X-Requested-With':'taxagent'}}).then(r=>r.json())}
  btn.onclick=()=>{btn.disabled=true;post('/api/sync').then(s=>{if(s.error){msg.textContent=s.error;btn.disabled=false}else render(s)})};
  cancel.onclick=()=>post('/api/sync/cancel').then(render);
  poll();
})();
"""


def _page(title: str, body: str, active: str = "", params: dict | None = None, q: str = "",
          extra_script: str = "") -> bytes:
    params = params or {}
    dom = _domain(params)
    keep = {"domain": dom} if dom else {}
    items = [("home", "/", "Overview"), ("guide", "/guide", "Filing guide"), ("laws", "/laws", "Laws"),
             ("updates", "/updates", "Notifications &amp; Circulars"), ("changes", "/changes", "What changed"), ("forms", "/forms", "Forms &amp; sections"),
             ("tds", "/tds", "TDS &amp; TCS"), ("gst", "/gst", "GST tools"), ("company", "/company", "ROC filings"),
             ("health", "/health", "Source health"),
             ("review", "/review", "Review"), ("runs", "/runs", "Runs")]
    nav = "".join(f'<a href="{h}{_q(keep)}"{" class=on" if active == k else ""}>{t}</a>'
                  for k, h, t in (items[:10] if STATIC["on"] else items))
    path = {"home": "/", "guide": "/laws", "laws": "/laws", "updates": "/updates", "review": "/review", "runs": "/runs",
            "health": "/health", "forms": "/forms", "tds": "/updates", "gst": "/updates", "company": "/updates", "changes": "/updates"}.get(active, "/")
    seg = "".join(f'<a href="{path}{_q(params, domain=d, page=None)}"{" class=on" if dom == d else ""}>{t}</a>'
                  for d, t in [(None, "All"), ("gst", "GST"), ("income_tax", "Income Tax"), ("tds", "TDS / TCS"),
                                   ("company_law", "Companies Act")])
    hidden_dom = f'<input type="hidden" name="domain" value="{_e(dom)}">' if dom else ""
    if STATIC["on"]:
        return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{_e(title)} - Tax Law Library</title>
<style>{CSS}</style></head><body><header><b>Tax Law Library</b><nav>{nav}</nav>
<span class="seg" aria-label="Law">{seg}</span></header>
<div class="syncbar"><span class="muted">Snapshot of the library taken {_e(STATIC['generated'])}. The official pages
are linked on every document.</span></div>
<main>{body}{FOOTER}</main>{extra_script}</body></html>""".encode("utf-8")
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{_e(title)} - Tax Law Library</title>
<style>{CSS}</style></head><body><header><b>Tax Law Library</b><nav>{nav}</nav>
<span class="seg" aria-label="Law">{seg}</span>
<form action="/search">{hidden_dom}<input name="q" value="{_e(q)}" placeholder="Search laws and notifications..." aria-label="Search"></form></header>
<div class="syncbar" id="sync"><button id="syncbtn" type="button">Sync now</button>
<button id="synccancel" class="cancel" type="button" hidden>Cancel</button><progress id="syncprog" hidden></progress>
<span id="syncmsg" class="muted"></span></div>
<main>{body}{FOOTER}</main><script>{SYNC_JS}</script>{extra_script}</body></html>""".encode("utf-8")


def _html(title: str, body: str, active: str = "", params: dict | None = None, q: str = "",
          status: int = 200, extra_script: str = "") -> Response:
    return status, "text/html; charset=utf-8", _page(title, body, active, params, q, extra_script), {}


def _new_since(repo) -> datetime:
    """Start of the 'recently updated' window for laws (a new version within NEW_DAYS days)."""
    return datetime.now(timezone.utc) - timedelta(days=NEW_DAYS)


def _is_new(row: dict, since: datetime | None = None) -> bool:
    """NEW is computed by v_current_documents.is_new (recent, and not part of a source's initial import)."""
    return bool(row.get("is_new"))


def _dom_sql(dom: str | None, col: str = "law_domain") -> tuple[str, tuple]:
    if dom == "tds":
        return f" AND {col}='income_tax' AND document_id = ANY(%s)", (_TDS["ids"],)
    return (f" AND {col}=%s", (dom,)) if dom else ("", ())


# -------------------------------------------------------------------- pages
COMPANY_LAW_GAP = ('<div class="note"><b>Not in the library yet:</b> the Companies Act, 2013, the Limited Liability '
                   'Partnership Act, 2008 and their Rules as first published. mca.gov.in refuses automated access (HTTP 403) '
                   'and the Gazette of India search covers recent years only. Download the PDFs from mca.gov.in (Acts &amp; '
                   'Rules) into <code>data/inbox</code> and press Sync now; the ROC filings page then checks its due dates '
                   'against them.</div>')

COVERAGE = {
    "company_law": "Ministry of Corporate Affairs notifications from the Gazette of India since 1 April 2025 (rules made "
                   "and amended under the Companies Act, 2013 and the LLP Act, 2008, and orders), each with the Gazette's "
                   "own subject, Part and Section and date of applicability. MCA general circulars (such as filing-date "
                   "extensions) are published on mca.gov.in only, which refuses automated access: put their PDFs in "
                   "<code>data/inbox</code>.",
    "gst": "Collected from CBIC's Tax Information Portal: GST Acts and Rules (consolidated text), all GST "
           "notifications (Central, Integrated, Union Territory Tax, Compensation Cess, and their Rate series) "
           "and GST circulars.",
    "tds": "CBDT notifications and circulars that name a TDS or TCS provision or form (sections 192 to 206C of the "
           "Income-tax Act, 1961; sections 392 to 399 of the Income-tax Act, 2025), and on the TDS &amp; TCS page the "
           "statements, certificates and declarations of the Income-tax Rules, 2026 with their due dates, and CBDT's "
           "pages for deductors and collectors under the 1961 Act.",
    "income_tax": "Collected from the Income Tax e-filing portal: for each taxpayer type (Individual / HUF, Company, "
                  "Non-Company, Tax Professionals) the returns and forms, tax slabs and regimes and deductions for the "
                  "current assessment year; ITR-1 to ITR-7 with their validation rules; and the latest CBDT "
                  "notifications. The Income-tax Act text comes from India Code. incometaxindia.gov.in refuses "
                  "automated access, so older CBDT notifications and circulars are not collected automatically: put "
                  "their PDFs in <code>data/inbox</code> and press Sync now.",
}


def page_home(repo, params: dict) -> Response:
    dom = _domain(params)
    since = _new_since(repo)
    cards = []
    for d in ([dom] if dom else DOMAINS):
        dq, dqp = _dom_sql(d)
        c = repo.query(f"""SELECT
              count(*) FILTER (WHERE doc_type = ANY(%s)) AS laws,
              count(*) FILTER (WHERE doc_type='notification') AS notifications,
              count(*) FILTER (WHERE doc_type='circular') AS circulars,
              count(*) FILTER (WHERE doc_type = ANY(%s) AND is_new) AS new_updates,
              count(*) FILTER (WHERE doc_type='guide') AS guides,
              count(*) FILTER (WHERE doc_type='return_form' AND title NOT ILIKE '%%validation rules%%') AS itrs,
              max(publication_date) FILTER (WHERE doc_type = ANY(%s)) AS latest
            FROM v_current_documents WHERE true{dq}""",
                       (list(LAW_DOC_TYPES), list(UPDATE_DOC_TYPES), list(UPDATE_DOC_TYPES), *dqp))[0]
        k = {"domain": d}
        stats = "".join(f'<a class="stat" href="{h}"><div>{v:,}</div><span>{t}</span></a>' for t, v, h in [
            *([("Taxpayer guides", c["guides"], "/laws" + _q(k)), ("Return forms (ITR)", c["itrs"], "/laws" + _q(k))]
              if d == "income_tax" else [("TDS / TCS forms and due dates", _tds_forms_count(repo), "/tds")] if d == "tds"
              else [("Laws (Acts &amp; Rules)", c["laws"], "/laws" + _q(k))]),
            ("Notifications", c["notifications"], "/updates" + _q(k, type="notification")),
            ("Circulars", c["circulars"], "/updates" + _q(k, type="circular")),
            (f"New in last {NEW_DAYS} days", c["new_updates"], "/updates" + _q(k, new="1"))])
        cards.append(f"""<div class="card"><h2>{_domain_badge(d)}</h2><div class="stats">{stats}</div>
          <p class="small muted">Latest notification / circular: {_date(c['latest']) or 'none yet'}</p>
          <p class="small">{COVERAGE[d]}</p></div>""")
    ds, dp = _dom_sql(dom)
    if not dom and STATIC["on"]:                    # the published site has GST and Income Tax only
        ds, dp = " AND law_domain = ANY(%s)", (list(DOMAINS),)
    latest = repo.query(f"""SELECT * FROM v_current_documents WHERE doc_type = ANY(%s){ds}
                            ORDER BY publication_date DESC NULLS LAST, document_id DESC LIMIT 15""",
                        (list(UPDATE_DOC_TYPES), *dp))
    body = f"""<div class="grid">{''.join(cards)}</div>
      <div class="card"><h2>Latest notifications &amp; circulars</h2>{_updates_table(latest, since)}
      <p><a href="/updates{_q({'domain': dom} if dom else {})}">All notifications &amp; circulars &rarr;</a></p></div>"""
    if not repo.query("SELECT 1 FROM documents LIMIT 1"):
        body = ('<div class="note">The library is empty. Press <b>Sync now</b> to collect the laws, notifications '
                'and circulars. The first sync downloads about 1,700 documents and can take an hour or more; '
                'later syncs only fetch what is new or changed.</div>') + body
    return _html("Overview", body, "home", params)


def _type_badge(t: str | None) -> str:
    """Own label for update types other than notifications and circulars (e.g. GSTN advisories)."""
    return f' <span class="badge t-{t}">{TYPE_LABELS[t]}</span>' if t in ("advisory", "notice", "press_release") else ""


def _updates_table(rows: list[dict], since: datetime, show_domain: bool = True) -> str:
    if not rows:
        return '<p class="muted">Nothing here yet.</p>'
    trs = "".join(f"""<tr><td class="nowrap">{_date(r['publication_date'])}</td>
      <td><a href="/doc/{r['document_id']}"><b>{_e(r['document_number'] or (r['doc_type'] or '').title())}</b></a>{_type_badge(r['doc_type'])}
      {' <span class="new">NEW</span>' if _is_new(r, since) else ''} {_impact_badge(r['document_id'])}{_status_badge(r['document_id'])}
      <div class="small">{_e(r['title'])}</div></td>
      <td class="small">{_e(r['doc_category'] or r['doc_type'])}</td>
      <td class="small">{', '.join(_e(LAW_KEY_LABELS.get(k, k)) for k in (r.get('related_laws') or [])) or '<span class=muted>-</span>'}</td>
      {'<td>' + _domain_badge(r['law_domain']) + '</td>' if show_domain else ''}</tr>""" for r in rows)
    return (f"<table><thead><tr><th>Date</th><th>Number / subject</th><th>Category</th><th>Related law</th>"
            f"{'<th>Law</th>' if show_domain else ''}</tr></thead><tbody>{trs}</tbody></table>")


def _statute_table(repo, d: str, since: datetime) -> tuple[str, list[dict]]:
    laws = repo.query("""SELECT v.*, (SELECT count(*) FROM v_current_documents u
                             WHERE u.doc_type = ANY(%s) AND u.related_laws && v.related_laws) AS updates,
                            (SELECT count(*) FROM v_current_documents u
                             WHERE u.doc_type = ANY(%s) AND u.related_laws && v.related_laws
                               AND u.is_new) AS new_updates
                         FROM v_current_documents v WHERE v.doc_type = ANY(%s) AND v.law_domain=%s
                         ORDER BY (v.law_status='repealed'), (v.doc_type<>'act'), v.title""",
                      (list(UPDATE_DOC_TYPES), list(UPDATE_DOC_TYPES), list(LAW_DOC_TYPES), d))
    trs = "".join(f"""<tr><td><a href="/doc/{r['document_id']}"><b>{_e(r['title'] or r['document_number'])}</b></a>
        {' <span class="new">UPDATED</span>' if r.get('last_changed_at') and r['last_changed_at'] > since and r['version_no'] > 1 else ''}
        <div class="small muted">{_e(r['doc_category'])}</div></td>
        <td>{_e({'act': 'Act', 'rule': 'Rules', 'ordinance': 'Ordinance'}.get(r['doc_type'], r['doc_type']))}</td>
        <td>{_badge(r['law_status'] or 'in_force')}</td>
        <td class="nowrap">{_date(r['publication_date'])}</td><td class="nowrap">{_date(r['effective_date'])}</td>
        <td class="nowrap">v{r['version_no']} <span class="small muted">{_date(r['fetched_at'])}</span></td>
        <td><a href="/updates{_q({'domain': d, 'law': ','.join(r['related_laws'] or [])})}">{r['updates']:,}</a>
        {f' <span class="new">{r["new_updates"]} new</span>' if r['new_updates'] else ''}</td></tr>"""
                  for r in laws)
    table = (f"""<table><thead><tr><th>Law</th><th>Type</th><th>Status</th><th>Enacted / issued</th>
        <th>Text updated up to</th><th>Version</th><th>Related notifications &amp; circulars</th></tr></thead>
        <tbody>{trs}</tbody></table>""" if laws else '<p class="muted">No laws collected yet. Press Sync now.</p>')
    return table, laws


COVERS = {
    "individual_huf": "Returns &amp; forms applicable &middot; slabs under the new (default) and old regime, rebate, "
                      "surcharge, cess &middot; deductions",
    "company": "Returns &amp; forms applicable (audit reports, 10-IC / 10-ID options) &middot; tax rates incl. "
               "115BA / 115BAA / 115BAB, surcharge, cess, MAT &middot; deductions",
    "non_company": "Returns &amp; forms applicable &middot; tax rates, surcharge, cess, AMT &middot; deductions",
    "professional": "Registration and services on the e-filing portal",
}
_ITR_RE = re.compile(r"\bITR\s*[- ]?\s*([1-7])\b")


def _guide_itrs(text: str) -> list[str]:
    """The ITRs a taxpayer guide names in its 'Returns and Forms' part (before the forms and slabs)."""
    # "Returns and Forms Applicable ..." is the heading of that part; "Forms Applicable (...)" starts the next one
    head = re.split(r"(?<!and\s)Forms Applicable|Tax Slabs", text or "", maxsplit=1)[0]
    return sorted({f"ITR-{m}" for m in _ITR_RE.findall(head)})


def _income_tax_law(repo, params: dict) -> str:
    """Income Tax as a CA uses it: by taxpayer type, the returns and forms, slabs and regimes and deductions
    for the assessment year, then the ITR forms with their validation rules."""
    tp = _taxpayer(params)
    since = _new_since(repo)
    keep = {"domain": "income_tax"}
    tabs = "".join(f'<a href="/laws{_q(keep, taxpayer=k)}"{" class=on" if tp == k else ""}>{_e(t)}</a>'
                   for k, t in [(None, "All taxpayers"), *TAXPAYER_GROUPS.items()])
    tp_sql, tp_args = (" AND taxpayer_types && %s", ([tp],)) if tp else ("", ())
    guides = repo.query(f"""SELECT c.*, left(v.clean_text, 12000) AS head_text FROM v_current_documents c
                            JOIN document_versions v ON v.id = c.version_id
                            WHERE c.doc_type='guide' AND c.law_domain='income_tax'{tp_sql}
                            ORDER BY c.document_id""", tp_args)
    itrs = repo.query(f"""SELECT c.*, left(v.clean_text, 1500) AS head_text FROM v_current_documents c
                          JOIN document_versions v ON v.id = c.version_id
                          WHERE c.doc_type='return_form' AND c.law_domain='income_tax'{tp_sql}
                          ORDER BY c.assessment_years DESC, c.doc_category, c.title""", tp_args)
    overview = {r["doc_category"]: r for r in itrs if "validation rules" not in (r["title"] or "")}
    rules = {r["doc_category"]: r for r in itrs if "validation rules" in (r["title"] or "")}

    def itr_chip(k: str) -> str:
        r = overview.get(k)
        return f'<a class="itr" href="/doc/{r["document_id"]}">{_e(k)}</a>' if r else f'<span class="itr">{_e(k)}</span>'

    groups = []
    for g, label in TAXPAYER_GROUPS.items():
        rows = [r for r in guides if g in (r["taxpayer_types"] or [])]
        if not rows:
            continue
        trs = "".join(f"""<tr><td><a href="/doc/{r['document_id']}"><b>{_e(r['doc_category'])}</b></a>
            {' <span class="new">UPDATED</span>' if r['version_no'] > 1 and r['last_changed_at'] and r['last_changed_at'] > since else ''}
            <div class="small muted">{_e(r['title'])}</div></td>
            <td class="small">{COVERS[g]}</td>
            <td>{' '.join(itr_chip(k) for k in _guide_itrs(r['head_text'])) or '<span class="muted">-</span>'}</td>
            <td class="nowrap">{_chips(r['assessment_years'])}</td>
            <td class="nowrap small">v{r['version_no']} &middot; {_date(r['fetched_at'])}</td></tr>""" for r in rows)
        groups.append(f"""<h3>{_e(label)}</h3><table><thead><tr><th>Taxpayer type</th><th>What it covers</th>
            <th>Return forms</th><th>AY</th><th>Version</th></tr></thead><tbody>{trs}</tbody></table>""")
    guide_card = (f"""<div class="card"><h2>Tax law by taxpayer type</h2>
        <p class="small muted">From the Income Tax Department's e-filing portal: for each type of taxpayer, which
        return and forms apply, the tax slabs under the old and new regime (with surcharge, cess, MAT / AMT) and the
        deductions that can be claimed, for the current assessment year. Open a row to read it in full.</p>
        {''.join(groups) or '<p class="muted">Nothing collected for this taxpayer type yet. Press Sync now.</p>'}</div>""")

    itr_rows = []
    for k, r in sorted(overview.items()):
        who = re.sub(r"\s+", " ", (r["head_text"] or "").split("Official files")[0])
        who = re.sub(r"^.*?Who can use [^)]*\)\s*", "", who).strip()
        v = rules.get(k)
        itr_rows.append(f"""<tr><td class="nowrap"><a href="/doc/{r['document_id']}"><b>{_e(r['title'])}</b></a></td>
            <td class="small">{_e(who[:400])}</td>
            <td class="small">{', '.join(_e(TAXPAYER_GROUPS.get(t, t)) for t in r['taxpayer_types'] or [])}</td>
            <td>{f'<a href="/doc/{v["document_id"]}">Validation rules</a>' if v else '<span class="muted">-</span>'}</td>
            <td class="nowrap small">{_date(r['publication_date'])}</td></tr>""")
    nf = repo.query("SELECT count(*) n FROM v_current_documents WHERE source='incometaxindia_forms'")[0]["n"]
    forms_card = (f"""<div class="card"><h2>Income-tax Act, 2025 and Rules, 2026: forms and section map</h2>
        <p class="small">Every form of the Income-tax Rules, 2026 with the 1962 form it replaces, its CBDT FAQ and guidance
        note, and the corresponding sections of the 1961 and 2025 Acts. Search by an old or new section or form number.
        <a href="/forms">Open Forms &amp; sections &rarr;</a></p></div>""" if nf else "")
    itr_card = f"""<div class="card"><h2>Income tax return forms (ITR)</h2>
        <p class="small muted">Who may use each return, the official utilities and schema, and the CBDT validation rules
        the e-filing portal applies to it. The date is the latest release of the return's utility or rules.</p>
        {('<table><thead><tr><th>Return</th><th>Who can use it</th><th>Taxpayers</th><th>Validation rules</th>'
          '<th>Latest release</th></tr></thead><tbody>' + ''.join(itr_rows) + '</tbody></table>')
         if itr_rows else '<p class="muted">No return forms collected yet. Press Sync now.</p>'}</div>"""
    return f"""<div class="card"><h1>{_domain_badge('income_tax')} Income Tax law</h1>
        <div class="tabs" aria-label="Taxpayer">{tabs}</div>
        <p class="small muted">Filter by the taxpayer you are filing for. CBDT notifications and circulars are under
        <a href="/updates{_q(keep)}">Notifications &amp; Circulars</a>.</p></div>{guide_card}{forms_card}{itr_card}"""


def page_laws(repo, params: dict) -> Response:
    dom = _domain(params)
    dom = "income_tax" if dom == "tds" else dom
    since = _new_since(repo)
    out = []
    for d in ([dom] if dom else DOMAINS):
        table, laws = _statute_table(repo, d, since)
        if d == "gst":
            out.append(f'<div class="card"><h2>{_domain_badge(d)} Laws</h2>{table}</div>')
            continue
        if d == "company_law":
            out.append(f"""<div class="card"><h2>{_domain_badge(d)} Laws</h2>{COMPANY_LAW_GAP}{table}
              <p class="small">MCA notifications (rules made and amended) are under
              <a href="/updates{_q({'domain': d})}">Notifications &amp; Circulars</a>; yearly filings are on
              <a href="/company">ROC filings</a>.</p></div>""")
            continue
        titles = " ".join((r["title"] or "") for r in laws)
        gaps = [t for t, rx in [("Income-tax Act, 2025", r"Income[- ]tax Act,?\s*2025"),
                                ("Income-tax Rules, 2026", r"Income[- ]tax Rules,?\s*2026")]
                if not re.search(rx, titles, re.I)]
        missing = (f'<div class="note"><b>Not in the library yet:</b> {", ".join(gaps)}. No official source the agent '
                   'may collect from publishes it today (India Code has not added the 2025 Act; incometaxindia.gov.in '
                   'refuses automated access). Download the PDF from the official site, put it in '
                   '<code>data/inbox</code> and press Sync now.</div>') if gaps else ""
        out.append(_income_tax_law(repo, params))
        out.append(f"""<div class="card"><details><summary>Statute text (for reference): Income-tax Acts</summary>
            <p class="small">The guides above cite the Income-tax Act, 1961: it governs returns for AY 2026-27
            (financial year 2025-26) and earlier, even though the Income-tax Act, 2025 replaced it from 1 April 2026.
            Use the Act text to check a section the guides refer to.</p>{missing}{table}</details></div>""")
    return _html("Laws", "".join(out), "laws", params)


def page_guide(repo, params: dict) -> Response:
    """Filing guide: short cards per taxpayer type, each checked against the official portal pages it summarises."""
    from . import handbook as hb
    tp = _taxpayer(params) if params.get("taxpayer") != "professional" else None
    tabs = "".join(f'<a href="/guide{_q({}, taxpayer=k)}"{" class=on" if tp == k else ""}>{_e(t)}</a>'
                   for k, t in [(None, "All"), *[(k, v) for k, v in TAXPAYER_GROUPS.items() if k != "professional"]])
    docs = repo.query("""SELECT c.document_id, c.doc_category, c.doc_type, c.title, c.assessment_years, v.clean_text,
                                d.last_seen_at
                         FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
                         JOIN documents d ON d.id = c.document_id
                         WHERE c.doc_type = ANY(%s) AND c.law_domain='income_tax'""", (list(GUIDE_DOC_TYPES),))
    by_cat: dict[str, list[dict]] = {}
    for d in docs:
        by_cat.setdefault(d["doc_category"], []).append(d)
    itr_doc = {d["doc_category"]: d["document_id"] for d in docs
               if d["doc_type"] == "return_form" and "validation rules" not in (d["title"] or "")}
    portal_ays = sorted({a for d in docs if d["doc_type"] == "guide" for a in (d["assessment_years"] or [])})
    warn = ""
    if portal_ays and hb.AY not in portal_ays:
        warn = (f'<div class="note"><b>The portal has moved on to AY {_e(", ".join(portal_ays))}.</b> This guide was '
                f'written for AY {hb.AY}: check each card against the official pages.</div>')
    elif not docs:
        warn = '<div class="note">The official portal pages are not in the library yet, so nothing can be checked. Press Sync now.</div>'

    def card(c: dict) -> str:
        heads, rows = c["table"]
        table = ("<table><thead><tr>" + "".join(f"<th>{_e(h)}</th>" for h in heads) + "</tr></thead><tbody>" +
                 "".join("<tr>" + "".join(f"<td>{_e(v)}</td>" for v in r) + "</tr>" for r in rows) + "</tbody></table>")
        points = ("<ul>" + "".join(f"<li>{_e(p)}</li>" for p in c["points"]) + "</ul>") if c["points"] else ""
        forms = ("<h3>File before the return</h3><table class='small'>" + "".join(
            f"<tr><td class='nowrap'><b>{_e(f)}</b></td><td>{_e(w)}</td><td>{_e(t)}</td></tr>" for f, w, t in c["forms"])
                 + "</table>") if c["forms"] else ""
        itrs = (" ".join(f'<a class="itr" href="/doc/{itr_doc[k]}">{_e(k)}</a>' if k in itr_doc
                         else f'<span class="itr">{_e(k)}</span>' for k in c["itrs"]))
        srcs = [d for cat in c["sources"] for d in by_cat.get(cat, [])]
        found, missing = hb.check(c, [d["clean_text"] or "" for d in srcs]) if srcs else ([], c["checks"])
        links = ", ".join(f'<a href="/doc/{d["document_id"]}">{_e(d["doc_category"])}</a>'
                          for d in srcs if d["doc_type"] == "guide") or "the ITR validation rules"
        if not srcs:
            check = '<span class="muted">Official page not collected yet: not checked.</span>'
        elif missing:
            check = (f'<span class="bad">&#9888; {len(found)} of {len(c["checks"])} figures found on the official page '
                     f'({links}). Verify: {_e(", ".join(missing))}.</span>')
        else:
            check = (f'<span class="ok">&#10003; All {len(found)} figures match the official page</span> '
                     f'<span class="muted">({links})</span>')
        if srcs:
            check += f' <span class="muted">&middot; last checked {_date(max(d["last_seen_at"] for d in srcs))}</span>'
        unv = "".join(f'<div class="muted">Not on the portal pages, check in the Act: {_e(u)}.</div>'
                      for u in c.get("unverified") or [])
        return (f'<div class="card"><h2>{_e(c["title"])} {itrs}</h2><p class="small muted">{_e(c["applies"])}</p>'
                f'{table}{points}{forms}<div class="small" style="margin-top:10px">{check}{unv}</div></div>')

    body = (f"""<div class="card"><h1>Filing guide &middot; AY {hb.AY}</h1>
        <div class="tabs" aria-label="Taxpayer">{tabs}</div>
        <p class="small muted">{_e(hb.LAW_NOTE)} Each card says whether its figures still match the official
        e-filing portal page it summarises. The full official pages are under
        <a href="/laws?domain=income_tax">Laws</a>.</p></div>{warn}"""
            + "".join(card(c) for c in hb.cards_for(tp)) + (_example_card(by_cat) if tp in (None, "company") else ""))
    return _html("Filing guide", body, "guide", {"domain": "income_tax"})


def _example_card(by_cat: dict) -> str:
    """Worked example: domestic company, normal regime + MAT against 115BAA, computed from the portal's own rates."""
    from . import handbook as hb
    src = [d for d in by_cat.get("Domestic Company", []) if d["doc_type"] == "guide"]
    if not src:
        return ""
    ex = hb.company_example(src[0]["clean_text"] or "")
    link = f'<a href="/doc/{src[0]["document_id"]}">Domestic Company page</a>'
    if "missing" in ex:
        return (f'<div class="card"><h2>Worked example: company, normal + MAT or 115BAA</h2><p class="bad small">Hidden: '
                f'the official {link} no longer shows {_e("; ".join(ex["missing"]))}. Re-check the rates first.</p></div>')
    table = ("<table><thead><tr>" + "".join(f"<th>{_e(h)}</th>" for h in ex["heads"]) + "</tr></thead><tbody>" +
             "".join("<tr>" + "".join(f"<td>{'<b>' + _e(v) + '</b>' if r[0] == 'Total' else _e(v)}</td>" for v in r) + "</tr>"
                     for r in ex["rows"]) + "</tbody></table>")
    return f"""<div class="card"><h2>Worked example: company, normal + MAT or 115BAA (AY {hb.AY})</h2>
      <p class="small">{_e(" ".join(ex["facts"]))}</p>{table}
      <p class="summary" style="margin-top:10px">{_e(ex["result"])}</p>
      <ul class="small">{"".join(f"<li>{_e(c)}</li>" for c in ex["caveats"])}</ul>
      <p class="small"><span class="ok">&#10003; Every rate used is quoted on the official {link}</span>
      <span class="muted">(25%, 22%, surcharge 7% / 10%, cess 4%, MAT 15%); the example hides itself if any of them changes.</span></p></div>"""


def page_updates(repo, params: dict) -> Response:
    dom = _domain(params)
    since = _new_since(repo)
    typ = params.get("type") if params.get("type") in UPDATE_DOC_TYPES else None
    cat, year, text = params.get("category") or None, params.get("year") or None, (params.get("q") or "").strip()
    laws = [k for k in (params.get("law") or "").split(",") if k in LAW_KEY_LABELS]
    new_only = params.get("new") == "1"
    high_only = params.get("impact") == "high"
    where, args = ["doc_type = ANY(%s)"], [list(UPDATE_DOC_TYPES)]
    if high_only:
        where.append("document_id = ANY(%s)"); args.append(_high_ids())
    if dom == "tds":
        where.append("law_domain='income_tax' AND document_id = ANY(%s)"); args.append(_TDS["ids"])
    for cond, val in [("law_domain=%s", dom if dom != "tds" else None), ("doc_type=%s", typ), ("doc_category=%s", cat)]:
        if val:
            where.append(cond); args.append(val)
    if year and year.isdigit():
        where.append("extract(year FROM publication_date)=%s"); args.append(int(year))
    if laws:
        where.append("related_laws && %s"); args.append(laws)
    if text:
        where.append("(document_number ILIKE %s OR title ILIKE %s OR plain_summary ILIKE %s)")
        args += [f"%{text}%"] * 3
    if new_only:
        where.append("is_new")
    w = " AND ".join(where)
    total = repo.query(f"SELECT count(*) n FROM v_current_documents WHERE {w}", tuple(args))[0]["n"]
    page = max(1, int(params["page"])) if (params.get("page") or "").isdigit() else 1
    rows = repo.query(f"""SELECT * FROM v_current_documents WHERE {w}
                          ORDER BY publication_date DESC NULLS LAST, document_id DESC LIMIT %s OFFSET %s""",
                      (*args, PAGE_SIZE, (page - 1) * PAGE_SIZE))
    ds, dp = _dom_sql(dom)
    cats = [r["doc_category"] for r in repo.query(
        f"SELECT DISTINCT doc_category FROM v_current_documents WHERE doc_type = ANY(%s) AND doc_category IS NOT NULL"
        f"{ds} ORDER BY 1", (list(UPDATE_DOC_TYPES), *dp))]
    years = [int(r["y"]) for r in repo.query(
        f"SELECT DISTINCT extract(year FROM publication_date) y FROM v_current_documents WHERE doc_type = ANY(%s) "
        f"AND publication_date IS NOT NULL{ds} ORDER BY 1 DESC", (list(UPDATE_DOC_TYPES), *dp))]

    def opts(vals, cur, labels=None):
        return '<option value="">All</option>' + "".join(
            f'<option value="{_e(v)}"{" selected" if str(v) == str(cur) else ""}>{_e((labels or {}).get(v, v))}</option>'
            for v in vals)

    law_opts = [k for k, _ in LAW_KEY_LABELS.items()
                if dom != "company_law" and (not dom or (k.startswith("it") == (dom in ("income_tax", "tds"))))]
    pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
    pager = (f"""<div class="pager">{f'<a href="/updates{_q(params, page=page - 1)}">&larr; Newer</a>' if page > 1 else ''}
        <span class="muted small">Page {page} of {pages}</span>
        {f'<a href="/updates{_q(params, page=page + 1)}">Older &rarr;</a>' if page < pages else ''}</div>""" if pages > 1 else "")
    hidden = f'<input type="hidden" name="domain" value="{_e(dom)}">' if dom else ""
    body = f"""<div class="card"><h1>Notifications &amp; Circulars {_domain_badge(dom) if dom else ''}</h1>
      <p class="muted small">{total:,} found, newest first. <span class="new">NEW</span> = published by the source since your earlier syncs, collected in the last {NEW_DAYS} days. {_IMPACT_KEY}</p>
      <form class="filters">{hidden}
        Type <select name="type">{opts(['notification', 'circular', 'advisory', 'press_release', 'notice'], typ, {'notification': 'Notifications', 'circular': 'Circulars', 'advisory': 'GSTN advisories', 'press_release': 'Press releases', 'notice': 'GSTAT notices'})}</select>
        Related law <select name="law">{opts(law_opts, ','.join(laws), LAW_KEY_LABELS)}</select>
        Category <select name="category">{opts(cats, cat)}</select>
        Year <select name="year">{opts(years, year)}</select>
        <input type="text" name="q" value="{_e(text)}" placeholder="Number or words in subject">
        <label><input type="checkbox" name="new" value="1"{' checked' if new_only else ''}> New only</label>
        <label title="High = changes tax, a rate or a due date"><input type="checkbox" name="impact" value="high"{' checked' if high_only else ''}> High impact only</label>
        <button>Filter</button> <a href="/updates{_q({'domain': dom} if dom else {})}">Clear</a></form>
      {_updates_table(rows, since, show_domain=not dom)}{pager}</div>"""
    return _html("Notifications & Circulars", body, "updates", params)


_IMPACT_KEY = ('Impact: <span class="badge i-high">High</span> changes tax, a rate or a due date; '
               '<span class="badge i-medium">Medium</span> a procedure or form; <span class="badge i-low">Low</span> administrative. '
               '"est." = estimated from the title, no note written yet.')

UPDATES_JS = """
(function(){
  const rows=JSON.parse(document.getElementById('data').textContent), f=document.getElementById('f'),
        out=document.getElementById('out'), info=document.getElementById('info'), pager=document.getElementById('pager');
  const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  let page=1; const TL={advisory:'GSTN advisory',notice:'GSTAT notice',press_release:'Press release'};
  function fill(name,vals){const sel=f.elements[name];vals.forEach(([v,t])=>{const o=document.createElement('option');o.value=v;o.textContent=t;sel.appendChild(o)})}
  fill('category',[...new Set(rows.map(r=>r.cat).filter(Boolean))].sort().map(c=>[c,c]));
  fill('year',[...new Set(rows.map(r=>r.date.slice(0,4)).filter(Boolean))].sort().reverse().map(y=>[y,y]));
  const laws={};rows.forEach(r=>r.laws.forEach((k,i)=>laws[k]=r.lawl[i]));fill('law',Object.entries(laws));
  const h=new URLSearchParams(location.hash.slice(1));
  for(const [k,v] of h){if(f.elements[k]){if(f.elements[k].type==='checkbox')f.elements[k].checked=v==='1';else f.elements[k].value=v}}
  function render(){
    const v=Object.fromEntries(new FormData(f)), q=(v.q||'').toLowerCase().trim();
    const hit=rows.filter(r=>(!v.type||r.type===v.type)&&(!v.category||r.cat===v.category)&&(!v.year||r.date.startsWith(v.year))
      &&(!v.law||v.law.split(',').some(k=>r.laws.includes(k)))&&(!v.new||r.new)&&(!v.impact||r.imp===v.impact)
      &&(!q||(r.num+' '+r.title+' '+r.sum).toLowerCase().includes(q)));
    const pages=Math.max(1,Math.ceil(hit.length/50));page=Math.min(page,pages);
    info.textContent=hit.length.toLocaleString('en-IN')+' found, newest first.';
    out.innerHTML=hit.length?'<table><thead><tr><th>Date</th><th>Number / subject</th><th>Category</th><th>Related law</th></tr></thead><tbody>'+
      hit.slice((page-1)*50,page*50).map(r=>'<tr><td class="nowrap">'+esc(r.dated)+'</td><td><a href="doc-'+r.id+'.html"><b>'+esc(r.num||r.type)+
      '</b></a>'+(TL[r.type]?' <span class="badge t-'+r.type+'">'+TL[r.type]+'</span>':'')+(r.new?' <span class="new">NEW</span>':'')+(r.imp?' <span class="badge i-'+r.imp+'">'+r.imp.charAt(0).toUpperCase()+r.imp.slice(1)+(r.est?' (est.)':'')+'</span>':'')+(r.st?' <span class="badge st-'+r.st+'">'+r.st.charAt(0).toUpperCase()+r.st.slice(1)+'</span>':'')+'<div class="small">'+esc(r.title)+'</div></td><td class="small">'+esc(r.cat)+
      '</td><td class="small">'+esc(r.lawl.join(', ')||'-')+'</td></tr>').join('')+'</tbody></table>':'<p class="muted">Nothing found.</p>';
    pager.innerHTML=pages>1?(page>1?'<a href="#" data-p="-1">&larr; Newer</a> ':'')+'<span class="muted small">Page '+page+' of '+pages+'</span>'+
      (page<pages?' <a href="#" data-p="1">Older &rarr;</a>':''):'';
  }
  pager.onclick=e=>{const p=e.target.dataset.p;if(p){e.preventDefault();page+=+p;render();scrollTo(0,0)}};
  f.oninput=()=>{page=1;render()};f.onsubmit=e=>{e.preventDefault()};
  document.getElementById('clear').onclick=e=>{e.preventDefault();f.reset();page=1;render()};
  render();
})();
"""


def page_updates_static(repo, params: dict) -> bytes:
    """Notifications & Circulars for the static site: all rows embedded as JSON, filtered in the browser."""
    _tds_load(repo)
    _chg(repo)
    dom = _domain(params)
    ds, dp = _dom_sql(dom)
    if not dom:                                      # GST and Income Tax only
        ds, dp = " AND law_domain = ANY(%s)", (list(DOMAINS),)
    rows = repo.query(f"""SELECT document_id, doc_type, document_number, title, doc_category, publication_date,
                                 related_laws, is_new, left(plain_summary, 300) AS summary
                          FROM v_current_documents WHERE doc_type = ANY(%s){ds}
                          ORDER BY publication_date DESC NULLS LAST, document_id DESC""", (list(UPDATE_DOC_TYPES), *dp))
    data = [{"id": r["document_id"], "type": r["doc_type"], "num": r["document_number"] or "", "title": r["title"] or "",
             "cat": r["doc_category"] or "", "date": str(r["publication_date"] or ""), "dated": _date(r["publication_date"]),
             "laws": list(r["related_laws"] or []), "lawl": [LAW_KEY_LABELS.get(k, k) for k in r["related_laws"] or []],
             "new": bool(r["is_new"]), "sum": r["summary"] or "",
             "imp": (_IMP["map"].get(r["document_id"]) or {}).get("impact", ""),
             "est": (_IMP["map"].get(r["document_id"]) or {}).get("impact_basis") == "estimated",
             "st": _status_of(r["document_id"]) or ""} for r in rows]
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    body = f"""<div class="card"><h1>Notifications &amp; Circulars {_domain_badge(dom) if dom else ''}</h1>
      <p class="muted small"><span id="info"></span> <span class="new">NEW</span> = published by the source since the
      earlier syncs, collected in the last {NEW_DAYS} days before this snapshot. {_IMPACT_KEY}</p>
      <form class="filters" id="f">
        Type <select name="type"><option value="">All</option><option value="notification">Notifications</option>
        <option value="circular">Circulars</option><option value="advisory">GSTN advisories</option>
        <option value="press_release">Press releases</option><option value="notice">GSTAT notices</option></select>
        Related law <select name="law"><option value="">All</option></select>
        Category <select name="category"><option value="">All</option></select>
        Year <select name="year"><option value="">All</option></select>
        <input type="text" name="q" placeholder="Number or words in subject">
        <label><input type="checkbox" name="new" value="1"> New only</label>
        <label title="High = changes tax, a rate or a due date"><input type="checkbox" name="impact" value="high"> High impact only</label>
        <a href="#" id="clear">Clear</a></form>
      <div id="out"></div><div class="pager" id="pager"></div></div>
      <script type="application/json" id="data">{blob}</script>"""
    return _page("Notifications & Circulars", body, "updates", params, extra_script=f"<script>{UPDATES_JS}</script>")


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
    rows = repo.query(sql, (int(vno), doc_id) if vno and vno.isdigit() else (doc_id,)) if (not vno or vno.isdigit()) else []
    if not rows:
        return _html("Not found", '<div class="card"><h1>Document not found</h1><a href="/">Back</a></div>',
                     params=params, status=404)
    x = rows[0]
    is_law = x.get("doc_type") in LAW_DOC_TYPES
    is_guide = x.get("doc_type") in GUIDE_DOC_TYPES
    since = _new_since(repo)
    hist = repo.history(x["url"])
    checks = x.get("validation_checks") or {}
    if isinstance(checks, str):
        checks = json.loads(checks)
    chk_rows = "".join(
        f"<tr><td>{_e(k)}</td><td>{_fmt_check(v)}</td></tr>" for k, v in checks.items()) if isinstance(checks, dict) else ""
    ev = "".join(f"<blockquote>{_e(i.get('quote') if isinstance(i, dict) else i)}</blockquote>"
                 for i in _list(x.get("evidence"))) or '<p class="muted">None</p>'
    hist_rows = "".join(f"""<tr><td><a href="/doc/{doc_id}?v={h['version_no']}">v{h['version_no']}</a>{' (current)' if h['is_current'] else ''}</td>
        <td>{_date(h['fetched_at'])}</td><td>{_date(h['superseded_at'])}</td><td>{_date(h['effective_date'])}</td>
        <td class="small">{_e(h['change_summary'])}</td></tr>""" for h in hist)
    related_keys = x.get("related_laws") or []
    meta = [("Law", _domain_badge(x.get("law_domain"))), ("Category", _e(x.get("doc_category"))),
            ("Taxpayers", ", ".join(_e(TAXPAYER_GROUPS.get(t, t)) for t in x.get("taxpayer_types") or []) or "-"),
            ("Type", f"{_e(x.get('doc_type'))} <span class='muted small'>(confidence {_score(x.get('doc_type_confidence'))})</span>"),
            ("Number", _e(x.get("document_number"))), ("Issuing authority", _e(x.get("issuing_authority"))),
            ("Published / enacted", _date(x.get("publication_date"))),
            ("Text updated up to" if is_law else "Effective", _date(x.get("effective_date"))),
            ("Related law", ", ".join(_e(LAW_KEY_LABELS.get(k, k)) for k in related_keys) or "-"),
            ("Sections", _chips(x.get("section_references"))), ("Rules", _chips(x.get("rule_references"))),
            ("Acts", _chips(x.get("acts_referenced"))), ("Categories", _chips(x.get("tax_categories"), "chip cat")),
            ("Assessment years", _chips(x.get("assessment_years"))), ("Financial years", _chips(x.get("financial_years"))),
            ("Amends / supersedes", _chips(x.get("amends_or_supersedes"))), ("Keywords", _chips(x.get("keywords"))),
            ("Extracted by", _e(x.get("extracted_by")))]
    src = [("Official page", f'<a href="{_e(x["url"])}" rel="noreferrer noopener" target="_blank">{_e(x["url"])}</a>'),
           ("Source", _e(x["source"])), ("Version", f"v{x['version_no']}{' (current)' if x['is_current'] else ' (superseded)'}"),
           ("Fetched", _e(x["fetched_at"])), ("First collected", _e(x["first_seen_at"])), ("Format", _e(x["mime_type"])),
           ("Pages", _e(x["page_count"])), ("OCR", f"yes, pages {_e(x['ocr_pages'])}" if x["ocr_used"] else "no"),
           ("Extraction quality", _score(x["extraction_quality"])),
           ("Extraction issues", _bullets(x.get("extraction_issues")))]
    dl = lambda pairs: "<dl>" + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in pairs) + "</dl>"
    original = (f'<a href="/doc/{doc_id}/original?v={x["version_no"]}" target="_blank">Open the original '
                f'{"PDF" if "pdf" in (x["mime_type"] or "") else "document"}</a>' if x.get("original_content") is not None else "")
    text_card = f"""<div class="card"><h2>{'Full text of the law' if is_law else 'Full text'}</h2>
      <p class="small">{original} <span class="muted">&middot; {len(x['clean_text'] or ''):,} characters &middot;
      use Ctrl+F to find a section</span></p>
      {'<pre>' + _e(x['clean_text']) + '</pre>' if is_law else '<details><summary>Show text</summary><pre>' + _e(x['clean_text']) + '</pre></details>'}</div>"""
    if is_guide and "html" in (x["mime_type"] or "") and x.get("original_content") is not None:
        text_card = (f'<div class="card portal">{_safe_html(x["original_content"])}</div>')
    elif is_guide:
        text_card = text_card.replace("<details><summary>Show text</summary>", "").replace("</pre></details>", "</pre>")
    related = ""
    if is_guide:
        rel = []
        if x.get("doc_type") == "guide":
            keys = _guide_itrs(x.get("clean_text") or "")
            rel = repo.query("SELECT document_id, title FROM v_current_documents WHERE doc_type='return_form' "
                             "AND doc_category = ANY(%s) ORDER BY doc_category, title", (keys,)) if keys else []
            head_rel = "Return forms for this taxpayer"
        else:
            rel = repo.query("SELECT document_id, title FROM v_current_documents WHERE doc_type='return_form' "
                             "AND doc_category=%s AND document_id<>%s ORDER BY title", (x.get("doc_category"), doc_id))
            rel += repo.query("SELECT document_id, title FROM v_current_documents WHERE doc_type='guide' "
                              "AND taxpayer_types && %s AND taxpayer_types <> '{professional}' ORDER BY document_id",
                              (list(x.get("taxpayer_types") or []),))
            head_rel = "Related"
        if rel:
            related = (f'<div class="card"><h2>{head_rel}</h2><ul>' + "".join(
                f'<li><a href="/doc/{r["document_id"]}">{_e(r["title"])}</a></li>' for r in rel) + "</ul></div>")
    elif is_law and related_keys:
        rel = repo.query("""SELECT * FROM v_current_documents WHERE doc_type = ANY(%s) AND related_laws && %s
                            ORDER BY publication_date DESC NULLS LAST, document_id DESC LIMIT 30""",
                         (list(UPDATE_DOC_TYPES), related_keys))
        n = repo.query("SELECT count(*) n FROM v_current_documents WHERE doc_type = ANY(%s) AND related_laws && %s",
                       (list(UPDATE_DOC_TYPES), related_keys))[0]["n"]
        related = f"""<div class="card"><h2>Notifications &amp; circulars under this law ({n:,})</h2>
          {_updates_table(rel, since, show_domain=False)}
          <p><a href="/updates{_q({'domain': x.get('law_domain'), 'law': ','.join(related_keys)})}">All {n:,} &rarr;</a></p></div>"""
    elif not is_law and related_keys:
        laws = repo.query("SELECT document_id, title FROM v_current_documents WHERE doc_type = ANY(%s) "
                          "AND related_laws && %s ORDER BY (doc_type<>'act'), title", (list(LAW_DOC_TYPES), related_keys))
        if laws:
            related = ('<div class="card"><h2>Related law</h2><ul>' + "".join(
                f'<li><a href="/doc/{r["document_id"]}">{_e(r["title"])}</a></li>' for r in laws) + "</ul></div>")
    summary = (f"""<div class="card"><h2>Summary {_badge(x.get('validation_status'))}
        <span class="small muted">score {_score(x.get('validation_score'))} | review: {_e(x.get('review_status'))} | model: {_e(x.get('model'))}</span></h2>
        <p class="summary">{_e(x.get('plain_summary'))}</p>
        <h3>Key points</h3>{_bullets(x.get('key_points'))}<h3>Conditions</h3>{_bullets(x.get('conditions'))}
        <h3>Who is affected</h3><p>{_e(x.get('who_is_affected')) or '<span class=muted>-</span>'}</p>
        <h3>Action required</h3><p>{_e(x.get('action_required')) or '<span class=muted>-</span>'}</p>
        <h3>Evidence quoted from the source</h3>{ev}</div>"""
               if x.get("summary_id") else '<div class="card"><p class="muted">No summary for this version.</p></div>')
    validation = (f"""<div class="card"><h2>Validation</h2><h3>Issues</h3>{_bullets(x.get('validation_issues'))}
        {'<h3>Checks</h3><table>' + chk_rows + '</table>' if chk_rows else ''}
        {f"<h3>Reviewer</h3><p>{_e(x.get('reviewer'))}: {_e(x.get('review_notes'))}</p>" if x.get('reviewer') else ''}</div>"""
                  if x.get("summary_id") else "")
    back = "/laws" if is_law or is_guide else "/updates"
    pnote = "" if is_law or is_guide or not x["is_current"] else _note_card(repo, x)
    vbox = _verification_html(repo, doc_id) if x["is_current"] else ""
    if is_guide:
        tps = x.get("taxpayer_types") or []
        back_q = _q({"domain": "income_tax", "taxpayer": tps[0] if len(tps) == 1 else None})
        head = f"""<p><a href="/laws{back_q}">&larr; Income Tax law</a></p>
          <div class="card"><h1>{_e(x.get('title'))}</h1>
          <p>{_domain_badge(x.get('law_domain'))} {' '.join('<span class="chip">' + _e(TAXPAYER_GROUPS.get(t, t)) + '</span>' for t in tps)}
          {' '.join('<span class="chip">AY ' + _e(a) + '</span>' for a in x.get('assessment_years') or [])}</p>
          <p class="small muted">Source: Income Tax Department e-filing portal &middot; version {x['version_no']} collected
          {_date(x['fetched_at'])} &middot; <a href="{_e(x.get('detail_page_url') or x['url'])}" target="_blank" rel="noreferrer noopener">official page</a></p>
          {vbox}</div>"""
    else:
        head = ""
    head = head or f"""<p><a href="{back}{_q({'domain': x.get('law_domain')})}">&larr; {'Laws' if is_law else 'Notifications &amp; Circulars'}</a></p>
      <div class="card"><h1>{_e(x.get('title') if is_law else (x.get('document_number') or x.get('listing_title') or 'Document ' + str(doc_id)))}</h1>
      <p>{_domain_badge(x.get('law_domain'))} {_badge(x.get('law_status')) if is_law else ''}
      {'' if is_law else _e(x.get('title'))}</p>
      <p class="small muted">{'Enacted ' + _date(x.get('publication_date')) if is_law and x.get('publication_date') else _date(x.get('publication_date'))}
      {(' &middot; text updated up to ' + _date(x.get('effective_date'))) if is_law and x.get('effective_date') else ''}
      &middot; version {x['version_no']} collected {_date(x['fetched_at'])}</p>{vbox}</div>"""
    links = _links_card(repo, doc_id) if x["is_current"] else ""
    if is_guide:
        body = head + related + text_card + f'<div class="card"><h2>Details</h2>{dl(meta)}</div>' + summary + validation
    elif is_law:
        body = head + _law_history_card(repo, x.get("title") or "") + related + text_card + f'<div class="card"><h2>Details</h2>{dl(meta)}</div>' + summary + validation
    else:
        body = (head + links + pnote + summary.replace("<h2>Summary ", "<h2>Automatic extract ", 1) + related
                + f'<div class="card"><h2>Extracted metadata</h2>{dl(meta)}</div>' + text_card + validation)
    body += (f'<div class="card"><h2>Source and extraction</h2>{dl(src)}</div>'
             f"""<div class="card"><h2>Version history</h2><table><thead><tr><th>Version</th><th>Fetched</th><th>Superseded</th>
             <th>Effective</th><th>Changes</th></tr></thead><tbody>{hist_rows}</tbody></table></div>""")
    return _html(x.get("document_number") or x.get("title") or "Document", body,
                 "laws" if is_law or is_guide else "updates",
                 {"domain": x.get("law_domain")} if x.get("law_domain") in DOMAINS else {},
                 extra_script="" if STATIC["on"] else f"<script>{VERIFY_JS}</script>")


def _note_card(repo, x: dict) -> str:
    """The plain-English note (P7) for a notification / circular, with its check label and the official source."""
    from datetime import date as _dt
    from . import notes
    rr = repo.query("SELECT reviewer, verified_hash, verified_at FROM record_reviews WHERE document_id=%s",
                    (x["document_id"],))
    info = notes.for_row({"url": x["url"], "content_hash": x["content_hash"], "document_number": x.get("document_number"),
                          "title": x.get("title"), **(rr[0] if rr else {"reviewer": None})})
    src = x["detail_page_url"] if "#" in (x.get("url") or "") and x.get("detail_page_url") else x.get("url")
    link = f'<a href="{_e(src)}" target="_blank" rel="noreferrer noopener">official source</a>'
    imp = (f'<span class="badge i-{info["impact"]}">{info["impact"].capitalize()} impact'
           f'{" (estimated)" if info["impact_basis"] == "estimated" else ""}</span> '
           f'<span class="small muted">{_e(notes.IMPACT_HELP[info["impact"]])}</span>')
    if info.get("state") != "current":
        why = (_e(info["label"]) if info.get("state") == "changed" else
               "No plain-English note written for this item yet: read the official text.")
        return f'<div class="card pnote"><h2>Plain-English note</h2><p>{imp}</p><p class="small muted">{why} ({link})</p></div>'
    n = info["note"]
    tags = "".join(f'<span class="tag">{_e(notes.tag_label(t))}</span>' for t in n.get("applies_to") or [])
    eff = f' &middot; effective {_date(_dt.fromisoformat(n["effective_date"]))}' if n.get("effective_date") else ""
    return f"""<div class="card pnote"><h2>Plain-English note</h2><p>{imp}</p>
      <p class="summary">{_e(n["summary_plain"])}</p>
      <h3>CA action</h3><p>{_e(n["ca_action"])}</p>
      <h3>Who is affected</h3><p>{tags or '<span class=muted>-</span>'}</p>
      <p class="lbl">{_e(info["label"])}{eff} &middot; written from the {link}; check it before relying on it.</p></div>"""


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
    if vno and not vno.isdigit():
        vno = None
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
    dom = _domain(params)
    if not q:
        return _html("Search", '<div class="card"><h1>Search</h1><p class="muted">Type a query in the search box.</p></div>',
                     params=params)
    hits = repo.search(embed(q), k=40 if dom else 15)
    ids = {h["url"]: _doc_row(repo, h["url"]) for h in hits}
    hits = [h for h in hits if ids.get(h["url"]) and (not dom or ids[h["url"]]["law_domain"] == dom or
            (dom == "tds" and ids[h["url"]]["document_id"] in _TDS["ids"]))][:15]
    items = "".join(f"""<tr><td><b>{_score(h['similarity'])}</b></td><td><a href="/doc/{ids[h['url']]['document_id']}">
        {_e(h['document_number'] or h['title'])}</a> {_domain_badge(ids[h['url']]['law_domain'])}
        <span class="muted small">[{_e(h['doc_type'])}] {_e(h['kind'])}</span>
        <div class="small">{_e(h['title'])}</div><div class="small muted">{_e(h['content'][:300])}...</div></td></tr>"""
                    for h in hits)
    body = f"""<div class="card"><h1>Search: {_e(q)}</h1><p class="muted small">Semantic similarity over document text and summaries.</p>
      {'<table><thead><tr><th>Score</th><th>Match</th></tr></thead><tbody>' + items + '</tbody></table>' if hits else '<p>No matches.</p>'}</div>"""
    return _html("Search", body, params=params, q=q)


def _doc_row(repo, url: str) -> dict | None:
    r = repo.query("SELECT document_id, law_domain FROM v_current_documents WHERE url=%s", (url,))
    return r[0] if r else None


VERIFY_JS = """
document.querySelectorAll('form.verify').forEach(f=>f.onsubmit=e=>{
  e.preventDefault();const d=Object.fromEntries(new FormData(f));const out=f.querySelector('.vmsg');
  if(!d.reviewer){out.textContent='Enter your name first.';return}
  localStorage.setItem('reviewer',d.reviewer);
  fetch('/api/verify',{method:'POST',headers:{'X-Requested-With':'taxagent','Content-Type':'application/json'},
    body:JSON.stringify(d)}).then(r=>r.json()).then(r=>{out.textContent=r.error||'Verified. Refresh to update.';
    if(!r.error)f.querySelector('button').disabled=true});
});
document.querySelectorAll('form.verify input[name=reviewer]').forEach(i=>{if(!i.value)i.value=localStorage.getItem('reviewer')||''});
"""


def _verify_form(doc_id: int, status: str = "in-force") -> str:
    if STATIC["on"]:
        return ""
    opts = "".join(f'<option{" selected" if s == status else ""}>{s}</option>'
                   for s in ("in-force", "announced", "superseded", "rescinded"))
    return f"""<form class="verify small"><input type="hidden" name="id" value="{doc_id}">
      <input type="text" name="reviewer" placeholder="Reviewer name" aria-label="Reviewer name" size="14">
      <select name="status" aria-label="Status">{opts}</select>
      <input type="text" name="notes" placeholder="Notes (optional)" aria-label="Notes" size="28">
      <input type="text" name="superseded_by" placeholder="Superseded by (if any)" aria-label="Superseded by" size="16">
      <button type="submit">Mark verified</button><span class="vmsg muted"></span></form>"""


def _verification_html(repo, doc_id: int) -> str:
    from . import verify as vf
    r = vf.records(repo, ("gst", "income_tax", "other"), doc_id)
    if not r:
        return ""
    r = r[0]
    cls = "verified" if r["verification"].startswith("verified") else "changed" if "changed" in r["verification"] else "unverified"
    link = {"ok": '<span class="ok">opens</span>', "broken": '<span class="bad">broken</span>',
            "blocked": '<span class="bad">refused by the site</span>', "error": '<span class="bad">did not answer</span>'}.get(
        r["link_check"] or "", '<span class="muted">not checked yet</span>')
    return (f'<div class="vbox"><span><b>Status</b> <span class="badge v-{cls}">{_e(r["status"])}</span> '
            f'{_e(r["verification"])}{(" on " + _e(r["verified_on"])) if r["verified_on"] and cls == "verified" else ""}</span>'
            f'<span><b>Last checked</b> {_e(r["last_checked"] or "-")}</span><span><b>Source link</b> {link}</span>'
            f'<span><b>Record id</b> <code>{_e(r["id"])}</code></span>'
            + (f'<span><b>Superseded by</b> {_e(r["superseded_by"])}</span>' if r["superseded_by"] else "")
            + f'</div>{_verify_form(doc_id, r["status"] if r["status"] != "unverified" else "in-force") if cls != "verified" else ""}')


def page_health(repo, params: dict) -> Response:
    from . import verify as vf
    h = vf.health(repo)
    recs = vf.records(repo)
    ver = {"verified": 0, "changed": 0, "unverified": 0}
    for r in recs:
        ver["verified" if r["verification"].startswith("verified") else "changed" if "changed" in r["verification"]
            else "unverified"] += 1
    missing = [r for r in recs if not r["source_url"] or not r["last_checked"]]
    c = h["counts"]
    when = _ist(h["last_run"]) if h["last_run"] else "never"
    stats = "".join(f'<div class="stat"><div>{v:,}</div><span>{t}</span></div>' for t, v in [
        ("Records", len(recs)), ("Links checked", h["checked"]), ("Opened", c.get("ok", 0)),
        ("Broken", c.get("broken", 0)), ("Refused / no answer", c.get("blocked", 0) + c.get("error", 0)),
        ("Verified by a CA", ver["verified"]), ("Source changed since verified", ver["changed"]),
        ("Not yet verified", ver["unverified"])])
    rows = "".join(f"""<tr><td><a href="/doc/{p['document_id']}">{_e(p['document_number'] or p['title'])}</a>
        <div class="small muted">{_e(p['source'])}</div></td><td>{_e(p['result'])}{' &middot; file changed' if p.get('hash_changed') else ''}</td>
        <td class="small">{_e(p['message'] or '')}</td><td class="small"><a href="{_e(p['url'])}" target="_blank" rel="noreferrer noopener">{_e(p['url'][:90])}</a></td>
        <td class="small nowrap">{_date(p['checked_at'])}</td></tr>""" for p in h["problems"][:500])
    problems = (f"""<table><thead><tr><th>Record</th><th>Result</th><th>Detail</th><th>Official link</th><th>Checked</th></tr></thead>
        <tbody>{rows}</tbody></table>""" if h["problems"] else
                ('<p class="ok">No broken links: every checked source opened.</p>' if h["checked"] else
                 '<p class="muted">No link check has run yet.</p>'))
    body = f"""<div class="card"><h1>Source health</h1>
      <p class="small muted">Every record links to its official source. The link check opens each one (politely, a few
      seconds apart per site); last run: {_e(when)}. A site that refuses automated access is listed, not worked around.
      A record stays <b>unverified</b> until a CA checks it against the source and signs it off; if the source file changes
      afterwards it goes back to the review queue. Records missing a source link or last-checked date: <b>{len(missing)}</b>.</p>
      <div class="stats">{stats}</div>
      <p class="small"><a href="records.json">Download every record (JSON)</a> &middot; fields: id, law, type, number, title,
      issued_by, issue_date, effective_date, act_version, sections, rules, forms, applies_to, summary_plain, ca_action,
      amends, superseded_by, status, source_url, source_pdf_hash, language, last_checked.</p></div>
      <div class="card"><h2>Links that need attention ({len(h['problems']):,})</h2>{problems}</div>"""
    if not STATIC["on"]:
        body = body.replace('href="records.json"', 'href="/records.json"')
    return _html("Source health", body, "health", params)


FORMS_JS = """
(function(){
  const D=JSON.parse(document.getElementById('fdata').textContent), q=document.getElementById('fq'),
        so=document.getElementById('smap'), fo=document.getElementById('ftab'), cnt=document.getElementById('fcount');
  const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const doc=id=>D.docbase.replace('ID',id);
  const norm=s=>String(s||'').toLowerCase().replace(/form\s*(no\.?)?\s*/g,'').replace(/section\s*|sec\.?\s*|rule\s*/g,'').replace(/\s+/g,'');
  function hitSec(field,t){return String(field||'').split(/\s*(?:,|;|&|\band\b|\/|\[|\])\s*/).some(x=>{x=norm(x);return x===t||x.startsWith(t+'(')})}
  function render(){
    const raw=q.value.trim(), t=norm(raw), words=raw.toLowerCase().split(/\s+/).filter(Boolean);
    const isNum=/^\d/.test(t);
    const sm=D.map.filter(r=>!t||hitSec(r.section_1961,t)||hitSec(r.section_2025,t)||(!isNum&&words.every(w=>(r.subject+' '+r.forms.join(' ')).toLowerCase().includes(w))));
    const fm=D.forms.filter(r=>!t||norm(r.form_2026)===t||norm(r.form_1962)===t||hitSec(r.section_1961,t)||hitSec(r.section_2025,t)||
      norm(r.rule_1962)===t||norm(r.rule_2026)===t||(!isNum&&words.every(w=>(r.description+' '+r.form_1962).toLowerCase().includes(w))));
    cnt.textContent=raw?(sm.length+' section'+(sm.length==1?'':'s')+' and '+fm.length+' form'+(fm.length==1?'':'s')+' match "'+raw+'"'):'';
    so.innerHTML=sm.length?sm.slice(0,raw?500:80).map(r=>'<tr><td class="nowrap"><b>'+esc(r.section_1961||'-')+'</b></td><td class="nowrap"><b>'+
      esc(r.section_2025||'-')+'</b></td><td class="small">'+esc(r.subject)+'<div class="muted">'+esc(r.forms.join(', '))+'</div></td><td class="small">'+
      (r.source_document_id?'<a href="'+doc(r.source_document_id)+'">CBDT FAQ</a>':'<a href="'+esc(r.source_url)+'">CBDT FAQ</a>')+'</td></tr>').join('')+
      (!raw&&sm.length>80?'<tr><td colspan=4 class="muted small">Showing 80 of '+sm.length+'. Search to see the rest.</td></tr>':'')
      :'<tr><td colspan=4 class="muted">No section in the map matches. The map lists only sections that a CBDT form FAQ names.</td></tr>';
    fo.innerHTML=fm.length?fm.map(r=>'<tr><td class="nowrap"><b>'+esc(r.form_2026)+'</b></td><td class="nowrap">'+esc(r.form_1962)+'</td><td class="small">'+
      esc(r.description)+'</td><td class="small nowrap">'+esc(r.section_1961)+(r.section_2025?' &rarr; '+esc(r.section_2025):'')+
      (r.rule_2026?'<div class="muted">Rule '+esc(r.rule_1962||'-')+' &rarr; '+esc(r.rule_2026)+'</div>':'')+'</td><td class="small nowrap">'+
      (r.faq_doc?'<a href="'+doc(r.faq_doc)+'">FAQs</a>':(r.faq_url?'<a href="'+esc(r.faq_url)+'">FAQs</a>':''))+' '+
      (r.note_doc?'<a href="'+doc(r.note_doc)+'">Guidance</a>':(r.note_url?'<a href="'+esc(r.note_url)+'">Guidance</a>':''))+'</td></tr>').join('')
      :'<tr><td colspan=5 class="muted">No form matches.</td></tr>';
  }
  q.addEventListener('input',()=>{history.replaceState(null,'',q.value?'#q='+encodeURIComponent(q.value):location.pathname);render()});
  const h=new URLSearchParams(location.hash.slice(1)); if(h.get('q'))q.value=h.get('q');
  render();
})();
"""


def page_forms(repo, params: dict) -> Response:
    from . import formsmap
    data = formsmap.load(repo)
    forms, smap = data["forms"], data["section_map"]
    if not forms:
        body = ('<div class="card"><h1>Forms &amp; sections</h1><p class="muted">The CBDT forms table is not in the '
                'library yet. Press Sync now.</p></div>')
        return _html("Forms & sections", body, "forms", {"domain": "income_tax"})
    blob = json.dumps({"forms": forms, "map": smap, "docbase": "doc-ID.html" if STATIC["on"] else "/doc/ID"},
                      ensure_ascii=False, default=str).replace("</", "<\\/")
    faqs = "".join(f'<li><a href="/doc/{f["document_id"]}">{_e(f["title"])}</a></li>' for f in data["faqs"])
    with_sec = sum(1 for f in forms if f["section_2025"])
    body = f"""<div class="card"><h1>Forms &amp; sections: Income-tax Act, 2025 and Income-tax Rules, 2026</h1>
      <p class="small muted">The Income-tax Act, 2025 and the Income-tax Rules, 2026 apply from tax year 2026-27
      (1 April 2026); returns for AY 2026-27 and earlier years stay under the Income-tax Act, 1961 and the 1962 Rules.
      Below: every form of the 2026 Rules with the 1962 form it replaces ({len(forms)} forms, from the
      <a href="/doc/{data['table_doc']}">CBDT forms table</a>), and the sections and rules each form's CBDT FAQ gives as
      corresponding under the two Acts ({with_sec} forms). Values are copied as the FAQ states them; sections that no
      form FAQ names are not in the map. Last checked {_e(data['checked'] or '-')}.</p>
      <p><input type="text" id="fq" placeholder="Search: section 43B, 139(1), Form 3CD, 10-IC, audit report..." aria-label="Search forms and sections"
       style="width:min(520px,100%);font-size:15px;padding:8px 10px"> <span id="fcount" class="small muted"></span></p></div>
      <div class="card"><h2>Section map: Income-tax Act, 1961 &rarr; Income-tax Act, 2025 ({len(smap)} rows)</h2>
      <table><thead><tr><th>1961 Act</th><th>2025 Act</th><th>Subject (form)</th><th>Stated in</th></tr></thead>
      <tbody id="smap"></tbody></table></div>
      <div class="card"><h2>Forms: Income-tax Rules, 2026 &larr; 1962</h2>
      <table><thead><tr><th>2026 form</th><th>1962 form</th><th>Description</th><th>Sections (1961 &rarr; 2025)</th><th>CBDT</th></tr></thead>
      <tbody id="ftab"></tbody></table></div>
      {'<div class="card"><h2>CBDT FAQs on the Income-tax Act, 2025</h2><ul>' + faqs + '</ul></div>' if faqs else ''}
      <script type="application/json" id="fdata">{blob}</script>"""
    return _html("Forms & sections", body, "forms", {"domain": "income_tax"}, extra_script=f"<script>{FORMS_JS}</script>")


def _tds_forms_count(repo) -> int:
    from . import tds
    return sum(len(g["forms"]) for g in tds.load(repo)["groups"])


def page_tds(repo, params: dict) -> Response:
    from . import tds
    data = tds.load(repo)
    since = _new_since(repo)
    doc = lambda i: f"/doc/{i}"                                    # noqa: E731

    def form_rows(forms):
        return "".join(f"""<tr><td class="nowrap"><b>Form No. {_e(f['form_2026'])}</b><div class="small muted">was {_e(f['form_1962'])}</div></td>
          <td class="small">{_e(f['description'])}</td>
          <td class="small nowrap">{_e(f['section_1961'] or '-')}<div>&darr; {_e(f['section_2025'] or '-')}</div></td>
          <td class="small">{_e(f['due']) if f['due'] else '<span class="muted">Not stated in the FAQ.</span>'}</td>
          <td class="small nowrap">{f'<a href="{doc(f["faq_doc"])}">FAQs</a>' if f['faq_doc'] else ''}
          {f' <a href="{doc(f["note_doc"])}">Guidance</a>' if f['note_doc'] else ''}
          <div class="muted">checked {_e(f['last_checked'] or '-')}</div></td></tr>""" for f in forms)

    head = ("<tr><th>2026 Rules form</th><th>What it is</th><th>Section<br>1961 &darr; 2025 Act</th>"
            "<th>Due date (as the CBDT FAQ states it)</th><th>Source</th></tr>")
    groups = "".join(f"""<div class="card"><h2>{_e(g['label'])}</h2>
      <table><thead>{head}</thead><tbody>{form_rows(g['forms'])}</tbody></table></div>""" for g in data["groups"] if g["forms"])
    pages = ""
    for p in data["pages"]:
        secs = "".join(f"""<details{' open' if t['key'] in ('deposit', 'statements') else ''}><summary><b>{_e(t['label'])}</b></summary>
          {''.join(f'<h4>{_e(x["title"])}</h4><div class="small">{_safe_html(("<div>" + x["html"] + "</div>").encode("utf-8"))}</div>' for x in t['panels'])}
          </details>""" for t in p["topics"])
        pages += f"""<div class="card"><h2>{_e(p['title'])}</h2>
          <p class="small muted">Shown as written on <a href="{_e(p['url'])}" target="_blank" rel="noreferrer noopener">{_e(p['url'])}</a>
          (copy in the library: <a href="{doc(p['document_id'])}">record</a>, last checked {_e(p['last_checked'] or '-')}).
          These sections give the position under the Income-tax Act, 1961.</p>{secs}</div>"""
    if not data["pages"]:
        pages = ('<div class="card"><p class="muted">CBDT\'s deductor and collector pages are not in the library yet. '
                 'Press Sync now.</p></div>')
    srows = "".join(f"""<tr><td class="nowrap"><b>{_e(r['section_1961'] or '-')}</b></td><td class="nowrap"><b>{_e(r['section_2025'] or '-')}</b></td>
        <td class="small">{_e(r['subject'])}<div class="muted">{_e(', '.join(r['forms']))}</div></td>
        <td class="small"><a href="{doc(r['source_document_id'])}">CBDT FAQ</a></td></tr>""" for r in data["section_map"])
    ds, dp = _dom_sql("tds")
    upd = repo.query(f"""SELECT * FROM v_current_documents WHERE doc_type = ANY(%s){ds}
                         ORDER BY publication_date DESC NULLS LAST, document_id DESC""", (list(UPDATE_DOC_TYPES), *dp))
    body = f"""<div class="card"><h1>{_domain_badge('tds')} TDS &amp; TCS</h1>
      <p>From official CBDT documents only, each linked. Under the Income-tax Act, 2025 (tax year 2026-27 onwards) TDS sits in
      section 393 and TCS in section 394, with statements in section 397 and certificates in section 395; the 1961 Act
      (FY 2025-26 and earlier) uses sections 192 to 206C.</p>
      <div class="note"><b>No TDS rate table yet.</b> CBDT publishes its TDS rate chart on
      <a href="{_e(data['rate_chart_page'])}" target="_blank" rel="noreferrer noopener">incometaxindia.gov.in &rsaquo; Tax Rates</a>
      in a document viewer that refuses automated access, and the text of the Income-tax Act, 2025 (the section 393 table)
      is not published where it can be collected. Rather than show rates that cannot be checked against the official
      source, the library shows none. TCS rates under the 1961 Act are below, as CBDT's Tax Collector page gives them.</div>
      <p class="small"><a href="/updates?domain=tds">TDS / TCS notifications and circulars ({len(upd)})</a> &middot;
      <a href="/forms">All forms and the section map</a></p></div>
      {groups}{pages}
      <div class="card"><h2>TDS / TCS sections: 1961 Act &rarr; 2025 Act ({len(data['section_map'])})</h2>
      <p class="small muted">As each CBDT form FAQ states them. Where a FAQ lists several sections together they are shown together,
      as written.</p>
      <table><thead><tr><th>1961 Act</th><th>2025 Act</th><th>Subject (form)</th><th>Stated in</th></tr></thead><tbody>{srows}</tbody></table></div>
      <div class="card"><h2>TDS / TCS notifications and circulars</h2>{_updates_table(upd, since, show_domain=False)}</div>"""
    return _html("TDS & TCS", body, "tds", {"domain": "tds"})


def _ist(d) -> str:
    return d.astimezone(timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %Y %H:%M IST")


def page_review(repo, params: dict) -> Response:
    from . import verify as vf
    recs = vf.records(repo)
    todo = [r for r in recs if "changed" in r["verification"]] + [r for r in recs if r["verification"].startswith("not yet")]
    vrows = "".join(f"""<tr><td><a href="/doc/{r['document_id']}">{_e(r['number'] or r['title'])}</a>
        <div class="small muted">{_e(r['title'] if r['number'] else '')}</div></td><td class="small">{_e(r['law'])} &middot; {_e(r['type'])}</td>
        <td class="nowrap small">{_e(r['issue_date'] or '')}</td><td class="small">{_e(r['verification'])}</td>
        <td>{_verify_form(r['document_id'])}</td></tr>""" for r in todo[:100])
    vcard = f"""<div class="card"><h1>Records to verify ({len(todo):,})</h1>
      <p class="muted small">Open the record, compare it with the official source, then mark it verified. Records whose
      source changed since they were verified come first, then the newest. Also from the command line:
      <code>python -m taxagent verify ID --reviewer NAME [--status in-force|announced|superseded|rescinded]</code>.
      Showing the first 100.</p>
      {'<table><thead><tr><th>Record</th><th>Law</th><th>Issued</th><th>Why</th><th>Sign off</th></tr></thead><tbody>' + vrows + '</tbody></table>'
       if todo else '<p>Every record is verified.</p>'}</div>"""
    rows = repo.review_queue(200)
    trs = "".join(f"""<tr><td><a href="/doc/{(_doc_row(repo, r['url']) or {}).get('document_id', 0)}">{_e(r['document_number'] or r['url'])}</a>
        <div class="small">{_e(r['title'])}</div></td><td>{_badge(r['validation_status'])}</td><td>{_score(r['validation_score'])}</td>
        <td>{_bullets(r['validation_issues'])}</td><td class="small">summary_id {r['summary_id']}</td></tr>""" for r in rows)
    body = vcard + f"""<div class="card"><h1>Summaries to check ({len(rows)})</h1>
      <p class="muted small">Summaries that did not pass validation. Approve or reject with
      <code>python -m taxagent review --approve ID --reviewer NAME</code>.</p>
      {'<table><thead><tr><th>Document</th><th>Status</th><th>Score</th><th>Issues</th><th></th></tr></thead><tbody>' + trs + '</tbody></table>'
       if rows else '<p>Nothing is waiting for review.</p>'}</div>"""
    return _html("Review queue", body, "review", params, extra_script=f"<script>{VERIFY_JS}</script>")


def page_runs(repo, params: dict) -> Response:
    runs = repo.query("SELECT * FROM processing_runs ORDER BY id DESC LIMIT 50")
    keys = ["discovered", "new", "changed", "unchanged", "duplicate", "error", "passed", "needs_review", "ocr_documents"]
    trs = ""
    for r in runs:
        st = r["stats"] or {}
        trs += (f"<tr><td>#{r['id']}</td><td class='nowrap'>{_e(r['started_at'].strftime('%d %b %Y %H:%M') if r['started_at'] else '')}"
                f"<div class='small muted'>{_e(r['trigger'])}</div></td><td>{_badge((r['status'] or '').split('_')[0] or None)}"
                f" <span class='small'>{_e(r['status'])}</span></td><td class='small'>{_e(', '.join(r['sources'] or []))}</td>"
                + "".join(f"<td>{_e(st.get(k, ''))}</td>" for k in keys) + "</tr>")
        errs = repo.query("SELECT stage, level, message, document_url FROM processing_logs WHERE run_id=%s "
                          "AND level IN ('warning','error') ORDER BY id LIMIT 15", (r["id"],))
        if errs or st.get("source_errors"):
            trs += "<tr><td></td><td colspan='13' class='small'>" + "<br>".join(
                [f"<b>source error</b> {_e(k)}: {_e(v)}" for k, v in (st.get("source_errors") or {}).items()] +
                [f"<b>{_e(e['level'])}</b> [{_e(e['stage'])}] {_e(e['message'][:300])} <span class='muted'>{_e(e['document_url'])}</span>"
                 for e in errs]) + "</td></tr>"
    head = "".join(f"<th>{k.replace('_', ' ')}</th>" for k in keys)
    body = f"""<div class="card"><h1>Runs</h1>{'<table><thead><tr><th>Run</th><th>Started</th><th>Status</th><th>Sources</th>' + head +
      '</tr></thead><tbody>' + trs + '</tbody></table>' if runs else '<p>No runs yet.</p>'}</div>"""
    return _html("Runs", body, "runs", params)


# --------------------------------------------------------------------- sync
SOURCE_LABELS = {"cbic_gst_laws": "GST Acts & Rules (CBIC)", "cbic_gst_notifications": "GST notifications (CBIC)",
                 "cbic_gst_circulars": "GST circulars (CBIC)", "indiacode_income_tax_acts": "Income-tax Acts (India Code)",
                 "incometax_portal_updates": "CBDT notifications (Income Tax portal)",
                 "incometax_portal_guides": "Taxpayer guides (Income Tax portal)",
                 "incometax_portal_itr": "ITR forms and validation rules (Income Tax portal)",
                 "incometaxindia_forms": "Forms under the 2026 Rules, FAQs and guidance notes (CBDT)",
                 "incometaxindia_faqs": "Income-tax Act, 2025 FAQs (CBDT)", "incometaxindia_pages": "TDS / TCS pages (CBDT)", "manual_inbox": "Manual inbox"}


class SyncManager:
    """Runs the agent in a background thread for the 'Sync now' button; one run at a time."""

    def __init__(self, settings, runner: Callable[..., dict] | None = None):
        self.settings = settings
        self._runner = runner or self._run_pipeline
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self.state: dict[str, Any] = {"running": False}

    def _run_pipeline(self, progress, should_stop) -> dict:
        from .ai.llm import LLMClient
        from .db import Repository
        from .pipeline import Pipeline
        with Repository(self.settings.database_url, self.settings.embedding_dim) as repo:
            repo.init_schema()
            return Pipeline(self.settings, repo, LLMClient(self.settings)).run(
                trigger="web", progress=progress, should_stop=should_stop)

    def start(self) -> dict:
        with self._lock:
            if self.state.get("running"):
                return self.status()
            self._cancel.clear()
            self.state = {"running": True, "started_at": datetime.now(timezone.utc).isoformat(), "phase": "starting"}
            self._thread = threading.Thread(target=self._work, name="taxagent-sync", daemon=True)
            self._thread.start()
        return self.status()

    def cancel(self) -> dict:
        if self.state.get("running"):
            self._cancel.set()
        return self.status()

    def _progress(self, ev: dict) -> None:
        st = dict(ev.get("stats") or {})
        st.pop("llm_usage", None)
        self.state.update({k: v for k, v in ev.items() if k != "stats"}, stats=st)

    def _work(self) -> None:
        try:
            stats = self._runner(self._progress, self._cancel.is_set)
            self.state.update(running=False, status=stats.get("status"), stats={k: v for k, v in stats.items()
                                                                                if k != "llm_usage"})
        except Exception as e:  # noqa: BLE001
            log.exception("sync failed")
            self.state.update(running=False, status="failed", error=str(e))
        finally:
            self.state["finished_at"] = datetime.now(timezone.utc).isoformat()

    def status(self) -> dict:
        s = {k: v for k, v in self.state.items()}
        s["cancel_requested"] = self._cancel.is_set()
        s["source_label"] = SOURCE_LABELS.get(s.get("source"), s.get("source"))
        if not s.get("running") and s.get("status"):
            st = s.get("stats") or {}
            s["summary_html"] = (
                f'Last sync {_badge(s["status"].split("_")[0])} {_e(s["status"].replace("_", " "))}: '
                f'{st.get("new", 0):,} new, {st.get("changed", 0):,} changed, {st.get("unchanged", 0):,} unchanged, '
                f'{st.get("error", 0):,} errors' + (f' &middot; <a href="/runs">details</a>'))
            if s.get("error"):
                s["summary_html"] += f' &middot; {_e(s["error"])}'
        return s


def _last_run_summary(repo) -> str:
    r = repo.query("SELECT id, status, finished_at, started_at, stats FROM processing_runs ORDER BY id DESC LIMIT 1")
    if not r:
        return "Not synced yet."
    r = r[0]
    st = r["stats"] or {}
    when = (r["finished_at"] or r["started_at"])
    when = when.astimezone(timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %Y %H:%M IST") if when else ""
    return (f'Last sync {when}: {_e((r["status"] or "").replace("_", " "))}, {st.get("new", 0):,} new, '
            f'{st.get("changed", 0):,} changed &middot; <a href="/runs">details</a>')



# ---------------------------------------------------------------- GST tools (P3)
_GST_CACHE: dict = {}

TYPE_LABELS = {"notification": "Notification", "circular": "Circular", "order": "Order", "press_release": "Press release",
               "advisory": "GSTN advisory", "notice": "GSTAT notice"}


def _gst_key(repo) -> tuple:
    r = repo.query("SELECT count(*) n, max(version_id) v FROM v_current_documents WHERE law_domain='gst'")[0]
    return (r["n"], r["v"])


def _gst_data(repo) -> dict:
    key = _gst_key(repo)
    if _GST_CACHE.get("key") != key:
        from . import gstcouncil, gstguide, gstrates
        _GST_CACHE.update(key=key, rates=gstrates.build(repo), guide=gstguide.build(repo),
                          council=gstcouncil.all_linked(repo),
                          changes={r["form"]: gstguide.latest_changes(repo, r["form"]) for r in gstguide.RETURNS})
    return _GST_CACHE


def _fact(f: dict) -> str:
    if f["state"] == "verified":
        d = f["doc"]
        name = d["document_number"] or d["title"]
        where = f" ({_e(f['where'])})" if f.get("where") else ""
        return (f'{_e(f["value"])} <span class="src small">Source: <a href="/doc/{d["document_id"]}">{_e(name)}</a>{where}: '
                f'&ldquo;{_e(f["quote"])}&rdquo;</span>')
    return f'{_e(f["value"])} <span class="badge unverified" title="{_e(f.get("why", ""))}">unverified</span>'


RATES_JS = """
(function(){
  const ix=JSON.parse(document.getElementById('ratedata').textContent), f=document.getElementById('rf'), out=document.getElementById('rout');
  const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  // the link is built in two parts so the static exporter does not take it for a page link
  const link=(id,t)=>id?'<a hr'+'ef="'+(window.STATIC_SITE?'doc-'+id+'.html':'/doc/'+id)+'">'+esc(t)+'</a>':esc(t);
  const match=(keys,q)=>keys.some(k=>k&&(q.startsWith(k)||k.startsWith(q)));
  function search(){
    const q=f.q.value.trim(), d=q.replace(/\\s/g,'');
    if(q.length<2){out.innerHTML='<p class="muted small">Type at least 2 digits of an HSN code or a word of the description.</p>';return}
    let hit,old;
    if(/^\\d+$/.test(d)){hit=ix.entries.filter(e=>match(e.keys,d));old=ix.old.filter(e=>match(e.keys,d));
      const best=e=>Math.max(0,...e.keys.filter(k=>k&&d.startsWith(k)).map(k=>k.length));hit.sort((a,b)=>best(b)-best(a))}
    else{const w=q.toLowerCase().match(/[a-z]{3,}/g)||[];const ok=e=>w.length&&w.every(x=>e.description.toLowerCase().includes(x));hit=ix.entries.filter(ok);old=ix.old.filter(ok)}
    const rows=hit.slice(0,40).map(e=>{
      const h=(e.history||[]).map(x=>esc(x.change)+' by '+link(x.document_id,x.notification)+(x.in_force?' (in force '+esc(x.in_force)+')':'')+(x.before?': was &ldquo;'+esc(x.before)+'&rdquo;':'')).join('<br>');
      return '<tr><td class="nowrap"><b>'+esc(e.codes||'-')+'</b></td><td class="small">'+esc(e.description)+'</td><td class="nowrap"><b>'+e.gst+'%</b><div class="small muted">CGST '+e.cgst+'% + SGST '+e.cgst+'%<br>or IGST '+e.gst+'%</div></td>'+
        '<td class="small">'+link(e.source.document_id,e.source.notification)+', '+esc(e.schedule)+', S. No. '+esc(e.sno)+(e.source.in_force?'<br>In force from '+esc(e.source.in_force):'')+(h?'<br>'+h:'')+'</td></tr>'}).join('');
    const oldr=old.slice(0,10).map(e=>'<li>'+esc(e.codes)+': '+esc(e.description.slice(0,140))+' &mdash; <b>'+e.gst+'%</b></li>').join('');
    out.innerHTML=(hit.length?'<table><thead><tr><th>HSN</th><th>Description</th><th>Rate</th><th>Source</th></tr></thead><tbody>'+rows+'</tbody></table>'+(hit.length>40?'<p class="muted small">'+(hit.length-40)+' more: narrow the search.</p>':''):'<p>No entry in the rate schedules matches. Goods not listed in any schedule or the exemption list: check the residual entries, or the notification itself.</p>')+
      (oldr?'<h3>Earlier rate (before 22 September 2025)</h3><p class="small muted">From '+link(ix.old_src.document_id,ix.old_src.notification)+' as first issued on '+esc(ix.old_src.issued)+'. Amendments made to it between 2017 and 2025 are not applied here.</p><ul class="small">'+oldr+'</ul>':'');
  }
  f.oninput=search; f.onsubmit=e=>{e.preventDefault();search()}; search();
})();
"""


def _cfact(f: dict) -> str:
    """A ROC fact: its source when verified; otherwise the provision to check."""
    if f["state"] == "verified":
        return _fact(f)
    where = f'<span class="src small">Check: {_e(f["where"])}</span>' if f.get("where") else ""
    return f'{_e(f["value"])} <span class="badge unverified" title="{_e(f.get("why", ""))}">unverified</span>{where}'


def page_company(repo, params: dict) -> Response:
    """Companies Act: ROC filings table, MCA notifications since 1 April 2025, V3 forms and extension circulars."""
    from . import companylaw as cl
    forms = cl.build(repo)
    nver = sum(f["state"] == "verified" for r in forms for f in [r["who"], r["fee"], r["additional"], *r["due"]])
    ntot = sum(1 for r in forms for f in [r["who"], r["fee"], r["additional"], *r["due"]])
    rows = "".join(f"""<tr><td class="nowrap"><b>{_e(r['form'])}</b><div class="small muted">{_e(r['what'])}</div>
        {f'<div class="small muted">{_e(r["variants"])}</div>' if r['variants'] else ''}</td>
        <td class="small">{_cfact(r['who'])}</td><td class="small">{'<br>'.join(_cfact(f) for f in r['due'])}</td>
        <td class="small">{_cfact(r['fee'])}</td><td class="small">{_cfact(r['additional'])}</td></tr>""" for r in forms)
    roc = f"""<div class="card" id="roc"><h1>{_domain_badge('company_law')} ROC filings</h1>
      <p class="small muted">The yearly filings of a company and an LLP with the Registrar of Companies. Each value names the
      provision that states it and quotes its words; the quote is checked against the official text stored in the library
      whenever this page is built. <span class="badge unverified">unverified</span> = the official text is not in the library
      yet (or the words were not found): check the provision shown. {nver} of {ntot} values are verified today.</p>
      {COMPANY_LAW_GAP if nver < ntot else ''}
      <table><thead><tr><th>Form</th><th>Who files</th><th>Due date</th><th>Fee</th><th>Additional fee / penalty</th></tr></thead>
      <tbody>{rows}</tbody></table></div>"""
    ext = cl.v3_and_extensions(repo)
    ext_rows = "".join(f'<tr><td class="nowrap">{_date(r["publication_date"])}</td><td><a href="/doc/{r["document_id"]}">'
                       f'{_e(r["document_number"] or r["title"])}</a><div class="small muted">{_e(r["title"])}</div></td></tr>'
                       for r in ext)
    v3 = f"""<div class="card" id="v3"><h2>V3 forms and extension circulars</h2>
      <p class="small">The V3 (new MCA21) e-forms were notified by Gazette notifications that substitute the forms in the
      Rules: they are listed below (for example the new MGT-7/7A, ADT-1 to ADT-4, AOC-4 XBRL and DIR-3 KYC Web). MCA
      also extends filing dates or waives additional fees by general circular; general circulars are published on
      mca.gov.in only, which refuses automated access, so they appear here once their PDFs are put in
      <code>data/inbox</code>.</p>
      {f'<table><thead><tr><th>Date</th><th>Document</th></tr></thead><tbody>{ext_rows}</tbody></table>' if ext_rows else
       '<p class="small muted">None in the library yet.</p>'}</div>"""
    notes = cl.notifications(repo)
    rules = [r for r in notes if (r.get("category") or "").endswith("(Rules / G.S.R.)")]
    others = [r for r in notes if r not in rules]

    def tbl(rs):
        return "".join(f'<tr><td class="nowrap">{_date(r["publication_date"])}</td><td><a href="/doc/{r["document_id"]}">'
                       f'{_e(r["title"])}</a></td><td class="small muted">{_e(r["document_number"] or "")}</td></tr>' for r in rs)
    lst = f"""<div class="card" id="notifications"><h2>MCA notifications since 1 April 2025</h2>
      <p class="small">From the Gazette of India (egazette.gov.in), Ministry of Corporate Affairs: {len(notes)} notifications.
      Rules and their amendments (G.S.R., Part II Section 3(i)) first; orders such as appointments (S.O.) below.</p>
      <h3>Rules and amendments ({len(rules)})</h3>
      <table><thead><tr><th>Date</th><th>Subject</th><th>Gazette ID</th></tr></thead><tbody>{tbl(rules)}</tbody></table>
      <details><summary>Orders and other notifications ({len(others)})</summary>
      <table><thead><tr><th>Date</th><th>Subject</th><th>Gazette ID</th></tr></thead><tbody>{tbl(others)}</tbody></table></details></div>"""
    return _html("ROC filings", roc + v3 + lst, "company", {"domain": "company_law"})


# -------------------------------------------------------------------- P6: what changed
_CHG: dict = {}


def _chg(repo) -> dict:
    """Relations (superseded / rescinded / amended) and amendment history, rebuilt when the library changes."""
    from . import changes as ch
    k = repo.query("SELECT count(*) n, max(version_id) v FROM v_current_documents")[0]
    key = (k["n"], k["v"])
    if _CHG.get("key") != key:
        hist = ch.history(repo)
        _CHG.update(key=key, rel=ch.relations(repo), hist=hist, hbd=ch.hist_by_doc(hist),
                    laws={law: ch.match_law(repo, law) for law in hist})
    return _CHG


def _status_of(doc_id: int) -> str | None:
    from .changes import status_of
    return status_of((_CHG.get("rel") or {}).get(doc_id))


def _status_badge(doc_id: int) -> str:
    st = _status_of(doc_id)
    return f' <span class="badge st-{st}">{st.capitalize()}</span>' if st else ""


def _doclink(d: dict) -> str:
    return f'<a href="/doc/{d["document_id"]}">{_e(d["number"] or "record " + str(d["document_id"]))}</a>'


def _links_card(repo, doc_id: int) -> str:
    """Status of a notification and its links to the notifications that amend, supersede or rescind it (P6)."""
    from datetime import date as _date_t
    rel = _chg(repo)["rel"].get(doc_id) or {}
    rr = repo.query("SELECT status, superseded_by, reviewer FROM record_reviews WHERE document_id=%s", (doc_id,))
    rows = []
    for kind, label in [("rescinded_by", "Rescinded by"), ("superseded_by", "Superseded by"), ("amended_by", "Amended by"),
                        ("rescinds", "Rescinds"), ("supersedes", "Supersedes"), ("amends", "Amends")]:
        lst = sorted(rel.get(kind) or [], key=lambda d: d["date"] or _date_t.min, reverse=True)
        if lst:
            rows.append(f"<tr><th>{label}</th><td>" + ", ".join(
                f'{_doclink(d)} <span class="small muted">{_date(d["date"])}</span>' for d in lst) + "</td></tr>")
    ban = ""
    if rr and rr[0]["status"] in ("superseded", "rescinded"):
        ban = (f'<p><span class="badge st-{rr[0]["status"]}">{rr[0]["status"].capitalize()}</span> set by reviewer '
               f'{_e(rr[0]["reviewer"])}{": replaced by " + _e(rr[0]["superseded_by"]) if rr[0]["superseded_by"] else ""}.</p>')
    else:
        by = rel.get("rescinded_by") or rel.get("superseded_by")
        if by:
            st = "rescinded" if rel.get("rescinded_by") else "superseded"
            ban = (f'<p><span class="badge st-{st}">{st.capitalize()}</span> by {_doclink(by[0])} '
                   f'({_date(by[0]["date"])}). Found automatically in the wording of that notification: '
                   f'open it to confirm.</p>')
    hb = _chg(repo)["hbd"].get(doc_id) or []
    if hb:
        rows.append("<tr><th>Changes the law</th><td>" + "; ".join(_e(h) for h in hb[:12]) +
                    ' &middot; <a href="/amendments">amendment history</a></td></tr>')
    if not rows and not ban:
        return ""
    return f"""<div class="card"><h2>Status and links</h2>{ban}
      {'<table>' + ''.join(rows) + '</table>' if rows else ''}</div>"""


def _change_html(c: dict) -> str:
    from .changes import side_by_side
    if c["kind"] == "substituted":
        old = new = ""
        for op, a, b in side_by_side(c.get("old"), c.get("new")):
            if op == "equal":
                old += _e(a) + " "
                new += _e(b) + " "
            else:
                old += f"<del>{_e(a)}</del> " if a else ""
                new += f"<ins>{_e(b)}</ins> " if b else ""
        return (f'<table class="diff small"><tr><th>Old words</th><th>New words</th></tr>'
                f'<tr><td>{old}</td><td>{new}</td></tr></table>')
    if c["kind"] == "inserted":
        what = _e(c.get("what") or "text")
        return (f'<p class="small"><b>Inserted</b> ({what}): <ins>{_e(c["new"])}</ins></p>' if c.get("new") else
                f'<p class="small"><b>Inserted</b> ({what}): see the notification for the text.</p>')
    if c["kind"] == "replaced":
        return (f'<p class="small"><b>Replaced</b> {_e(c.get("what") or "")} with: <ins>{_e(c["new"][:900])}</ins></p>'
                if c.get("new") else f'<p class="small"><b>Replaced</b> {_e(c.get("what") or "")}: the new text is in the '
                                     f'notification (it does not quote the earlier text).</p>')
    return f'<p class="small"><b>Omitted</b>: {_e(c.get("what") or "")}</p>'


def _unit_html(law: str, unit: str, rows: list[dict], open_: bool = False) -> str:
    from .changes import unit_slug
    items = "".join(
        f"""<div style="margin:6px 0 10px"><b>{_date(r['date'])}</b> &middot; <a href="/doc/{r['document_id']}">{_e(r['number'] or r['title'])}</a>
        {f'<span class="small muted">effective {_date(r["effective"])}</span>' if r.get('effective') else ''}
        {''.join(_change_html(c) for c in r['changes'][:12])}
        {f'<p class="small muted">and {len(r["changes"]) - 12} more changes in the notification</p>' if len(r['changes']) > 12 else ''}</div>"""
        for r in rows)
    return (f'<details class="unit" id="{unit_slug(law, unit)}"{" open" if open_ else ""}><summary><b>{_e(unit)}</b> '
            f'<span class="small muted">{len(rows)} amendment{"s" if len(rows) != 1 else ""}, latest {_date(rows[0]["date"])}</span>'
            f'</summary>{items}</details>')


def _law_history_card(repo, title: str) -> str:
    from .changes import _unit_order, law_slug
    data = _chg(repo)
    law = next((l for l, d in data["laws"].items() if d and (d["title"] or "") == title), None)
    if not law:
        return ""
    units = data["hist"][law]
    n = sum(len(v) for v in units.values())
    body = "".join(_unit_html(law, u, units[u]) for u in sorted(units, key=_unit_order))
    return f"""<div class="card" id="history"><h2>Amendment history ({n} amendments to {len(units)} provisions)</h2>
      <p class="small muted">From the amending notifications in the library: date, notification, and the old and new
      words as the notification states them. Open a rule or section to see every amendment.
      <a href="/amendments#{law_slug(law)}">All laws</a>.</p>{body}</div>"""


def page_amendments(repo, params: dict) -> Response:
    from .changes import _unit_order, law_slug
    data = _chg(repo)
    laws = sorted(data["hist"], key=lambda l: (data["laws"].get(l) is None,
                                               -sum(len(v) for v in data["hist"][l].values()), l))
    toc = "".join(f'<li><a href="#{law_slug(l)}">{_e(l)}</a> <span class="small muted">'
                  f'{sum(len(v) for v in data["hist"][l].values())} amendments</span></li>' for l in laws)
    cards = []
    for l in laws:
        units = data["hist"][l]
        d = data["laws"].get(l)
        lnk = (f'<a href="/doc/{d["document_id"]}">open the law</a>' if d else
               '<span class="muted">the law itself is not in the library</span>')
        cards.append(f"""<div class="card" id="{law_slug(l)}"><h2>{_e(l)}</h2><p class="small">{lnk}</p>
          {''.join(_unit_html(l, u, units[u]) for u in sorted(units, key=_unit_order))}</div>""")
    body = f"""<div class="card"><h1>Amendment history</h1>
      <p class="small">Every amendment the stored notifications make to an Act or Rules, by section, rule or form: date,
      amending notification, and the old and new words side by side as the notification states them. Insertions show
      the new text; omissions say what goes. Read from the official text of each notification: open the notification
      before relying on a change.</p><ul>{toc}</ul></div>{''.join(cards)}"""
    return _html("Amendment history", body, "changes", {})


def _weeks(repo, n: int = 8) -> list[tuple]:
    from . import changes as ch
    data = _chg(repo)
    today = datetime.now(ch.IST).date()
    out = []
    for i in range(n):
        start = ch.week_start(today) - timedelta(days=7 * i)
        groups: dict[str, list[dict]] = {}
        for it in ch.week_items(repo, start):
            it["line"] = ch.one_line(it, data["hbd"], data["rel"])
            groups.setdefault(it["law_domain"] or "other", []).append(it)
        out.append((start, {d: groups[d] for d in [*DOMAINS, "other"] if d in groups}))
    return out


def page_changes(repo, params: dict) -> Response:
    dom = _domain(params)
    dom = "income_tax" if dom == "tds" else dom
    blocks = []
    for i, (start, groups) in enumerate(_weeks(repo)):
        if dom:
            groups = {k: v for k, v in groups.items() if k == dom}
        if STATIC["on"]:
            groups = {k: v for k, v in groups.items() if k in DOMAINS}
        n = sum(1 for v in groups.values() for it in v if it["kind"] != "import")
        inner = ""
        for d, items in groups.items():
            lis = "".join(
                (f'<li class="small muted">{_e(it["line"])}</li>' if it["kind"] == "import" else
                 f"""<li><a href="/doc/{it['document_id']}"><b>{_e(it.get('document_number') or it.get('title'))}</b></a>{_type_badge(it['doc_type'])}{_status_badge(it['document_id'])}
                 <span class="small muted">{_date(it.get('publication_date'))}</span><div class="small">{_e(it['line'])}</div></li>""")
                for it in items)
            inner += f'<h3>{_domain_badge(d)}</h3><ul>{lis}</ul>'
        title = "This week" if i == 0 else "Last week" if i == 1 else f"Week of {start:%d %b %Y}"
        blocks.append(f"""<div class="card week" id="w{start:%Y%m%d}"><h2>{title} <span class="small muted">{start:%d %b} to
          {(start + timedelta(days=6)):%d %b %Y} &middot; {n} record{'s' if n != 1 else ''} added or changed</span></h2>
          {inner or '<p class="muted">Nothing added or changed.</p>'}</div>""")
    feeds = ('<a href="/changes.xml">RSS feed</a> &middot; <a href="/digest.md">weekly digest (Markdown, ready to email)</a>'
             ' &middot; <a href="/amendments">amendment history by section</a>')
    body = f"""<div class="card"><h1>What changed {_domain_badge(dom) if dom else ''}</h1>
      <p class="small">Every record added to the library or changed on its source, week by week (Monday to Sunday, IST),
      grouped by law, with one line on what changed: the rules or sections a notification amends, the notifications
      it supersedes or rescinds, or its summary. The first import of a new source is shown as one line.</p>
      <p class="small">{feeds}</p></div>{''.join(blocks)}"""
    return _html("What changed", body, "changes", params)


def _feed_link(doc_id: int) -> str:
    return (STATIC.get("site_url", "") + f"doc-{doc_id}.html") if STATIC["on"] else f"/doc/{doc_id}"


def changes_rss(repo) -> str:
    from . import changes as ch
    items = [it for _, g in _weeks(repo) for d, v in g.items() if not STATIC["on"] or d in DOMAINS for it in v]
    items.sort(key=lambda it: it.get("at") or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    home = (STATIC.get("site_url", "") + "changes.html") if STATIC["on"] else "/changes"
    return ch.rss(items, _feed_link, home)


def changes_digest(repo) -> str:
    from . import changes as ch
    weeks = [(st, {d: v for d, v in g.items() if not STATIC["on"] or d in DOMAINS}) for st, g in _weeks(repo, 2)]
    return ch.digest_md(weeks, {**LAW_DOMAIN_LABELS, "tds": "TDS / TCS"}, _feed_link)


def page_gst(repo, params: dict) -> Response:
    data = _gst_data(repo)
    rates, guide, council = data["rates"], data["guide"], data["council"]
    tab = params.get("tab") or "rates"
    # ---- rate finder
    ix = {"entries": [{k: e[k] for k in ("schedule", "sno", "codes", "keys", "description", "cgst", "gst", "source", "history")}
                      for e in rates["entries"]],
          "old": [{k: e[k] for k in ("codes", "keys", "description", "gst")} for e in (rates.get("old") or {}).get("entries", [])],
          "old_src": {k: (rates.get("old") or {}).get(k) for k in ("notification", "document_id", "issued")}}
    blob = json.dumps(ix, ensure_ascii=False, default=str).replace("</", "<\\/")
    amend = "".join(
        f"<li>{'<a href=\"/doc/%d\">%s</a>' % (a['document_id'], _e(a['notification']))}, issued {_e(a['issued'])}"
        f"{', in force ' + _e(a['in_force']) if a.get('in_force') else ''}: "
        + (f"{a['applied']} change(s) applied" if a['applied'] and not a['problems'] else
           '<span class="badge unverified">not applied</span> ' + _e('; '.join(a['problems'])) + '. Open the notification.')
        + "</li>" for a in rates["amendments"])
    p = rates.get("principal") or {}
    rate_card = f"""<div class="card" id="rates"><h2>Rate finder (goods)</h2>
      <p class="small muted">Search by HSN code (any length) or by words of the description. Rates are read from the schedules of
      <a href="/doc/{p.get('document_id', '')}">{_e(p.get('notification', ''))}</a> (in force from {_e(p.get('in_force', ''))}) and the
      Nil-rate list of 10/2025-Central Tax (Rate), with these amendments applied:</p><ul class="small">{amend or '<li>none</li>'}</ul>
      <p class="small muted">The schedule gives the central tax rate; the same rate applies as State/UT tax, and their sum as integrated tax.
      Services (SAC) are not covered yet: their rates are in 11/2017-Central Tax (Rate) as amended. Before relying on a rate, open the
      notification and check the entry, including its conditions.</p>
      <form id="rf" class="filters"><input name="q" placeholder="e.g. 0402, 8703 or paneer" value="{_e(params.get('q', ''))}" autofocus></form>
      <div id="rout"></div><script type="application/json" id="ratedata">{blob}</script></div>"""
    # ---- returns guide
    def fl(fs):
        return "<br>".join(_fact(f) for f in fs)

    def changes(form):
        rows = data["changes"].get(form) or []
        return "<br>".join(f'<a href="/doc/{r["document_id"]}">{_e(r["document_number"] or r["title"])}</a> '
                           f'<span class="muted">{_date(r["publication_date"])}, {_e(TYPE_LABELS.get(r["doc_type"], r["doc_type"]))}</span>'
                           for r in rows) or '<span class="muted">-</span>'

    rets = "".join(f"""<tr><td class="nowrap"><b>{_e(r['form'])}</b><div class="small muted">{_e(r['what'])}</div></td>
        <td class="small">{_fact(r['who'])}</td><td class="small">{_fact(r['frequency'])}</td>
        <td class="small">{fl(r['due'])}</td><td class="small">{fl(r['late_fee'])}</td><td class="small">{changes(r['form'])}</td></tr>"""
                   for r in guide["returns"])
    returns_card = f"""<div class="card" id="returns"><h2>GST returns</h2>
      <p class="small muted">Each fact quotes the words of the CGST Act, CGST Rules or notification that state it; the quote is checked
      against the stored official text whenever this page is built. <span class="badge unverified">unverified</span> = not yet checked
      against an official source. Amounts are under the CGST Act; the State/UT GST Acts have their own. Due dates can be extended by
      notification: see the latest changes column.</p>
      <table><thead><tr><th>Return</th><th>Who files</th><th>Frequency</th><th>Due date</th><th>Late fee</th><th>Latest changes</th></tr></thead>
      <tbody>{rets}</tbody></table></div>"""
    thr = "".join(f"<tr><td><b>{_e(t['topic'])}</b></td><td class='small'>{_fact(t['fact'])}</td></tr>" for t in guide["thresholds"])
    thr_card = f"""<div class="card" id="thresholds"><h2>Thresholds</h2><table><thead><tr><th>Topic</th><th>Limit and source</th></tr></thead>
      <tbody>{thr}</tbody></table></div>"""
    # ---- council
    def rec_rows(m):
        if not m["recommendations"]:
            return ""
        lis = []
        for r in m["recommendations"]:
            if r["links"]:
                ln = "; ".join(f'<a href="/doc/{l["document_id"]}">{_e(l["document_number"])}</a> <span class="muted">({_date(l["publication_date"])})</span>'
                               for l in r["links"])
                st = f'Put into force by {ln} <span class="badge unverified" title="matched on: {_e(", ".join(r["links"][0]["matched"]))}">automatic match, CA to confirm</span>'
            else:
                st = '<span class="badge i-low">Not yet notified</span> <span class="muted small">no notification or circular in the library matches</span>'
            lis.append(f"<li>{_e(r['text'])}<div class='small'>{st}</div></li>")
        return f"<ol class='small'>{''.join(lis)}</ol>"

    def meet(m):
        links = " &middot; ".join(x for x in [
            f'<a href="{_e(m["agenda"])}">Agenda</a>' if m.get("agenda") else "",
            f'<a href="{_e(m["minutes"])}">Minutes</a>' if m.get("minutes") else "",
            *[f'<a href="/doc/{p["document_id"]}">{_e(p["kind"])}</a>' for p in m["press"]]] if x)
        cites = ", ".join(f'<a href="/doc/{c["document_id"]}">{_e(c["document_number"])}</a>' for c in m["cites"])
        src = "" if not m.get("from_press_release") else ' <span class="muted small">(not yet in the Council\'s meetings table; from its press release)</span>'
        return (f"<tr><td class='nowrap'><b>{_e(m['name'])}</b>{src}</td><td class='nowrap'>{_date(m['date'])}</td><td class='small'>{_e(m['venue'])}</td>"
                f"<td class='small'>{links or '-'}{'<div>Cited by: ' + cites + '</div>' if cites else ''}{rec_rows(m)}</td></tr>")

    council_card = f"""<div class="card" id="council"><h2>GST Council meetings</h2>
      <p class="small muted">From <a href="https://gstcouncil.gov.in/en/gst-council-meeting">gstcouncil.gov.in</a>. For meetings since 1 April 2025
      the recommendations are the headlines of the Council's press release; each is linked to the CBIC notification or circular, issued
      after the meeting on the Council's recommendation, whose text contains the recommendation's key words close together. These links
      are automatic and need a CA's check. Agenda and minutes are large PDFs on the Council's site.</p>
      <table><thead><tr><th>Meeting</th><th>Date</th><th>Venue</th><th>Documents and recommendations</th></tr></thead>
      <tbody>{''.join(meet(m) for m in council)}</tbody></table></div>"""
    gstat = repo.query("""SELECT document_id, doc_type, document_number, title, publication_date, doc_category
                          FROM v_current_documents WHERE doc_category LIKE 'GSTAT%%' ORDER BY doc_type DESC, publication_date DESC NULLS LAST""")
    gstat_card = f"""<div class="card" id="gstat"><h2>GSTAT (GST Appellate Tribunal)</h2>
      <p class="small muted">Procedure rules, SOPs and notices published by the Tribunal on <a href="https://gstat.gov.in/">gstat.gov.in</a>.</p>
      <table><tbody>{''.join(f"<tr><td class='nowrap'>{_date(g['publication_date'])}</td><td><a href='/doc/{g['document_id']}'>{_e(g['title'])}</a></td><td class='small'>{_e(g['doc_category'])}</td></tr>" for g in gstat) or '<tr><td class=muted>None yet.</td></tr>'}</tbody></table></div>"""
    toc = ('<div class="card"><h1>GST tools</h1><p><a href="#rates">Rate finder</a> &middot; <a href="#returns">Returns</a> &middot; '
           '<a href="#thresholds">Thresholds</a> &middot; <a href="#council">GST Council</a> &middot; <a href="#gstat">GSTAT</a> &middot; '
           f'<a href="/updates{_q({"domain": "gst", "type": "advisory"})}">GSTN advisories</a></p>'
           '<p class="small muted">State GST notifications are not included: this library covers central GST sources (CBIC, GSTN, GST Council, GSTAT).</p></div>')
    flag = "<script>window.STATIC_SITE=true</script>" if STATIC["on"] else ""
    return _html("GST tools", toc + rate_card + returns_card + thr_card + council_card + gstat_card, "gst", params,
                 extra_script=f"{flag}<script>{RATES_JS}</script>")


# ------------------------------------------------------------------ routing
def handle(path_qs: str, repo, embed: Callable[[str], list[float]]) -> Response:
    """Route one GET request. Pure function of (path, repo), so it is easy to test."""
    parts = urlsplit(path_qs)
    params = {k: v[0] for k, v in parse_qs(parts.query).items()}
    path = parts.path.rstrip("/") or "/"
    _tds_load(repo)
    if not path.startswith("/api/") and not path.endswith(".json"):
        _chg(repo)                                     # superseded / rescinded marks shown on every list (P6)
    if path == "/":
        return page_home(repo, params)
    if path == "/laws":
        return page_laws(repo, params)
    if path == "/guide":
        return page_guide(repo, params)
    if path == "/updates":
        return page_updates(repo, params)
    if m := re.fullmatch(r"/doc/(\d+)", path):
        return page_document(repo, int(m.group(1)), params)
    if m := re.fullmatch(r"/doc/(\d+)/original", path):
        return page_original(repo, int(m.group(1)), params)
    if path == "/search":
        return page_search(repo, embed, params)
    if path == "/review":
        return page_review(repo, params)
    if path == "/health":
        return page_health(repo, params)
    if path == "/forms":
        return page_forms(repo, params)
    if path == "/tds":
        return page_tds(repo, params)
    if path == "/gst":
        return page_gst(repo, params)
    if path == "/company":
        return page_company(repo, params)
    if path == "/changes":
        return page_changes(repo, params)
    if path == "/amendments":
        return page_amendments(repo, params)
    if path == "/changes.xml":
        return 200, "application/rss+xml; charset=utf-8", changes_rss(repo).encode("utf-8"), {}
    if path == "/digest.md":
        return 200, "text/markdown; charset=utf-8", changes_digest(repo).encode("utf-8"), {}
    if path == "/section_map.json":
        from .formsmap import load
        return 200, "application/json", json.dumps(load(repo)["section_map"], ensure_ascii=False, indent=1).encode("utf-8"), {}
    if path == "/records.json":
        from .verify import records
        return 200, "application/json", json.dumps(records(repo), ensure_ascii=False, indent=1).encode("utf-8"), {}
    if path == "/runs":
        return page_runs(repo, params)
    return _html("Not found", '<div class="card"><h1>Page not found</h1><a href="/">Overview</a></div>',
                 params=params, status=404)


def _json(obj: Any, status: int = 200) -> Response:
    return status, "application/json", json.dumps(obj, default=str).encode("utf-8"), {}


def handle_api(method: str, path: str, headers: dict, sync: SyncManager, repo_factory=None,
               body: bytes | None = None) -> Response:
    """The sync API. POSTs must come from this site's own pages (custom header + same-origin check), so
    another website open in the same browser cannot start or stop a run."""
    if method == "POST":
        origin = headers.get("Origin") or headers.get("Referer") or ""
        host = headers.get("Host") or ""
        same_origin = not origin or urlsplit(origin).netloc == host
        if headers.get("X-Requested-With") != "taxagent" or not same_origin:
            return _json({"error": "forbidden"}, 403)
        if path == "/api/sync":
            return _json(sync.start())
        if path == "/api/sync/cancel":
            return _json(sync.cancel())
        if path == "/api/verify" and repo_factory:
            from .verify import mark_verified
            try:
                d = json.loads(body or b"{}")
                with repo_factory() as repo:
                    mark_verified(repo, int(d.get("id")), str(d.get("reviewer") or ""), d.get("status") or "in-force",
                                  d.get("notes") or None, d.get("superseded_by") or None)
                return _json({"ok": True})
            except (ValueError, TypeError) as e:
                return _json({"error": str(e)}, 400)
    elif method == "GET" and path == "/api/sync/status":
        s = sync.status()
        if not s.get("running") and not s.get("summary_html") and repo_factory:
            with repo_factory() as repo:
                s["summary_html"] = _last_run_summary(repo)
        return _json(s)
    return _json({"error": "not found"}, 404)


def serve(settings, host: str = "127.0.0.1", port: int = 8000) -> None:
    from .ai.llm import LLMClient
    from .db import Repository

    with Repository(settings.database_url, settings.embedding_dim) as r:
        r.init_schema()
    llm = LLMClient(settings)
    embed_lock = threading.Lock()
    sync = SyncManager(settings)

    def embed(q: str) -> list[float]:
        with embed_lock:
            return llm.embed([q])[0]

    def repo_factory():
        return Repository(settings.database_url, settings.embedding_dim)

    class Handler(BaseHTTPRequestHandler):
        server_version = "taxagent-web"

        def _send(self, status, ctype, body, headers):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _dispatch(self, method: str):
            path = urlsplit(self.path).path
            try:
                if path.startswith("/api/"):
                    n = int(self.headers.get("Content-Length") or 0)
                    body = self.rfile.read(min(n, 65536)) if n else None
                    res = handle_api(method, path, dict(self.headers), sync, repo_factory, body)
                elif method != "GET":
                    res = _json({"error": "method not allowed"}, 405)
                else:
                    # One short-lived connection per request: always fresh data, survives database restarts.
                    with repo_factory() as repo:
                        res = handle(self.path, repo, embed)
            except Exception as e:  # noqa: BLE001
                log.exception("request failed: %s", self.path)
                res = (500, "text/html; charset=utf-8",
                       _page("Error", f'<div class="card"><h1>Something went wrong</h1><pre>{_e(e)}</pre>'
                                      '<p class="muted">Is the database running? Try <code>docker compose up -d</code>.</p></div>'), {})
            self._send(*res)

        def do_GET(self):  # noqa: N802
            self._dispatch("GET")

        def do_POST(self):  # noqa: N802
            self._dispatch("POST")

        def log_message(self, fmt, *args):
            if "/api/sync/status" not in (args[0] if args else ""):
                log.info("%s %s", self.address_string(), fmt % args)

    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"Tax Law Library running at http://{host}:{port}  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
