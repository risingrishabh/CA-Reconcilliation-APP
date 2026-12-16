"""LangGraph orchestration of the collection -> processing -> storage pipeline.

Per-document graph:

    fetch -> extract -> register --(new/changed)--> classify -> summarize -> validate -> store -> embed -> END
                           \\--(unchanged/duplicate)--> END
    any node error -> record_error -> END
"""
from __future__ import annotations

import logging
import time
from datetime import date
from typing import Any, Callable, TypedDict

from langgraph.graph import END, StateGraph

from .ai.embed import build_embedding_items
from .ai.llm import BudgetExceeded, LLMClient
from .ai.processor import extract_metadata, summarize
from .config import Settings
from .db import Repository
from .domain import detect_domain, related_law_keys
from .extract import extract_document
from .models import DocumentMetadata, DocumentRef, ExtractedDocument, RawDocument, Summary, ValidationResult
from .sources import Source, build_sources
from .validate import validate

log = logging.getLogger(__name__)


class DocState(TypedDict, total=False):
    ref: DocumentRef
    source: Source
    run_id: int
    raw: RawDocument
    extracted: ExtractedDocument
    registration: dict[str, Any]
    metadata: DocumentMetadata
    summary: Summary
    validation: ValidationResult
    outcome: str                # new | changed | unchanged | duplicate | error
    error: str
    error_stage: str
    timings: dict[str, float]


class Pipeline:
    def __init__(self, settings: Settings, repo: Repository, llm: LLMClient,
                 sources: list[Source] | None = None):
        self.s = settings
        self.repo = repo
        self.llm = llm
        self.sources = sources if sources is not None else build_sources(settings)
        self.graph = self._build_graph()

    # ------------------------------------------------------------- nodes
    def _node(self, stage: str, fn):
        def wrapper(state: DocState) -> DocState:
            t0 = time.perf_counter()
            try:
                update = fn(state) or {}
            except BudgetExceeded:
                raise
            except Exception as e:  # noqa: BLE001 - every failure is logged, the run continues
                log.exception("[%s] %s failed", stage, state["ref"].url)
                update = {"error": f"{e.__class__.__name__}: {e}", "error_stage": stage, "outcome": "error"}
            timings = dict(state.get("timings", {}))
            timings[stage] = round(time.perf_counter() - t0, 3)
            update["timings"] = timings
            return update
        return wrapper

    def fetch(self, st: DocState) -> DocState:
        raw = st["source"].download(st["ref"])
        return {"raw": raw}

    def extract(self, st: DocState) -> DocState:
        ext = extract_document(st["raw"], self.s)
        if not ext.clean_text.strip():
            raise ValueError("no text could be extracted (" + "; ".join(ext.quality_issues[:3]) + ")")
        return {"extracted": ext}

    def register(self, st: DocState) -> DocState:
        reg = self.repo.register_version(st["raw"], st["extracted"])
        return {"registration": reg, "outcome": reg["status"]}

    def classify(self, st: DocState) -> DocState:
        ref = st["ref"]
        text = st["extracted"].clean_text
        meta = extract_metadata(self.llm, text, ref.title, ref.hint_doc_type)
        if not meta.document_number and ref.external_id:
            meta.document_number = ref.external_id
        if ref.authoritative:
            # The publishing authority's own listing (number, title, date, type) wins over text extraction.
            if ref.hint_doc_type:
                meta.doc_type, meta.doc_type_confidence = ref.hint_doc_type, 1.0
            meta.document_number = ref.external_id or meta.document_number
            meta.title = ref.title or meta.title
            meta.publication_date = ref.listed_date or meta.publication_date
            if ref.extra.get("amended"):          # laws: the date the source's consolidated text runs to
                try:
                    meta.effective_date = date.fromisoformat(ref.extra["amended"])
                except ValueError:
                    pass
        elif not meta.publication_date and ref.listed_date:
            meta.publication_date = ref.listed_date
        meta.law_domain = ref.law_domain or detect_domain(text, ref.title)
        meta.doc_category = ref.category
        meta.law_status = ref.extra.get("law_status")
        meta.related_laws = related_law_keys(meta.doc_type.value, meta.title or ref.title, ref.category, text)
        meta.taxpayer_types = list(ref.extra.get("taxpayer_types") or [])
        if ref.extra.get("assessment_years"):          # the publisher's own assessment year
            meta.assessment_years = list(ref.extra["assessment_years"])
        return {"metadata": meta}

    def summarize(self, st: DocState) -> DocState:
        return {"summary": summarize(self.llm, st["extracted"].clean_text, st["metadata"])}

    def validate(self, st: DocState) -> DocState:
        v = validate(st["extracted"], st["metadata"], st["summary"], self.llm, self.s.review_threshold)
        meta = st["metadata"]
        # Never store section references that do not occur in the source text.
        from .validate import section_in_text
        kept = [x for x in meta.section_references if section_in_text(x, st["extracted"].clean_text)]
        if len(kept) != len(meta.section_references):
            v.checks["sections_removed"] = [x for x in meta.section_references if x not in kept]
            meta = meta.model_copy(update={"section_references": kept})
        return {"validation": v, "metadata": meta}

    def store(self, st: DocState) -> DocState:
        vid = st["registration"]["version_id"]
        self.repo.save_metadata(vid, st["metadata"], self.llm.model_name)
        self.repo.save_summary(vid, st["summary"], st["validation"], self.llm.model_name)
        return {}

    def embed(self, st: DocState) -> DocState:
        vid = st["registration"]["version_id"]
        items = build_embedding_items(self.llm, st["extracted"].clean_text, st["summary"], st["metadata"].title)
        self.repo.save_chunks(vid, items, self.llm.embedding_model_name)
        return {}

    def record_error(self, st: DocState) -> DocState:
        self.repo.conn.rollback()
        self.repo.log(st.get("run_id"), st.get("error_stage", "unknown"), "error", st.get("error", ""),
                      st["ref"].url)
        return {}

    # ------------------------------------------------------------- graph
    def _build_graph(self):
        g = StateGraph(DocState)
        for name in ["fetch", "extract", "register", "classify", "summarize", "validate", "store", "embed"]:
            g.add_node(name, self._node(name, getattr(self, name)))
        g.add_node("record_error", self.record_error)
        g.set_entry_point("fetch")

        def ok(next_node):
            return lambda st: "record_error" if st.get("error") else next_node

        g.add_conditional_edges("fetch", ok("extract"), ["extract", "record_error"])
        g.add_conditional_edges("extract", ok("register"), ["register", "record_error"])
        g.add_conditional_edges(
            "register",
            lambda st: "record_error" if st.get("error") else (
                "classify" if st.get("outcome") in ("new", "changed") else END),
            ["classify", "record_error", END])
        g.add_conditional_edges("classify", ok("summarize"), ["summarize", "record_error"])
        g.add_conditional_edges("summarize", ok("validate"), ["validate", "record_error"])
        g.add_conditional_edges("validate", ok("store"), ["store", "record_error"])
        g.add_conditional_edges("store", ok("embed"), ["embed", "record_error"])
        g.add_conditional_edges("embed", lambda st: "record_error" if st.get("error") else END,
                                ["record_error", END])
        g.add_edge("record_error", END)
        return g.compile()

    # --------------------------------------------------------------- run
    def process_ref(self, source: Source, ref: DocumentRef, run_id: int) -> DocState:
        return self.graph.invoke({"ref": ref, "source": source, "run_id": run_id})

    def run(self, trigger: str = "manual", limit: int | None = None,
            progress: Callable[[dict], None] | None = None,
            should_stop: Callable[[], bool] | None = None) -> dict:
        """One collection run. ``progress`` receives a dict after every document; ``should_stop`` is
        checked between documents so a run started from the web page can be cancelled cleanly."""
        def report(**kw):
            if progress:
                try:
                    progress(kw)
                except Exception:  # noqa: BLE001 - progress display must never break a run
                    log.debug("progress callback failed", exc_info=True)

        run_id = self.repo.start_run(trigger, [s.name for s in self.sources])
        stats: dict[str, Any] = {"discovered": 0, "new": 0, "changed": 0, "unchanged": 0, "duplicate": 0,
                                 "error": 0, "needs_review": 0, "passed": 0, "failed_validation": 0,
                                 "ocr_documents": 0, "source_errors": {}}
        status = "completed"
        stats["skipped_known"] = 0
        try:
            for si, src in enumerate(self.sources, 1):
                if should_stop and should_stop():
                    status = "cancelled"
                    break
                report(run_id=run_id, phase="discover", source=src.name, source_no=si,
                       sources=len(self.sources), done=0, total=0, stats=stats)
                try:
                    refs = list(src.discover())
                except Exception as e:  # noqa: BLE001
                    stats["source_errors"][src.name] = str(e)
                    self.repo.log(run_id, "discover", "error", f"{src.name}: {e}")
                    continue
                self.repo.log(run_id, "discover", "info", f"{src.name}: {len(refs)} document(s) found")
                todo = refs[:limit] if limit else refs
                for di, ref in enumerate(todo, 1):
                    if should_stop and should_stop():
                        status = "cancelled"
                        break
                    stats["discovered"] += 1
                    report(run_id=run_id, phase="process", source=src.name, source_no=si,
                           sources=len(self.sources), done=di - 1, total=len(todo),
                           current=ref.external_id or ref.title, stats=stats)
                    if ref.fingerprint and self.repo.known_fingerprint(ref.url) == ref.fingerprint:
                        # Listed exactly as before (same file, same amendment date): nothing to download.
                        stats["unchanged"] += 1
                        stats["skipped_known"] += 1
                        self.repo.touch(ref.url)
                        continue
                    st = self.process_ref(src, ref, run_id)
                    outcome = st.get("outcome", "error")
                    if outcome in ("new", "changed", "unchanged", "duplicate") and not st.get("error") and ref.fingerprint:
                        self.repo.set_fingerprint(ref.url, ref.fingerprint)
                    stats[outcome] = stats.get(outcome, 0) + 1
                    if st.get("extracted") is not None and st["extracted"].ocr_used:
                        stats["ocr_documents"] += 1
                    v = st.get("validation")
                    if v is not None and outcome in ("new", "changed") and not st.get("error"):
                        key = {"passed": "passed", "needs_review": "needs_review"}.get(v.status, "failed_validation")
                        stats[key] += 1
                        self.repo.log(run_id, "validate", "info" if v.status == "passed" else "warning",
                                      f"{v.status} (score {v.score})", ref.url, {"issues": v.issues})
                    elif outcome in ("unchanged", "duplicate"):
                        self.repo.touch(ref.url)
                        self.repo.log(run_id, "register", "info", outcome, ref.url)
                if status == "cancelled":
                    break
        except BudgetExceeded as e:
            status = "stopped_budget"
            self.repo.log(run_id, "ai", "error", str(e))
        except Exception as e:
            status = "failed"
            self.repo.log(run_id, "run", "error", repr(e))
            raise
        finally:
            stats["llm_usage"] = self.llm.usage()
            if status == "completed" and (stats["error"] or stats["source_errors"]):
                status = "completed_with_errors"
            self.repo.finish_run(run_id, status, stats)
            report(run_id=run_id, phase="finished", status=status, stats=stats)
        stats["run_id"] = run_id
        stats["status"] = status
        return stats
