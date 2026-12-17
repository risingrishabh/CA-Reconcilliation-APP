"""GST Council meetings and their recommendations, linked to the notifications that put them into force (P3).

* Meetings come from the Council's meetings table (gst_council_meetings) and, for a meeting the table does not list
  yet, from the Council's own press release about it.
* Recommendations are the headline lines of the Council's press release for the meeting.
* A recommendation is linked to a CBIC notification or circular (or a GSTN advisory) issued after the meeting and
  before the next one when (a) the document cites the meeting by number, or (b) it was issued "on the
  recommendations of the Council" and contains the recommendation's distinctive words. The link is an automatic
  match and says so; a CA confirms it. With no match the recommendation shows "Not yet notified".
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

_NUM = re.compile(r"\b(\d{1,2})\s*(?:st|nd|rd|th)?\s+(?:GST\s+Council\s+)?meeting", re.I)
_STARTS = (r"GST Council (?:recommends|approves|has recommended|decided)|Exemption of|Reduction of|Rationalisation of|"
           r"Rationalization of|Correction of|Uniform rate|Increase of|Simplification of|Removal of")
_SKIP = re.compile(r"multi-sectoral|with a focus on|citizen-centric|Next-generation", re.I)
_STOP = set("""gst council recommends recommended approves approved reduction rate rates from with which their there such
the and for all other into than this that will been have under made more less upto those these being both also
goods services service measures measure scheme process processes further various including include certain
common items item man smoother wider faster small businesses business across states state sector based
standards related relating clarification simplification rationalisation rationalization correction exemption
uniform tier structure removal raising general eligibility input credit almost host having value used current
long-pending reducing irrespective code equal below such whether etc various improve""".split())


def _suffix(n: int) -> str:
    return "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def recommendations(text: str) -> list[str]:
    """Headline recommendations of a Council press release, in order, as written."""
    t = " ".join(text.split())
    head = re.split(r"The \d{1,2}\s*(?:st|nd|rd|th)? (?:meeting|Meeting) of the GST Council was held", t)[0]
    head = re.sub(r"Posted On:.*?by PIB \w+", " ", head)
    parts = re.split(rf"(?=\b(?:{_STARTS})\b)", head)
    out = []
    for p in parts[1:]:
        p = p.strip(" .;")
        if len(p) < 15 or _SKIP.search(p):
            continue
        out.append(p[:400])
    return out


def keywords(rec: str) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z-]{3,}", rec.lower())
    seen = []
    for w in words:
        if w not in _STOP and w not in seen and not w.isdigit():
            seen.append(w)
    return seen[:8]


def _pref(number: str | None) -> int:
    n = (number or "").lower()
    return 0 if "central tax" in n or "circular" in n else 1 if "integrated" in n else 2


def _near(text: str, kw: list[str], window: int = 300) -> list[str]:
    """The most keywords that occur together within ``window`` characters of each other in the text."""
    pos = sorted((m.start(), w) for w in kw for m in re.finditer(rf"\b{re.escape(w)}", text))
    best: list[str] = []
    j = 0
    for i in range(len(pos)):
        while pos[i][0] - pos[j][0] > window:
            j += 1
        got = list(dict.fromkeys(w for _, w in pos[j:i + 1]))
        if len(got) > len(best):
            best = got
    return best


def meetings(repo) -> list[dict[str, Any]]:
    rows = repo.query("""SELECT c.document_id, c.document_number, c.title, c.url, c.publication_date, v.clean_text
                         FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
                         WHERE c.law_domain='gst' AND c.doc_type='meeting' ORDER BY c.publication_date DESC""")
    out: dict[int, dict] = {}
    for r in rows:
        m = re.match(r"(\d+)", r["document_number"] or r["title"] or "")
        if not m:
            continue
        txt = " ".join(r["clean_text"].split())
        links = dict(re.findall(r"(Agenda|Minutes): (https?://\S+?\.pdf)", txt))
        venue = re.search(r"held on .+? at (.+?)\.", txt)
        out[int(m.group(1))] = {"number": int(m.group(1)), "date": r["publication_date"], "venue": venue.group(1) if venue else "",
                                "document_id": r["document_id"], "agenda": links.get("Agenda"), "minutes": links.get("Minutes"),
                                "press": [], "source": r["url"]}
    press = repo.query("""SELECT c.document_id, c.doc_type, c.document_number, c.title, c.url, c.publication_date, v.clean_text
                          FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
                          WHERE c.law_domain='gst' AND c.doc_category='GST Council' ORDER BY c.publication_date DESC""")
    for p in press:
        m = re.search(r"(\d{1,2})\s*(?:st|nd|rd|th)\b", p["document_number"] or p["title"] or "")
        if not m:
            continue
        n = int(m.group(1))
        is_pr = (p["document_number"] or "").lower().startswith("press release")
        meet = out.setdefault(n, {"number": n, "date": p["publication_date"] if is_pr else None, "venue": "",
                                  "document_id": None, "agenda": None, "minutes": None, "press": [],
                                  "source": p["url"], "from_press_release": True})
        meet["press"].append({"document_id": p["document_id"], "title": p["title"], "url": p["url"],
                              "kind": "Press release" if is_pr else "FAQs", "text": p["clean_text"]})
    ms = sorted(out.values(), key=lambda m: -m["number"])
    for i, m in enumerate(ms):
        m["name"] = f"{m['number']}{_suffix(m['number'])} GST Council meeting"
        m["next_date"] = ms[i - 1]["date"] if i > 0 else None
    return ms


def _candidates(repo, start: date, end: date | None) -> list[dict]:
    return repo.query("""SELECT c.document_id, c.doc_type, c.document_number, c.title, c.publication_date, c.url,
                                left(v.clean_text, 200000) AS t
                         FROM v_current_documents c JOIN document_versions v ON v.id = c.version_id
                         WHERE c.law_domain='gst' AND c.doc_type IN ('notification','circular')
                           AND c.publication_date >= %s AND (%s::date IS NULL OR c.publication_date < %s::date)
                         ORDER BY c.publication_date, c.document_id""", (start, end, end))


def link(repo, meeting: dict) -> dict:
    """The meeting with its recommendations and, for each, the matching documents (or none)."""
    pr = next((p for p in meeting["press"] if p["kind"] == "Press release"), None)
    meeting = dict(meeting, recommendations=[], cites=[])
    if not meeting["date"]:
        return meeting
    cands = _candidates(repo, meeting["date"], meeting.get("next_date"))
    for c in cands:
        t = " ".join(c.pop("t").split())
        c["cites"] = any(int(m.group(1)) == meeting["number"] and "council" in t[max(0, m.start() - 120): m.end() + 60].lower()
                         for m in _NUM.finditer(t))
        c["council"] = c["cites"] or bool(re.search(r"recommendations? of the (?:GST )?Council", t, re.I))
        c["low"] = (c["title"] or "").lower() + " " + t.lower()
    meeting["cites"] = [{k: c[k] for k in ("document_id", "doc_type", "document_number", "publication_date")}
                        for c in cands if c["cites"]]
    if not pr:
        return meeting
    for rec in recommendations(pr["text"]):
        kw = keywords(rec)
        scored = []
        for c in cands:
            if not c["council"] or not kw:
                continue
            hits = _near(c["low"], kw)
            rate_only = len(kw) == 1 and "(rate)" in (c["document_number"] or "").lower()
            if (len(hits) >= 2 or (rate_only and hits)) and len(hits) / len(kw) >= 0.5:
                scored.append((len(hits) + (1 if c["cites"] else 0), c, hits))
        scored.sort(key=lambda x: (-x[0], _pref(x[1]["document_number"]), x[1]["publication_date"]))
        seen, keep = set(), []
        for sc in scored:              # one link per notification number: the Central Tax one
            root = re.sub(r"-\s*(Central|Integrated|Union Territory) Tax", "", sc[1]["document_number"] or "")
            if root not in seen:
                seen.add(root)
                keep.append(sc)
        scored = keep
        meeting["recommendations"].append({
            "text": rec, "keywords": kw,
            "links": [{"document_id": c["document_id"], "doc_type": c["doc_type"], "document_number": c["document_number"],
                       "publication_date": c["publication_date"], "matched": hits, "cites": c["cites"]}
                      for _, c, hits in scored[:3]]})
    return meeting


def all_linked(repo, since: date = date(2025, 4, 1)) -> list[dict]:
    """Meetings, newest first; recommendations are linked for meetings held since ``since``."""
    out = []
    for m in meetings(repo):
        out.append(link(repo, m) if m["date"] and m["date"] >= since else dict(m, recommendations=[], cites=[]))
    for m in out:
        for p in m["press"]:
            p.pop("text", None)
    return out
