"""Command-line interface:  python -m taxagent <command>"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from .config import get_settings


def _repo(s):
    from .db import Repository
    r = Repository(s.database_url, s.embedding_dim)
    r.init_schema()
    return r


def cmd_init_db(s, a):
    r = _repo(s)
    if a.reset:
        r.reset(); r.init_schema()
    print("Schema ready.")


def cmd_run(s, a):
    from .ai.llm import LLMClient
    from .pipeline import Pipeline
    from .sources import build_sources
    if a.sources:
        s.sources = a.sources.split(",")
    r = _repo(s)
    print(f"Mode: {'OFFLINE (rule-based AI)' if s.offline else 'OpenAI ' + s.openai_model}; sources: {s.sources}")
    stats = Pipeline(s, r, LLMClient(s), build_sources(s)).run(trigger="manual", limit=a.limit)
    print(json.dumps(stats, indent=2, default=str))
    return 0 if stats["status"].startswith("completed") else 1


def cmd_check_sources(s, a):
    """Feasibility check: can we reach each source and find documents?"""
    from .fetch import FetchError
    from .sources import build_sources
    names = a.sources.split(",") if a.sources else s.sources
    ok = True
    for src in build_sources(s, names):
        try:
            refs = []
            for ref in src.discover():
                refs.append(ref)
                if len(refs) >= 5:
                    break
            print(f"[OK]   {src.name}: {len(refs)} document link(s) found")
            for r_ in refs:
                print(f"         - {r_.external_id or ''} {r_.title[:80]} -> {r_.url}")
        except FetchError as e:
            ok = False
            print(f"[FAIL] {src.name}: {e}")
    return 0 if ok else 1


def cmd_search(s, a):
    from .ai.llm import LLMClient
    r = _repo(s)
    llm = LLMClient(s)
    for row in r.search(llm.embed([a.query])[0], k=a.k, doc_type=a.type, category=a.category):
        print(f"{row['similarity']:.3f}  [{row['doc_type']}] {row['document_number'] or ''}  {row['title'] or ''}")
        print(f"        {row['url']}")
        print("        " + row["content"][:220].replace("\n", " ") + "...\n")


def cmd_show(s, a):
    r = _repo(s)
    rows = r.query("""SELECT * FROM v_current_documents ORDER BY publication_date DESC NULLS LAST LIMIT %s""",
                   (a.limit,))
    for x in rows:
        print(f"#{x['document_id']} v{x['version_no']} [{x['doc_type']}] {x['document_number'] or ''} | "
              f"{x['publication_date']} | {x['validation_status']} ({x['validation_score']}) | review: {x['review_status']}")
        print(f"   {x['title']}")
        print(f"   sections: {', '.join(x['section_references'] or [])} | categories: {', '.join(x['tax_categories'] or [])}")
        if a.summaries:
            print(f"   SUMMARY: {x['plain_summary']}")
        print()


def cmd_review(s, a):
    r = _repo(s)
    if a.approve or a.reject:
        sid = a.approve or a.reject
        r.set_review(sid, "approved" if a.approve else "rejected", a.reviewer, a.notes)
        print(f"Summary {sid} marked {'approved' if a.approve else 'rejected'}.")
        return
    for q in r.review_queue():
        print(f"summary_id={q['summary_id']} score={q['validation_score']} {q['document_number'] or ''} {q['url']}")
        for i in q["validation_issues"]:
            print(f"    - {i}")


def cmd_history(s, a):
    for h in _repo(s).history(a.url):
        print(json.dumps(h, default=str))


def cmd_stats(s, a):
    r = _repo(s)
    print(json.dumps(r.stats(), indent=2, default=str))
    for run in r.query("SELECT id, started_at, finished_at, status, stats FROM processing_runs ORDER BY id DESC LIMIT 5"):
        st = run["stats"] or {}
        print(f"run {run['id']} {run['status']} {run['started_at']:%Y-%m-%d %H:%M} new={st.get('new')} "
              f"changed={st.get('changed')} unchanged={st.get('unchanged')} errors={st.get('error')}")


def cmd_web(s, a):
    from .web import serve
    serve(s, host=a.host, port=a.port)


def cmd_schedule(s, a):
    from .scheduler import start
    start(s, run_now=a.now)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="taxagent", description="Indian Income Tax research agent (POC)")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    x = sub.add_parser("init-db", help="create / migrate the database schema"); x.add_argument("--reset", action="store_true")
    x.set_defaults(fn=cmd_init_db)
    x = sub.add_parser("check-sources", help="feasibility check of configured sources")
    x.add_argument("--sources"); x.set_defaults(fn=cmd_check_sources)
    x = sub.add_parser("run", help="collect and process documents once")
    x.add_argument("--sources", help="comma-separated, e.g. incometax_circulars,manual_inbox")
    x.add_argument("--limit", type=int, help="max documents per source"); x.set_defaults(fn=cmd_run)
    x = sub.add_parser("schedule", help="run on SCHEDULE_CRON"); x.add_argument("--now", action="store_true")
    x.set_defaults(fn=cmd_schedule)
    x = sub.add_parser("search", help="semantic search"); x.add_argument("query"); x.add_argument("-k", type=int, default=5)
    x.add_argument("--type"); x.add_argument("--category"); x.set_defaults(fn=cmd_search)
    x = sub.add_parser("show", help="list current documents"); x.add_argument("--limit", type=int, default=20)
    x.add_argument("--summaries", action="store_true"); x.set_defaults(fn=cmd_show)
    x = sub.add_parser("review", help="human review queue")
    x.add_argument("--approve", type=int); x.add_argument("--reject", type=int)
    x.add_argument("--reviewer", default="reviewer"); x.add_argument("--notes"); x.set_defaults(fn=cmd_review)
    x = sub.add_parser("history", help="version history of a document URL"); x.add_argument("url")
    x.set_defaults(fn=cmd_history)
    x = sub.add_parser("stats", help="repository and run statistics"); x.set_defaults(fn=cmd_stats)
    x = sub.add_parser("web", help="read-only results viewer in the browser (http://127.0.0.1:8000)")
    x.add_argument("--host", default="127.0.0.1"); x.add_argument("--port", type=int, default=8000)
    x.set_defaults(fn=cmd_web)

    a = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return a.fn(get_settings(), a) or 0


if __name__ == "__main__":
    sys.exit(main())
