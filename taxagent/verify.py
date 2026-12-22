"""Verification and trust: one record per document, link and hash checks, and the CA's sign-off.

    python -m taxagent check-links [--hash] [--limit N]    check that every official source still opens
    python -m taxagent verify ID --reviewer NAME [--status in-force] [--notes ...]   sign off one record

A record's ``status`` is ``unverified`` until a reviewer signs it off; the sign-off stores the hash of the
version that was checked, so when the source changes later (a new version from a sync, or a different file
found by ``check-links --hash``) the record goes back to the review queue as "source changed".
``last_checked`` is the latest date the official source was confirmed: by the sync seeing the item on the
official listing, or by a successful link check.
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
from collections import defaultdict
from datetime import date, datetime
from typing import Any
from urllib.parse import urlparse

import requests

from .fetch import BlockedError, Fetcher

log = logging.getLogger(__name__)

STATUSES = ("in-force", "announced", "superseded", "rescinded")
DISCLAIMER = ("Reference only. Summaries and extracted fields are produced automatically; check the official "
              "source linked on every record before you rely on it for filing or advice.")

ISSUER = {"cbic_gst_notifications": "CBIC", "cbic_gst_circulars": "CBIC", "cbic_gst_laws": "CBIC",
          "incometax_portal_updates": "CBDT", "incometax_portal_guides": "Income Tax Department",
          "incometax_portal_itr": "Income Tax Department", "incometaxindia_forms": "CBDT", "incometaxindia_faqs": "CBDT", "incometaxindia_pages": "CBDT", "indiacode_income_tax_acts": "Legislative Department"}
LAW = {"gst": "gst", "income_tax": "income-tax"}
TYPE = {"return_form": "form"}
APPLIES = {"individual_huf": ["individual", "huf"], "company": ["company"],
           "non_company": ["firm-llp", "aop-boi", "trust", "local-authority"], "professional": ["professional"]}
GST_ACTS = {"cgst": "CGST Act 2017", "igst": "IGST Act 2017", "utgst": "UTGST Act 2017",
            "compensation_cess": "GST (Compensation to States) Act 2017"}
_FORM = re.compile(r"\bForm(?:\s+No\.?)?\s+((?:GST\s+)?[A-Z0-9][A-Z0-9-]*(?:\s?\([A-Z0-9]+\))?)")
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_LATIN = re.compile(r"[A-Za-z]")


# ------------------------------------------------------------------ records
def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _act_version(x: dict) -> str | None:
    if x["law_domain"] == "gst":
        acts = [GST_ACTS[k.split("_rate")[0]] for k in x.get("related_laws") or [] if k.split("_rate")[0] in GST_ACTS]
        return " | ".join(dict.fromkeys(acts)) or "CGST Act 2017"
    t = (x.get("head") or "")
    has25, has61 = "Income-tax Act, 2025" in t or "Income Tax Act, 2025" in t, "1961" in t
    return "IT Act 2025" if has25 and not has61 else "IT Act 1961" if has61 and not has25 else (
        "IT Act 1961 | IT Act 2025" if has25 else None)


def _language(text: str) -> str:
    dev, lat = len(_DEVANAGARI.findall(text)), len(_LATIN.findall(text))
    return "hi" if dev > lat else "en"


def records(repo, domains: tuple[str, ...] = ("gst", "income_tax", "company_law"), document_id: int | None = None) -> list[dict[str, Any]]:
    """Every current document (or one) as a record in the library's common schema, newest first."""
    rows = repo.query("""
        SELECT c.*, c.url AS doc_url, d.detail_page_url, d.last_seen_at, v.content_hash, m.rule_references, m.issuing_authority,
               m.amends_or_supersedes, sm.action_required, sm.review_status AS summary_review,
               left(v.clean_text, 6000) AS head,
               rr.status AS r_status, rr.superseded_by AS r_superseded_by, rr.reviewer, rr.notes AS review_notes,
               rr.verified_hash, rr.verified_at,
               lc.checked_at AS link_checked_at, lc.result AS link_result, lc.http_status, lc.hash_changed
        FROM v_current_documents c
        JOIN documents d ON d.id = c.document_id
        JOIN document_versions v ON v.id = c.version_id
        LEFT JOIN document_metadata m ON m.version_id = c.version_id
        LEFT JOIN summaries sm ON sm.version_id = c.version_id
        LEFT JOIN record_reviews rr ON rr.document_id = c.document_id
        LEFT JOIN LATERAL (SELECT * FROM source_checks s WHERE s.document_id = c.document_id
                           ORDER BY s.checked_at DESC LIMIT 1) lc ON true
        WHERE c.law_domain = ANY(%s) AND (%s::bigint IS NULL OR c.document_id = %s)
        ORDER BY c.publication_date DESC NULLS LAST, c.document_id DESC""", (list(domains), document_id, document_id))
    from .tds import LAW_KEY, tds_ids
    tds = set(tds_ids(repo))
    out, ids = [], set()
    for x in rows:
        num = re.sub(r"^(notification|circular|instruction|order|corrigendum)\s*(no\.?)?\s*", "",
                     (x["document_number"] or x["title"] or "").strip(), flags=re.I)
        rid = _slug(f"{ISSUER.get(x['source'], x['source'])}-{TYPE.get(x['doc_type'], x['doc_type'])}-{num}")
        if not rid or rid in ids or len(rid) > 90:
            rid = f"{_slug(ISSUER.get(x['source'], x['source']))}-{x['doc_type']}-{x['document_id']}"
        ids.add(rid)
        rec = _record(x, rid)
        _apply_note(rec, x)
        if x["document_id"] in tds or x["source"] == "incometaxindia_pages":
            rec["law"] = LAW_KEY                      # CBDT records on TDS / TCS
        out.append(rec)
    _apply_relations(repo, out, {x["document_id"]: x for x in rows})
    return out


def _apply_relations(repo, recs: list[dict], rows: dict[int, dict]) -> None:
    """Superseded / rescinded found in the later notification's own words (P6), unless a reviewer set the status."""
    from .changes import relations
    rel = relations(repo)
    for rec in recs:
        r = rel.get(rec["document_id"]) or {}
        rec["amended_by"] = [x["number"] for x in r.get("amended_by", [])]
        if rows[rec["document_id"]].get("r_status"):
            continue
        by = r.get("rescinded_by") or r.get("superseded_by")
        if by:
            rec["status"] = "rescinded" if r.get("rescinded_by") else "superseded"
            rec["superseded_by"] = by[0]["number"]
            rec["status_basis"] = "automatic: found in the wording of " + by[0]["number"]


def _record(x: dict, rid: str) -> dict[str, Any]:
    v = verification(x)
    checked = [d for d in (x.get("last_seen_at"), x.get("link_checked_at") if x.get("link_result") == "ok" else None) if d]
    text = f"{x.get('title') or ''}\n{x.get('head') or ''}"
    return {
        "id": rid,
        "document_id": x["document_id"],
        "law": LAW.get(x["law_domain"], x["law_domain"]),
        "type": TYPE.get(x["doc_type"], x["doc_type"]),
        "number": x.get("document_number"),
        "title": x.get("title"),
        "issued_by": x.get("issuing_authority") or ISSUER.get(x["source"]),
        "issue_date": _iso(x.get("publication_date")),
        "effective_date": _iso(x.get("effective_date")),
        "act_version": _act_version(x),
        "sections": list(x.get("section_references") or []),
        "rules": list(x.get("rule_references") or []),
        "forms": sorted(dict.fromkeys(f"Form {m.strip()}" for m in _FORM.findall(text)))[:20],
        "applies_to": sorted({a for t in x.get("taxpayer_types") or [] for a in APPLIES.get(t, [t])}),
        "summary_plain": x.get("plain_summary"),
        "summary_checked": "checked by reviewer" if x.get("summary_review") == "approved" else
                           "automatic summary, passed the checks" if x.get("validation_status") == "passed" else
                           "automatic summary, not yet checked",
        "ca_action": x.get("action_required"),
        "amends": list(x.get("amends_or_supersedes") or []),
        "superseded_by": x.get("r_superseded_by"),
        "status": v["status"],
        "verification": v["label"],
        "source_status": {"in_force": "in-force", "repealed": "rescinded"}.get(x.get("law_status") or "", None),
        "source_url": x["detail_page_url"] if "#" in x["url"] and x.get("detail_page_url") else x["url"],
        "source_page": x["url"].split("#")[0] if "#" in x["url"] else x.get("detail_page_url"),
        "source_pdf_hash": x.get("content_hash"),
        "language": _language(x.get("head") or ""),
        "last_checked": _iso(max(checked)) if checked else None,
        "link_check": x.get("link_result"),
        "verified_by": x.get("reviewer"),
        "verified_on": _iso(x.get("verified_at")),
    }


def _apply_note(rec: dict, x: dict) -> None:
    """Fill summary_plain, ca_action, applies_to, impact from the plain-English note (P7) when it was written from
    this version of the source; otherwise keep the automatic fields and give an estimated impact."""
    from . import notes
    info = notes.for_row({"url": x["doc_url"], "content_hash": x.get("content_hash"), "document_number": x.get("document_number"),
                          "title": x.get("title"), "reviewer": x.get("reviewer"), "verified_hash": x.get("verified_hash"),
                          "verified_at": x.get("verified_at")})
    rec["impact"], rec["impact_basis"] = info["impact"], info["impact_basis"]
    if info.get("state") == "current":
        n = info["note"]
        rec.update(summary_plain=n["summary_plain"], ca_action=n["ca_action"], applies_to=list(n["applies_to"]),
                   summary_checked=info["label"])
        if "effective_date" in n:                    # as stated in the source (null = not stated)
            rec["effective_date"] = n["effective_date"]
    elif info.get("state") == "changed":
        rec["summary_checked"] = info["label"]


def verification(x: dict) -> dict[str, str]:
    """status for the record schema, and a short label for people."""
    if x.get("reviewer"):
        if x.get("verified_hash") != x.get("content_hash") or x.get("hash_changed"):
            return {"status": "unverified", "label": "source changed since verification", "key": "changed"}
        return {"status": x.get("r_status") or "in-force", "label": f"verified by {x['reviewer']}", "key": "verified"}
    return {"status": "unverified", "label": "not yet verified by a CA", "key": "unverified"}


def _iso(d) -> str | None:
    if isinstance(d, datetime):
        return d.date().isoformat()
    return d.isoformat() if isinstance(d, date) else None


# ------------------------------------------------------------------ sign-off
def mark_verified(repo, document_id: int, reviewer: str, status: str = "in-force",
                  notes: str | None = None, superseded_by: str | None = None) -> None:
    if status not in STATUSES:
        raise ValueError(f"status must be one of {', '.join(STATUSES)}")
    if not reviewer.strip():
        raise ValueError("reviewer is required")
    h = repo.query("SELECT v.content_hash FROM documents d JOIN document_versions v ON v.id=d.current_version_id "
                   "WHERE d.id=%s", (document_id,))
    if not h:
        raise ValueError(f"no document {document_id}")
    live = repo.query("SELECT live_hash FROM source_checks WHERE document_id=%s AND live_hash IS NOT NULL "
                      "ORDER BY checked_at DESC LIMIT 1", (document_id,))
    if live and live[0]["live_hash"] != h[0]["content_hash"]:
        raise ValueError("the official file has changed since it was collected: sync it first, then verify")
    with repo.conn.cursor() as cur:
        cur.execute("""INSERT INTO record_reviews (document_id, status, superseded_by, reviewer, notes, verified_hash)
                       VALUES (%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (document_id) DO UPDATE SET status=EXCLUDED.status,
                         superseded_by=EXCLUDED.superseded_by, reviewer=EXCLUDED.reviewer, notes=EXCLUDED.notes,
                         verified_hash=EXCLUDED.verified_hash, verified_at=now()""",
                    (document_id, status, superseded_by, reviewer.strip(), notes, h[0]["content_hash"]))
    repo.conn.commit()


# ------------------------------------------------------------------ link checks
def check_links(repo, fetcher: Fetcher, *, with_hash: bool = False, limit: int | None = None,
                domains: tuple[str, ...] = ("gst", "income_tax", "company_law")) -> dict[str, int]:
    """Open the official source of every record (one thread per host, the fetcher's polite delay between
    requests to the same host). With ``with_hash`` each PDF is downloaded and its sha256 compared with the
    stored version (web pages carry changing markup, so only PDFs are compared). A refusal (401/403/robots.txt) is recorded as 'blocked' and is not worked around."""
    # The official file: CBIC records are keyed by a listing anchor (url#id) and keep the PDF link apart
    src = "CASE WHEN c.url LIKE '%%#%%' AND d.detail_page_url IS NOT NULL THEN d.detail_page_url ELSE c.url END"
    rows = repo.query(f"""SELECT c.document_id, {src} AS url,
                                CASE WHEN v.mime_type LIKE '%%pdf%%' THEN v.content_hash END AS content_hash
                         FROM v_current_documents c JOIN documents d ON d.id = c.document_id
                         JOIN document_versions v ON v.id = c.version_id
                         WHERE c.law_domain = ANY(%s) AND {src} NOT LIKE '%%#%%'
                         ORDER BY c.document_id""", (list(domains),))
    # ITR overviews share one downloads page (url#fragment): check the page itself once
    rows += repo.query(f"""SELECT min(c.document_id) AS document_id, split_part({src}, '#', 1) AS url,
                                 NULL AS content_hash
                          FROM v_current_documents c JOIN documents d ON d.id = c.document_id
                          WHERE c.law_domain = ANY(%s) AND {src} LIKE '%%#%%' GROUP BY 2""", (list(domains),))
    seen: set[str] = set()
    rows = [r for r in rows if not (r["url"] in seen or seen.add(r["url"]))]     # each link once
    if limit:
        rows = rows[:limit]
    by_host: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_host[urlparse(r["url"]).netloc].append(r)
    results: list[tuple] = []
    lock = threading.Lock()

    def work(items: list[dict]) -> None:
        for r in items:
            res = _check_one(fetcher, r, with_hash)
            if res[2] == "error":                    # dropped connection / timeout: ask once more, later
                import time
                time.sleep(5)
                res = _check_one(fetcher, r, with_hash)
            with lock:
                results.append(res)

    threads = [threading.Thread(target=work, args=(items,), daemon=True) for items in by_host.values()]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with repo.conn.cursor() as cur:
        cur.executemany("""INSERT INTO source_checks (document_id, url, result, http_status, final_url, live_hash,
                           hash_changed, message) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", results)
    repo.conn.commit()
    counts: dict[str, int] = defaultdict(int)
    for r in results:
        counts[r[2]] += 1
        counts["hash_changed"] += bool(r[6])
    return dict(counts)


def _check_one(fetcher: Fetcher, r: dict, with_hash: bool) -> tuple:
    url = r["url"]
    try:
        if not fetcher.allowed_by_robots(url):
            return (r["document_id"], url, "blocked", None, None, None, None, "disallowed by robots.txt")
        fetcher._throttle(url)
        if with_hash:
            resp = fetcher.session.get(url, timeout=fetcher.s.http_timeout, allow_redirects=True)
        else:
            try:
                resp = fetcher.session.head(url, timeout=fetcher.s.http_timeout, allow_redirects=True)
            except requests.ConnectionError:            # some servers drop HEAD requests: fall back to GET
                resp = None
            if resp is None or resp.status_code in (405, 501) or resp.status_code >= 500:
                fetcher._throttle(url)
                resp = fetcher.session.get(url, timeout=fetcher.s.http_timeout, allow_redirects=True, stream=True)
                resp.close()
        code = resp.status_code
        result = "ok" if code < 400 else "blocked" if code in (401, 403, 429) else "broken"
        live = changed = None
        if with_hash and result == "ok" and r.get("content_hash"):
            live = hashlib.sha256(resp.content).hexdigest()
            changed = live != r["content_hash"]
        return (r["document_id"], url, result, code, resp.url if resp.url != url else None, live, changed,
                None if result == "ok" else f"HTTP {code}")
    except BlockedError as e:
        return (r["document_id"], url, "blocked", None, None, None, None, str(e)[:300])
    except requests.RequestException as e:
        return (r["document_id"], url, "error", None, None, None, None, f"{type(e).__name__}: {str(e)[:250]}")


def health(repo, domains: tuple[str, ...] = ("gst", "income_tax", "company_law")) -> dict[str, Any]:
    """Latest check per record, for the Source health page."""
    latest = repo.query("""SELECT DISTINCT ON (s.document_id) s.*, c.document_number, c.title, c.law_domain, c.source
                           FROM source_checks s JOIN v_current_documents c ON c.document_id = s.document_id
                           WHERE c.law_domain = ANY(%s)
                           ORDER BY s.document_id, s.checked_at DESC""", (list(domains),))
    total = repo.query("SELECT count(*) n FROM v_current_documents WHERE law_domain = ANY(%s)", (list(domains),))[0]["n"]
    counts: dict[str, int] = defaultdict(int)
    for r in latest:
        counts[r["result"]] += 1
    return {"total": total, "checked": len(latest), "counts": dict(counts),
            "last_run": max((r["checked_at"] for r in latest), default=None),
            "problems": [r for r in latest if r["result"] != "ok" or r.get("hash_changed")]}
