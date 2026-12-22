"""What changed (P6): amendment history, superseded / rescinded links, the weekly change list, RSS and a digest.

Amendment history comes from the amending notifications themselves. A notification that amends a law says so in a
fixed form: "In the Central Goods and Services Tax Rules, 2017 (hereinafter referred to as the said rules), in rule 59,
for the words "X", the words "Y" shall be substituted". Each such clause gives the law, the rule or section, and the old
and new words; insertions give only the new words and omissions only say what goes. The clauses are read from the
notification's stored official text, so every row links to the notification it came from.

Superseded and rescinded: a notification that says "hereby rescinds the notification ... No. 20/2018-Central Tax" or
"in supersession of the notification ... No. 01/2017-Central Tax (Rate)" marks that earlier notification. These links
are found automatically and labelled so; a reviewer's status (record_reviews) is shown first when there is one.

A law's own text can change too (a new version on the source): the version history and its line-by-line diff are on
the law's page.
"""
from __future__ import annotations

import difflib
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from xml.sax.saxutils import escape

IST = timezone(timedelta(hours=5, minutes=30))
SERIES = r"(?:Central Tax|Integrated Tax|Union Territory Tax|Compensation Cess|CT|IT|UTT)(?:\s*\(\s*Rate\s*\))?"
NUM = re.compile(r"(?:No\.?|number|Nos\.?)\s*:?\s*(\d{1,4})\s*/\s*(\d{4})\s*[-–—]?\s*(" + SERIES + r")?", re.I)
_SER = {"ct": "Central Tax", "it": "Integrated Tax", "utt": "Union Territory Tax"}


def _series(s: str | None) -> str:
    if not s:
        return ""
    s = " ".join(s.split())
    rate = bool(re.search(r"rate", s, re.I))
    base = re.sub(r"\s*\(\s*rate\s*\)", "", s, flags=re.I).strip()
    base = _SER.get(base.lower(), base.title().replace("Of", "of"))
    return base + (" (Rate)" if rate else "")


def num_key(text: str | None, domain: str, default_series: str = "") -> tuple | None:
    """(domain, number, year, series) of a notification number, e.g. 'Notification No. 06/2026-Central Tax'."""
    if not text:
        return None
    m = NUM.search(text if re.search(r"No\.?|number", text, re.I) else "No. " + text)
    if not m:
        return None
    ser = _series(m[3]) or (default_series if domain == "gst" else "")
    return (domain, int(m[1]), int(m[2]), ser if domain == "gst" else "")


def _flat(t: str) -> str:
    return " ".join((t or "").split())


# ------------------------------------------------------------------ relations: amends / supersedes / rescinds
_REL = [("rescinds", re.compile(r"hereby\s+rescinds?\s+(?:the\s+)?(?:following\s+)?notifications?", re.I)),
        ("supersedes", re.compile(r"in\s+supersession\s+of\s+(?:the\s+)?(?:following\s+)?notifications?", re.I)),
        ("amends", re.compile(r"(?:following\s+)?(?:further\s+)?amendments?\s+(?:further\s+)?(?:in|to)\s+the\s+notifications?",
                              re.I))]
_STOP = re.compile(r"except as respects|namely|the Central Government|the Board|hereby|shall\b|\.\s+\d+\.", re.I)
INVERSE = {"rescinds": "rescinded_by", "supersedes": "superseded_by", "amends": "amended_by"}


def relations(repo) -> dict[int, dict[str, list[dict]]]:
    rows = repo.query("""SELECT c.document_id, c.law_domain, c.document_number, c.publication_date,
                                left(v.clean_text, 6000) AS head
                         FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
                         WHERE c.doc_type = 'notification' AND c.document_number IS NOT NULL""")
    index: dict[tuple, dict] = {}
    for r in rows:
        k = num_key(r["document_number"], r["law_domain"])
        if k:
            index.setdefault(k, r)
    out: dict[int, dict[str, list[dict]]] = {}

    def add(doc_id: int, kind: str, other: dict) -> None:
        lst = out.setdefault(doc_id, {}).setdefault(kind, [])
        item = {"document_id": other["document_id"], "number": other["document_number"],
                "date": other["publication_date"]}
        if item not in lst:
            lst.append(item)

    for r in rows:
        own = num_key(r["document_number"], r["law_domain"])
        head = _flat(r["head"])
        for kind, rx in _REL:
            for m in rx.finditer(head):
                seg = head[m.end(): m.end() + 600]
                stop = _STOP.search(seg, 1)
                seg = seg[: stop.start()] if stop else seg
                for n in NUM.finditer(seg):
                    k = (r["law_domain"], int(n[1]), int(n[2]),
                         (_series(n[3]) or (own[3] if own else "")) if r["law_domain"] == "gst" else "")
                    t = index.get(k)
                    if t and t["document_id"] != r["document_id"]:
                        add(r["document_id"], kind, t)
                        add(t["document_id"], INVERSE[kind], r)
    return out


def status_of(rel: dict[str, list[dict]] | None) -> str | None:
    if not rel:
        return None
    return "rescinded" if rel.get("rescinded_by") else "superseded" if rel.get("superseded_by") else None


# ------------------------------------------------------------------ amendment history
_LAW = re.compile(r"\b[Ii]n\s+the\s+((?:[A-Z][\w\-']*|and|of|on|for|in|the|to|\(|\)|,|\s){1,140}?"
                  r"(?:Act|Rules|Regulations)),?\s*(\d{4})\s*(?:\([^)]{0,60}\))?\s*(?=[,(]|\s+in\s|\s+for\s|\s+after\s)")
_UNIT = re.compile(r"\b(?:in|for|after|before)\s+(rule|section|Form(?:\s+No\.)?|FORM|Schedule|Annexure|Appendix)\s+"
                   r"((?:GST\s+)?[A-Z]{0,5}[-\s]?[0-9]+[A-Z]{0,3}(?:-[0-9A-Z]+)?|[IVX]+\b)?", re.I)
_Q = "\"“”‟″"
_SUB = re.compile(r"for\s+the\s+(?:words?|figures?|letters?|brackets?|signs?|expression|entry|entries|portion)[^" + _Q +
                  r"]{0,80}?[" + _Q + r"]([^" + _Q + r"]{1,600})[" + _Q + r"][^" + _Q + r"]{0,160}?[" + _Q +
                  r"]([^" + _Q + r"]{1,2000})[" + _Q + r"]\s*,?\s*(?:shall\s+be\s+substituted|be\s+substituted)", re.I)
_SUBWHOLE = re.compile(r"for\s+(rule|section|sub-rule|sub-section|clause|Form|FORM)\s+([\w().-]{1,20}),?\s+the\s+following\s+"
                       r"[\w-]+(?:\s+and\s+[\w-]+)?\s+shall\s+be\s+substituted", re.I)
_INS = re.compile(r"the\s+following\s+([\w-]+(?:\s+[\w-]+){0,3}?)\s+shall\s+be\s+inserted", re.I)
_OMIT = re.compile(r"([^;:.]{0,140}?)\s+shall\s+be\s+omitted", re.I)
_END = re.compile(r"\[\s*F\.\s*No\.|\[\s*e-?F\.\s*No\.|Note\s*:?\s*The principal (?:rules|notification)", re.I)


def _norm_law(name: str) -> str:
    s = re.sub(r"\(\s*hereinafter.*", "", name, flags=re.I)
    s = re.sub(r"\bService Tax\b", "Services Tax", s)              # a common typing slip in notifications
    s = re.sub(r"^(?:the\s+)?(?:Annexure|Schedule|Appendix)\s+(?:[IVX\d]+\s+)?to\s+the\s+", "", " ".join(s.split()), flags=re.I)
    s = re.sub(r"^(the\s+)", "", s, flags=re.I)
    return s.strip(" ,")


def _outside_quotes(text: str) -> list[bool]:
    """For each character: is it outside quoted text? (Inserted or substituted text is quoted.)"""
    flags, depth = [], 0
    for ch in text:
        if ch == "“":
            depth += 1
        elif ch == "”":
            depth = max(depth - 1, 0)
        elif ch == '"':
            depth = 0 if depth else 1
        flags.append(depth == 0)
    return flags


def _units(body: str) -> list[tuple[str, str]]:
    """Split the amending text of one law into (unit, text) pieces, e.g. ('Rule 59', '...')."""
    out_q = _outside_quotes(body)
    marks = [m for m in _UNIT.finditer(body) if out_q[m.start()] and m.group(2)]
    if not marks:
        return [("Other provisions", body)]
    pieces = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
        kind = m[1].lower()
        kind = "Form" if kind.startswith("form") else kind.capitalize()
        num = " ".join(m[2].split()).rstrip(".,")
        pieces.append((f"{kind} {num}", body[m.start(): end]))
    merged: list[tuple[str, str]] = []
    for u, t in pieces:                                    # "in rule 59, in sub-rule (6)" stays with rule 59
        if merged and merged[-1][0] == u:
            merged[-1] = (u, merged[-1][1] + " " + t)
        else:
            merged.append((u, t))
    return merged


def _clean(s: str) -> str:
    return s.strip(" ;,.-–—:")


def parse_changes(text: str) -> list[dict]:
    """The changes one amending clause makes: substitutions (old -> new), insertions (new) and omissions."""
    ch = []
    for m in _SUB.finditer(text):
        ch.append({"kind": "substituted", "old": _clean(m[1]), "new": _clean(m[2])})
    for m in _SUBWHOLE.finditer(text):
        after = text[m.end(): m.end() + 1500]
        q = re.search(r"[" + _Q + r"](.{5,1400}?)[" + _Q + r"]\s*[;.]", after)
        ch.append({"kind": "replaced", "old": None, "new": _clean(q[1]) if q else None,
                   "what": f"{m[1]} {m[2]}"})
    for m in _INS.finditer(text):
        after = text[m.end(): m.end() + 1500]
        q = re.search(r"[" + _Q + r"](.{2,1400}?)[" + _Q + r"]\s*[;.]?", after)
        ch.append({"kind": "inserted", "new": _clean(q[1]) if q else None, "what": m[1]})
    for m in _OMIT.finditer(text):
        ch.append({"kind": "omitted", "what": _clean(m[1])[-120:]})
    return ch


def amendments_in(text: str) -> list[dict]:
    """Every (law, unit, changes) an amending notification makes, from its text."""
    t = _flat(text)
    end = _END.search(t)
    t = t[: end.start()] if end else t
    q = _outside_quotes(t)
    laws = [m for m in _LAW.finditer(t) if q[m.start()]]
    # keep only real amending clauses: the law is followed by what it changes
    laws = [m for m in laws if re.match(r"\s*,?\s*(?:\(\s*hereinafter[^)]*\)\s*)?[,\s:\-–—]*(?:\([a-z0-9]{1,4}\)\s*)?"
                                          r"(?:in|for|after|before)\s+"
                                          r"(?:the\s+)?(?:rule|section|sub-|Form|FORM|Schedule|Annexure|Appendix|clause|"
                                          r"chapter|said)", t[m.end(): m.end() + 140], re.I)]
    out = []
    for i, m in enumerate(laws):
        body = t[m.end(): laws[i + 1].start() if i + 1 < len(laws) else len(t)]
        law = _norm_law(f"{m[1]}, {m[2]}")
        for unit, piece in _units(body):
            ch = parse_changes(piece)
            if ch:
                out.append({"law": law, "unit": unit, "changes": ch, "excerpt": piece[:700]})
    return out


def history(repo) -> dict[str, dict[str, list[dict]]]:
    """{law: {unit: [amendment, ...]}} from every stored notification that amends a law, newest first."""
    rows = repo.query("""SELECT c.document_id, c.law_domain, c.document_number, c.title, c.publication_date,
                                c.effective_date, v.clean_text
                         FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
                         WHERE c.doc_type = 'notification'
                           AND v.clean_text ~* '(shall be substituted|shall be inserted|shall be omitted)'
                         ORDER BY c.publication_date DESC NULLS LAST, c.document_id DESC""")
    out: dict[str, dict[str, list[dict]]] = {}
    for r in rows:
        for a in amendments_in(r["clean_text"]):
            out.setdefault(a["law"], {}).setdefault(a["unit"], []).append(
                {"document_id": r["document_id"], "number": r["document_number"], "title": r["title"],
                 "date": r["publication_date"], "effective": r["effective_date"], "domain": r["law_domain"],
                 "changes": a["changes"], "excerpt": a["excerpt"]})
    return out


def _unit_order(u: str) -> tuple:
    kind, _, num = u.partition(" ")
    m = re.match(r"(\d+)(.*)", num)
    return ({"Section": 0, "Rule": 1, "Form": 2, "Schedule": 3}.get(kind, 4), int(m[1]) if m else 10 ** 6,
            m[2] if m else num)


def law_slug(law: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", law.lower()).strip("-")


def unit_slug(law: str, unit: str) -> str:
    return law_slug(law) + "--" + re.sub(r"[^a-z0-9]+", "-", unit.lower()).strip("-")


def match_law(repo, law: str) -> dict | None:
    """The stored Act / Rules a history heading refers to (by title, ignoring case and 'The')."""
    want = re.sub(r"[^a-z0-9]", "", law.lower())
    for r in repo.query("SELECT document_id, title FROM v_current_documents WHERE doc_type IN ('act','rule')"):
        have = re.sub(r"[^a-z0-9]", "", re.sub(r"^the\s+", "", (r["title"] or ""), flags=re.I).lower())
        if have == want:
            return r
    return None


def side_by_side(old: str | None, new: str | None) -> list[tuple[str, str, str]]:
    """Word diff of the old and new words: [(op, old_part, new_part)] with op in equal / replace / delete / insert."""
    a, b = (old or "").split(), (new or "").split()
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        out.append((op, " ".join(a[i1:i2]), " ".join(b[j1:j2])))
    return out


# ------------------------------------------------------------------ what changed, by week
def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def week_items(repo, start: date) -> list[dict]:
    """Records added or changed in the week starting `start` (Monday, IST). The first import of a source's back
    catalogue is reported as one line per source, not record by record."""
    a = datetime.combine(start, datetime.min.time(), IST)
    b = a + timedelta(days=7)
    new = repo.query("""SELECT c.document_id, c.law_domain, c.doc_type, c.document_number, c.title, c.publication_date,
                               c.plain_summary, c.source, d.first_seen_at AS at,
                               d.first_seen_at <= COALESCE((SELECT min(r.finished_at) FROM processing_runs r
                                    WHERE r.status LIKE 'completed%%' AND c.source = ANY(r.sources)), 'infinity') AS initial
                        FROM v_current_documents c JOIN documents d ON d.id = c.document_id
                        WHERE d.first_seen_at >= %s AND d.first_seen_at < %s
                        ORDER BY c.publication_date DESC NULLS LAST, c.document_id DESC""", (a, b))
    changed = repo.query("""SELECT c.document_id, c.law_domain, c.doc_type, c.document_number, c.title, c.publication_date,
                                   v.change_summary, v.version_no, v.created_at AS at, c.source
                            FROM document_versions v JOIN v_current_documents c ON c.document_id = v.document_id
                            WHERE v.version_no > 1 AND v.created_at >= %s AND v.created_at < %s
                            ORDER BY v.created_at DESC""", (a, b))
    items = [dict(r, kind="new") for r in new if not r["initial"]]
    initial: dict[tuple, int] = {}
    for r in new:
        if r["initial"]:
            initial[(r["law_domain"], r["source"])] = initial.get((r["law_domain"], r["source"]), 0) + 1
    items += [dict(r, kind="changed") for r in changed]
    items += [{"kind": "import", "law_domain": d, "source": s, "count": n} for (d, s), n in initial.items()]
    return items


def one_line(item: dict, hist_by_doc: dict[int, list[str]], rel: dict) -> str:
    if item["kind"] == "import":
        return f"First import of the source {item['source']}: {item['count']} records."
    if item["kind"] == "changed":
        return f"The source published a new version (v{item['version_no']}): {item.get('change_summary') or 'text changed'}."
    parts = []
    if hist_by_doc.get(item["document_id"]):
        parts.append("Amends " + "; ".join(hist_by_doc[item["document_id"]][:3]))
    r = rel.get(item["document_id"]) or {}
    for kind, word in (("rescinds", "Rescinds"), ("supersedes", "Supersedes"), ("amends", "Amends notification")):
        if r.get(kind):
            parts.append(word + " " + ", ".join(x["number"] for x in r[kind][:3]))
    if not parts:
        parts.append(first_sentence(item.get("plain_summary") or "") or "New record.")
    return "New. " + ". ".join(parts) + ("" if parts[-1].endswith(".") else ".")


def hist_by_doc(hist: dict) -> dict[int, list[str]]:
    """For each amending notification: 'Law: rule 14A, rule 19' per law it amends."""
    per: dict[int, dict[str, list[str]]] = {}
    for law, units in hist.items():
        short = re.sub(r",? \d{4}$", "", law)
        for unit in sorted(units, key=_unit_order):
            for r in units[unit]:
                lst = per.setdefault(r["document_id"], {}).setdefault(short, [])
                if unit not in lst:
                    lst.append(unit)
    out = {}
    for doc, laws in per.items():
        out[doc] = [f"{law}: " + ", ".join(u[0].lower() + u[1:] for u in us[:8]) + (f" and {len(us) - 8} more" if len(us) > 8 else "")
                    for law, us in laws.items()]
    return out


def first_sentence(s: str, limit: int = 220) -> str:
    s = " ".join((s or "").split())
    for m in re.finditer(r"[.!?](?=\s+[A-Z(]|$)", s):
        if not re.search(r"\b(?:No|Nos|Rs|Sl|S|viz|i\.e|e\.g|etc)$", s[: m.start()]):
            return s[: m.end()][:limit]
    return s[:limit]


def rss(items: list[dict], link, home: str, title: str = "Tax Law Library: what changed") -> str:
    """RSS 2.0 of records added or changed (newest first). `link(document_id)` gives each record's address."""
    entries = []
    for it in items:
        if it["kind"] == "import":
            continue
        link_ = link(it["document_id"])
        at = it["at"].astimezone(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")
        name = it.get("document_number") or it.get("title") or f"Record {it['document_id']}"
        entries.append(f"""<item><title>{escape(name)}</title><link>{escape(link_)}</link>
<guid isPermaLink="false">doc-{it['document_id']}-{it['kind']}-{at}</guid><pubDate>{at}</pubDate>
<category>{escape(it.get('law_domain') or '')}</category><description>{escape(it.get('line', ''))}</description></item>""")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>{escape(title)}</title><link>{escape(home)}</link>
<description>Notifications, circulars, laws and advisories added or changed in the library.</description>
{''.join(entries)}
</channel></rss>
"""


def digest_md(weeks: list[tuple[date, dict[str, list[dict]]]], labels: dict[str, str], link) -> str:
    """Weekly digest in Markdown, ready to paste into an email."""
    out = ["# Tax Law Library: what changed", ""]
    for start, groups in weeks:
        out.append(f"## Week of {start:%d %b %Y} to {start + timedelta(days=6):%d %b %Y}")
        if not groups:
            out += ["", "Nothing added or changed.", ""]
            continue
        for dom, items in groups.items():
            out += ["", f"### {labels.get(dom, dom)}", ""]
            for it in items:
                if it["kind"] == "import":
                    out.append(f"- {it['line']}")
                    continue
                name = it.get("document_number") or it.get("title") or f"Record {it['document_id']}"
                d = f" ({it['publication_date']:%d %b %Y})" if it.get("publication_date") else ""
                out.append(f"- [{name}]({link(it['document_id'])}){d}: {it['line']}")
        out.append("")
    out.append("Reference only: check the official source before relying on any item.")
    return "\n".join(out) + "\n"
