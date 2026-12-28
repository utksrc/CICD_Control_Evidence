"""QUERY PATH (per question):  python -m rag.query --user auditor "your question"

Flow (logical layers 4 -> 6):
  1. question.parse()          what is being asked: apps, release, ticket, period, intent
  2. entitlements              narrow to the applications this user may see
  3. retrieve.hybrid_search()  FAISS + BM25 over chunks, fused and reranked
  4. evidence.EvidenceStore    exact evidence chain per deployment from the graph
  5. checks.run_checks()       deterministic pass/fail per control
  6. answer.write_answer()     cited answer (template, or LLM if configured)
  7. audit_log.log_event()     record question, records used and answer
"""
from __future__ import annotations

import argparse
import functools

from . import audit_log, settings
from .answer import write_answer
from .auth import get_user
from .checks import run_checks
from .evidence import EvidenceStore
from .index import EvidenceIndex
from .question import parse
from .retrieve import hybrid_search


@functools.lru_cache(maxsize=1)
def load_backends(index_dir: str | None = None):
    d = settings.INDEX_DIR if index_dir is None else index_dir
    from pathlib import Path
    d = Path(d)
    return EvidenceIndex.load(d), EvidenceStore(d / "evidence.db")


def answer_question(question: str, user, index: EvidenceIndex | None = None,
                    store: EvidenceStore | None = None, log: bool = True) -> dict:
    if index is None or store is None:
        index, store = load_backends()

    q = parse(question)                                            # 1. understand
    denied = [a for a in q.apps if not user.can_see(a)]            # 2. entitlements
    q.apps = [a for a in q.apps if user.can_see(a)]
    if denied and not q.apps:
        q.apps = ["__none__"]                                      # asked only about apps they can't see
    scope_apps = [a for a in (q.apps or user.allowed_apps) if a in settings.APPS]

    hits = hybrid_search(index, q, user)                           # 3. hybrid search

    ctx = {"hits": hits, "verdicts": [], "chains": {}, "failing": [], "denied_apps": denied}
    if q.intent in ("evidence", "exceptions"):                     # 4 + 5. chain and checks
        deps = store.list_deployments(scope_apps, q.period, q.versions or None, q.tickets or None)
        for d in deps:
            chain = store.chain(d["deploy_id"])
            ctx["chains"][d["deploy_id"]] = chain
            ctx["verdicts"].append(run_checks(chain))
        focus = [c for c in q.controls]
        ctx["focus_controls"] = focus
        ctx["failing"] = [v for v in ctx["verdicts"] if any(
            r["status"] == "FAIL" and (not focus or r["control"] in focus) for r in v["results"])]
    elif q.intent == "completeness":
        ctx["completeness"] = store.completeness(scope_apps, q.period)
    elif q.intent == "config":
        ctx["config"] = store.config_state(scope_apps, q.period)

    ans = write_answer(q, user, ctx, store)                        # 6. cited answer

    result = {
        "question": question, "user": user.username, "intent": q.intent,
        "parsed": {"apps": q.apps, "versions": q.versions, "tickets": q.tickets, "period": q.period,
                   "controls": q.controls},
        "answer": ans["markdown"], "writer": ans["writer"], "sources": ans["sources"],
        "verdicts": ctx["verdicts"], "chains": ctx["chains"],
        "hits": [{"record_id": h.chunk["record_id"], "score": round(h.score, 4), "vector_rank": h.vector_rank,
                  "keyword_rank": h.keyword_rank, "why": h.why, "text": h.chunk["text"]} for h in hits],
    }
    if log:                                                        # 7. audit trail
        audit_log.log_event("query", user.username, question=question, intent=q.intent,
                            records=[s["record_id"] for s in ans["sources"]], writer=ans["writer"],
                            verdicts={v["deploy_id"]: v["overall"] for v in ctx["verdicts"]},
                            answer=ans["markdown"])
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Ask the evidence RAG a question")
    ap.add_argument("question")
    ap.add_argument("--user", default="auditor", help="demo user name (entitlements apply)")
    a = ap.parse_args()
    r = answer_question(a.question, get_user(a.user))
    print(f"[intent: {r['intent']} | writer: {r['writer']}]\n")
    print(r["answer"])
    print("\nSources:")
    for s in r["sources"]:
        print(f"  [{s['n']}] {s['source_file']} › {s['record_id']} › {s['timestamp']}"
              + ("" if s["cited"] else "  (retrieved, not cited)"))
