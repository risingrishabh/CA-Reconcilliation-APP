"""GST rate finder for goods (P3): search by HSN or description.

Built from the official notifications in the library, not from memory:
* the rate schedules of notification 9/2025-Central Tax (Rate) (in force from 22 September 2025), with every later
  notification that amends it applied in date order (substitution of an entry, insertion after a serial number,
  omission of a schedule or serial number);
* the exemption list of notification 10/2025-Central Tax (Rate) (Nil rate), with its amendments;
* the earlier rate: the schedules of notification 1/2017-Central Tax (Rate) as first issued on 28 June 2017
  (later amendments to it are not applied, and the page says so).

The central tax rate in a schedule is doubled for the total GST / IGST (central tax + State or UT tax). An amending
notification whose wording the parser does not recognise is listed as "not applied" next to the result, so a
reader always knows to open it. Services (SAC) are not covered: their rates sit in 11/2017-CT(R) as amended.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8}
_SCHED = re.compile(r"Schedule\s+([IVX]+)\s*[–-]\s*([\d.]+)\s*%", re.I)
_ENTRY = re.compile(r"(?:(?<=\s)|(?<=;)|^)(\d{1,4}[A-Z]?)\.\s+(?=(?:\d{2,4}(?:\s?\d{2}){0,3}\b|Chapter|(?i:any\s+chapter)|Heading)\b)")
_CODE = re.compile(r"^\s*((?:(?:Chapter\s+\d{1,2}|Any\s+(?:other\s+)?Chapter|\d{4}(?:\s?\d{2}){0,2}|\d{2})(?:\s*\([^)]*\))?"
                   r"\s*(?:,|or|and|to)?\s*)+)", re.I)
PRINCIPAL = "9/2025"
EXEMPT = "10/2025"
OLD = "1/2017"


def _num(s: str) -> tuple[int, str]:
    m = re.match(r"(\d+)([A-Z]?)", s)
    return (int(m.group(1)), m.group(2)) if m else (0, "")


def parse_entries(text: str) -> list[dict]:
    """Serial-numbered entries of a schedule: [{sno, codes, description}] in order. A split is accepted only where
    the serial numbers run on (n, n+1 or nA), so numbers inside descriptions do not break entries."""
    text = " ".join(text.split())
    marks = [m for m in _ENTRY.finditer(text)]
    keep, last = [], None
    for m in marks:
        n, suf = _num(m.group(1))
        if last is None or 0 < n - last <= 3 or (suf and n == last) or (not keep and n <= 3):
            keep.append(m)
            last = n
    out = []
    for i, m in enumerate(keep):
        chunk = text[m.end(): keep[i + 1].start() if i + 1 < len(keep) else len(text)].strip(" ;")
        cm = _CODE.match(chunk)
        codes = cm.group(1).strip(" ,") if cm else ""
        out.append({"sno": m.group(1), "codes": codes, "description": chunk[len(cm.group(0)):].strip(" ;") if cm else chunk})
    return out


def code_keys(codes: str) -> list[str]:
    """'0101 21 00, 0101 29' -> ['01012100', '010129']; 'Chapter 72' -> ['72']; 'Any Chapter' -> ['']."""
    keys = []
    for part in re.split(r",|\bor\b|\band\b", re.sub(r"\([^)]*\)", "", codes)):
        p = part.strip()
        if re.match(r"any\s+chapter", p, re.I):
            keys.append("")
        elif m := re.match(r"chapter\s+(\d{1,2})", p, re.I):
            keys.append(m.group(1).zfill(2))
        elif d := re.sub(r"\D", "", p):
            keys.append(d)
    return keys


def parse_schedules(text: str) -> dict[str, dict]:
    """Schedules of a rate notification: {roman: {rate (central tax %), entries}}. Text before the first schedule
    heading (the operative paragraph) and after the Explanation is ignored."""
    # the closing Explanation (definitions) follows the last schedule; explanations inside a schedule are kept
    body = text[: text.rfind("Explanation.")] if "Explanation." in text else text
    heads = [m for m in _SCHED.finditer(body)]
    # the operative paragraph names the rates too ("... in respect of goods specified in Schedule I"): take the
    # headings that start a table, i.e. the last occurrence of each schedule heading
    last = {}
    for m in heads:
        last[m.group(1).upper()] = m
    order = sorted(last.values(), key=lambda m: m.start())
    out = {}
    for i, m in enumerate(order):
        seg = body[m.end(): order[i + 1].start() if i + 1 < len(order) else len(body)]
        out[m.group(1).upper()] = {"rate": float(m.group(2)), "entries": parse_entries(seg)}
    return out


# ---------------------------------------------------------------- amendments
_CLAUSE = re.compile(r"in (?:the )?Schedule\s+([IVX]+)\s*[–-]\s*[\d.]+\s*%", re.I)
_SUBST = re.compile(r"against S\.?\s*No\.?\s*(\d+[A-Z]?),\s*for the entry in column \((\d)\),\s*the (?:following )?entry\s*"
                    r"(?:[\"“]([^\"”]+)[\"”]\s*)?shall be substituted(?:,?\s*namely\s*:?\s*[-–]?\s*[\"“]([^\"”]+)[\"”])?", re.I)
_INSERT = re.compile(r"after S\.?\s*No\.?\s*(\d+[A-Z]?) and the entries relating thereto,\s*the following serial numbers? "
                     r"and entries shall be inserted", re.I)
_OMIT_SCHED = re.compile(r"the Schedule\s+([IVX]+)\s*[–-]\s*[\d.]+\s*%,?\s*and the entries relating thereto shall be omitted", re.I)
_OMIT_SNO = re.compile(r"S\.?\s*No\.?\s*(\d+[A-Z]?) and the entries relating thereto shall be omitted", re.I)
_BLOCK = re.compile(r"[\"“](\d{1,4}[A-Z]?\.\s[^\"”]+)[\"”]")


def parse_amendment(text: str) -> tuple[list[dict], list[str]]:
    """Actions in one amending notification, in order, and the clauses that were not understood."""
    t = " ".join(text.split())
    start = re.search(r"In the said notification", t, re.I)
    t = t[start.end():] if start else t
    t = re.split(r"\b2\.\s+This notification shall come into force", t)[0]
    blocks = [b for b in _BLOCK.findall(t)]
    clauses = list(_CLAUSE.finditer(t)) + list(_OMIT_SCHED.finditer(t))
    clauses.sort(key=lambda m: m.start())
    actions, unknown = [], []
    for i, c in enumerate(clauses):
        seg = t[c.end(): clauses[i + 1].start() if i + 1 < len(clauses) else len(t)]
        if c.re is _OMIT_SCHED:
            actions.append({"op": "omit_schedule", "schedule": c.group(1).upper()})
            continue
        sch, found = c.group(1).upper(), False
        for m in _SUBST.finditer(seg):
            found = True
            actions.append({"op": "substitute", "schedule": sch, "sno": m.group(1), "column": int(m.group(2)),
                            "text": (m.group(3) or m.group(4) or "").strip()})
        for m in _INSERT.finditer(seg):
            found = True
            block = blocks.pop(0) if blocks else ""
            actions.append({"op": "insert", "schedule": sch, "after": m.group(1), "entries": parse_entries(block)})
        for m in _OMIT_SNO.finditer(seg):
            found = True
            actions.append({"op": "omit", "schedule": sch, "sno": m.group(1)})
        if not found:
            unknown.append(seg.strip()[:160])
    return actions, unknown


def apply(schedules: dict[str, dict], actions: list[dict], note: dict) -> list[str]:
    """Apply actions to the schedules in place; each touched entry gets a history line. Returns problems."""
    problems = []
    for a in actions:
        if a["op"] == "omit_schedule":
            for e in schedules.get(a["schedule"], {}).get("entries", []):
                e.setdefault("history", []).append({**note, "change": "omitted (whole schedule)"})
                e["omitted"] = True
            continue
        sch = schedules.get(a["schedule"])
        if not sch:
            problems.append(f"Schedule {a['schedule']} not found")
            continue
        ent = sch["entries"]
        if a["op"] == "insert":
            pos = next((i for i, e in enumerate(ent) if e["sno"] == a["after"]), None)
            if pos is None:
                problems.append(f"S. No. {a['after']} not found in Schedule {a['schedule']}")
                pos = len(ent) - 1
            for k, new in enumerate(a["entries"]):
                ent.insert(pos + 1 + k, {**new, "history": [{**note, "change": "inserted"}]})
        else:
            e = next((e for e in ent if e["sno"] == a["sno"] and not e.get("omitted")), None)
            if not e:
                problems.append(f"S. No. {a['sno']} not found in Schedule {a['schedule']}")
                continue
            if a["op"] == "omit":
                e["omitted"] = True
                e.setdefault("history", []).append({**note, "change": "omitted"})
            else:
                key = "codes" if a["column"] == 2 else "description"
                e.setdefault("history", []).append({**note, "change": f"column ({a['column']}) substituted",
                                                    "before": e[key]})
                e[key] = a["text"]
    return problems


# ---------------------------------------------------------------- index
def _docs(repo, pattern: str) -> list[dict]:
    return repo.query("""SELECT c.document_id, c.document_number, c.publication_date, c.effective_date, c.url,
                                v.clean_text, v.content_hash
                         FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
                         WHERE c.law_domain = 'gst' AND c.doc_type = 'notification' AND c.document_number ~* %s
                         ORDER BY c.publication_date, c.document_id""", (pattern,))


def _no(n: str) -> str:
    a, b = n.split("/")
    return rf"(?:^|[^0-9])0?{int(a)}/{b}\s*-\s*Central Tax \(Rate\)"


def _in_force(text: str) -> str | None:
    m = re.search(r"come into force (?:with effect )?(?:from|on)\s+(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(?:day of\s+)?"
                  r"([A-Z][a-z]+),?\s+(\d{4})", " ".join(text.split()))
    if not m:
        return None
    try:
        from datetime import datetime
        return datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%d %B %Y").date().isoformat()
    except ValueError:
        return None


def build(repo) -> dict[str, Any]:
    """The whole index: entries with rate, source and history, plus what was (not) applied."""
    principal = _docs(repo, _no(PRINCIPAL))
    if not principal:
        return {"entries": [], "missing": [f"{PRINCIPAL}-Central Tax (Rate)"], "amendments": [], "old": None}
    p = principal[0]
    sched = parse_schedules(p["clean_text"])
    exempt_docs = _docs(repo, _no(EXEMPT))
    ex = {"NIL": {"rate": 0.0, "entries": parse_entries(_exempt_table(exempt_docs[0]["clean_text"]))}} if exempt_docs else {}
    amendments = []
    rx = re.compile(r"amendments? in the notification[^.]{0,200}?No\.?\s*0?(9|10)/2025\s*-\s*Central Tax \(Rate\)", re.I)
    for d in repo.query("""SELECT c.document_id, c.document_number, c.publication_date, c.url, v.clean_text
                           FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
                           WHERE c.law_domain='gst' AND c.doc_type='notification' AND c.document_number ILIKE '%%Central Tax (Rate)%%'
                             AND c.publication_date >= %s ORDER BY c.publication_date, c.document_id""", (p["publication_date"],)):
        m = rx.search(" ".join(d["clean_text"].split()))
        if not m or d["document_id"] == p["document_id"]:
            continue
        target = sched if m.group(1) == "9" else ex
        actions, unknown = parse_amendment(d["clean_text"])
        if target is ex:      # the exemption list has one table: its clauses name no schedule
            actions = [dict(a, schedule="NIL") for a in actions] or _exempt_actions(d["clean_text"])
        note = {"notification": d["document_number"], "document_id": d["document_id"],
                "issued": str(d["publication_date"]), "in_force": _in_force(d["clean_text"])}
        problems = apply(target, actions, note) if actions else ["no change recognised"]
        amendments.append({**note, "amends": f"{m.group(1)}/2025", "applied": len(actions),
                           "problems": problems + [f"not understood: {u}" for u in unknown]})
    old = _docs(repo, _no(OLD))
    entries = []
    src = {"notification": p["document_number"], "document_id": p["document_id"], "in_force": _in_force(p["clean_text"])}
    for roman, s in {**sched, **ex}.items():
        for e in s["entries"]:
            if e.get("omitted"):
                continue
            exempt = roman == "NIL"
            base = ({"notification": exempt_docs[0]["document_number"], "document_id": exempt_docs[0]["document_id"],
                     "in_force": _in_force(exempt_docs[0]["clean_text"])} if exempt else src)
            entries.append({"schedule": "Exempt" if exempt else f"Schedule {roman}", "sno": e["sno"],
                            "codes": e["codes"], "keys": code_keys(e["codes"]), "description": e["description"],
                            "cgst": s["rate"], "gst": round(s["rate"] * 2, 3), **{"source": base},
                            "history": e.get("history", [])})
    old_entries = []
    if old:
        for roman, s in parse_schedules(old[0]["clean_text"]).items():
            for e in s["entries"]:
                old_entries.append({"schedule": f"Schedule {roman}", "sno": e["sno"], "codes": e["codes"],
                                    "keys": code_keys(e["codes"]), "description": e["description"], "gst": round(s["rate"] * 2, 3)})
    return {"entries": entries, "amendments": amendments, "missing": [] if exempt_docs else [f"{EXEMPT}-Central Tax (Rate)"],
            "old": {"notification": old[0]["document_number"], "document_id": old[0]["document_id"],
                    "issued": str(old[0]["publication_date"]), "entries": old_entries} if old else None,
            "principal": src}


def _exempt_table(text: str) -> str:
    t = " ".join(text.split())
    m = re.search(r"\(1\)\s*\(2\)\s*\(3\)", t)
    t = t[m.end():] if m else t
    # the closing Explanation (definitions) follows the table; explanations inside entries are kept
    m = list(re.finditer(r"Explanation\s*[.:]?\s*[-–—]*\s*(?:\(\w\)|For the purposes of this notification)", t))
    return t[: m[-1].start()] if m else t


def _exempt_actions(text: str) -> list[dict]:
    t = " ".join(text.split())
    out = []
    for m in _INSERT.finditer(t):
        blocks = _BLOCK.findall(t[m.end():])
        if blocks:
            out.append({"op": "insert", "schedule": "NIL", "after": m.group(1), "entries": parse_entries(blocks[0])})
    return out


def _matches(keys: list[str], q: str) -> bool:
    return any(k == "" or q.startswith(k) or k.startswith(q) for k in keys)


def search(index: dict, query: str, limit: int = 40) -> dict[str, Any]:
    """Entries matching an HSN (any length, spaces ignored) or words of the description."""
    q = (query or "").strip()
    digits = re.sub(r"\s", "", q)
    if digits.isdigit() and len(digits) >= 2:
        hit = [e for e in index["entries"] if e["keys"] and _matches([k for k in e["keys"] if k], digits)]
        old = [e for e in (index.get("old") or {}).get("entries", []) if _matches([k for k in e["keys"] if k], digits)]
    else:
        words = [w.lower() for w in re.findall(r"[A-Za-z]{3,}", q)]
        f = lambda e: words and all(w in e["description"].lower() for w in words)
        hit, old = [e for e in index["entries"] if f(e)], [e for e in (index.get("old") or {}).get("entries", []) if f(e)]
    hit.sort(key=lambda e: (-max((len(k) for k in e["keys"] if digits.startswith(k)), default=0), e["gst"]))
    return {"query": q, "entries": hit[:limit], "more": max(0, len(hit) - limit), "old": old[:10]}
