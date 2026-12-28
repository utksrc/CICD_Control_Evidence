"""Query path, step 2: entitlement filter + hybrid search + rerank.

Where it sits: Logical layer 4 (retrieval). Finds the free-text evidence
(tickets, log lines, configs, reviews) that best matches the question.

  1. Entitlement filter  keep only chunks from applications the user may see.
                         Applied BEFORE search, inside FAISS (IDSelector), so
                         hidden records can't leak through ranking.
  2. Hybrid search       FAISS vector search (meaning) + BM25 (exact words/IDs)
  3. Fusion              Reciprocal Rank Fusion: score = sum 1 / (60 + rank)
  4. Rerank              simple, explainable boosts: exact ID/version match,
                         app match, record type that fits the question's intent
"""
from __future__ import annotations

from dataclasses import dataclass

from . import settings
from .index import EvidenceIndex, tokenize

INTENT_KINDS = {
    "config": {"branch_protection", "branch_protection_change"},
    "completeness": {"deploy_log", "pipeline_run"},
    "evidence": {"deploy_log", "pipeline_run", "change_ticket", "pull_request", "artifact"},
}


@dataclass
class Hit:
    chunk: dict
    score: float
    vector_rank: int | None
    keyword_rank: int | None
    why: list[str]


def allowed_chunk_ids(index: EvidenceIndex, user, apps_filter: list[str] | None = None) -> list[int]:
    ids = []
    for i, c in enumerate(index.chunks):
        if not user.can_see(c["app"]):
            continue                                    # entitlement: never searched, never shown
        if apps_filter and c["app"] not in apps_filter:
            continue                                    # question named specific apps
        ids.append(i)
    return ids


def hybrid_search(index: EvidenceIndex, question, user, top_k: int = settings.TOP_K) -> list[Hit]:
    allowed = allowed_chunk_ids(index, user, question.apps or None)
    vec = index.vector_search(question.text, allowed, settings.CANDIDATES)
    kw = index.keyword_search(question.text, allowed, settings.CANDIDATES)

    # ---- Reciprocal Rank Fusion
    fused: dict[int, dict] = {}
    for rank, (i, _) in enumerate(vec, 1):
        fused.setdefault(i, {"score": 0.0, "v": None, "k": None})
        fused[i]["score"] += 1 / (settings.RRF_K + rank)
        fused[i]["v"] = rank
    for rank, (i, _) in enumerate(kw, 1):
        fused.setdefault(i, {"score": 0.0, "v": None, "k": None})
        fused[i]["score"] += 1 / (settings.RRF_K + rank)
        fused[i]["k"] = rank

    # ---- Rerank with exact-match boosts (cheap, transparent stand-in for a cross-encoder)
    wanted_ids = {x.lower() for x in question.versions + question.tickets + question.runs}
    q_tokens = set(tokenize(question.text))
    hits = []
    for i, f in fused.items():
        c = index.chunks[i]
        score, why = f["score"], []
        id_hits = wanted_ids & (set(c["ids"]) | set(tokenize(c["text"])))
        if id_hits:
            score += 0.05 * len(id_hits)
            why.append("exact id/version match: " + ", ".join(sorted(id_hits)))
        if question.apps and c["app"] in question.apps:
            score += 0.005
            why.append("same application")
        if c["kind"] in INTENT_KINDS.get(question.intent, set()):
            score += 0.01
            why.append(f"record type fits a {question.intent} question")
        overlap = len(q_tokens & set(tokenize(c["text"])))
        score += 0.001 * overlap
        hits.append(Hit(c, score, f["v"], f["k"], why))
    hits.sort(key=lambda h: -h.score)
    return hits[:top_k]
