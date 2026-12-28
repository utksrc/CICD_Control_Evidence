"""Stage 6 of the ingest path: the search indexes (FAISS vectors + BM25 keywords).

Where it sits: Logical layer 3 (index). Two indexes over the same chunks:
  - FAISS (inner product on L2-normalized vectors = cosine similarity) for meaning
  - BM25 for exact words, IDs and versions ("CHG0010105", "4.3.0", "PL-1105")
Hybrid search (rag/retrieve.py) uses both, because audit questions mix
free text ("overridden scan") with exact identifiers.

Saved files in data/index/: vectors.faiss, chunks.json, embedder.pkl, bm25.pkl
(the evidence graph, evidence.db, is written by rag/linking.py).
"""
from __future__ import annotations

import json
import math
import pickle
import re
from collections import Counter
from pathlib import Path

import faiss
import numpy as np

_TOKEN = re.compile(r"[a-z0-9]+(?:[.\-_#@][a-z0-9]+)*")


def tokenize(text: str) -> list[str]:
    """Lowercase tokens. Keeps compound IDs whole ("pl-1105", "4.3.0") and also adds their parts."""
    out = []
    for tok in _TOKEN.findall(text.lower()):
        out.append(tok)
        parts = re.split(r"[.\-_#@]", tok)
        if len(parts) > 1:
            out.extend(p for p in parts if p)
    return out


class BM25:
    """Plain Okapi BM25 so the keyword half of hybrid search is easy to read."""

    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = [len(d) for d in docs]
        self.avg = sum(self.len) / max(len(docs), 1)
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: list[str]) -> np.ndarray:
        s = np.zeros(len(self.tf), dtype="float32")
        for i, tf in enumerate(self.tf):
            norm = self.k1 * (1 - self.b + self.b * self.len[i] / self.avg)
            for t in query:
                if t in tf:
                    s[i] += self.idf[t] * tf[t] * (self.k1 + 1) / (tf[t] + norm)
        return s


class EvidenceIndex:
    def __init__(self, chunks, embedder, faiss_index, bm25):
        self.chunks, self.embedder, self.faiss, self.bm25 = chunks, embedder, faiss_index, bm25

    # ------------------------------------------------------------ build / save / load
    @classmethod
    def build(cls, chunks: list[dict], embedder) -> "EvidenceIndex":
        texts = [c["text"] for c in chunks]
        embedder.fit(texts)
        vecs = embedder.encode(texts)                       # one L2-normalized vector per chunk
        index = faiss.IndexFlatIP(vecs.shape[1])            # exact cosine search; fine at this size
        index.add(vecs)
        return cls(chunks, embedder, index, BM25([tokenize(t) for t in texts]))

    def save(self, d: Path) -> None:
        d.mkdir(parents=True, exist_ok=True)
        faiss.write_index(self.faiss, str(d / "vectors.faiss"))
        (d / "chunks.json").write_text(json.dumps(self.chunks, indent=1))
        (d / "embedder.pkl").write_bytes(pickle.dumps(self.embedder))
        (d / "bm25.pkl").write_bytes(pickle.dumps(self.bm25))

    @classmethod
    def load(cls, d: Path) -> "EvidenceIndex":
        return cls(json.loads((d / "chunks.json").read_text()),
                   pickle.loads((d / "embedder.pkl").read_bytes()),
                   faiss.read_index(str(d / "vectors.faiss")),
                   pickle.loads((d / "bm25.pkl").read_bytes()))

    # ------------------------------------------------------------ search
    def vector_search(self, query: str, allowed: list[int], k: int) -> list[tuple[int, float]]:
        """FAISS search restricted to the chunk ids the user may see (entitlement pre-filter)."""
        if not allowed:
            return []
        q = self.embedder.encode([query])
        params = faiss.SearchParameters(sel=faiss.IDSelectorBatch(np.array(allowed, dtype="int64")))
        scores, ids = self.faiss.search(q, min(k, len(allowed)), params=params)
        floor = getattr(self.embedder, "min_score", 0.0)
        return [(int(i), float(s)) for i, s in zip(ids[0], scores[0]) if i >= 0 and s >= floor]

    def keyword_search(self, query: str, allowed: list[int], k: int) -> list[tuple[int, float]]:
        s = self.bm25.scores(tokenize(query))
        ranked = sorted(((i, float(s[i])) for i in allowed if s[i] > 0), key=lambda x: -x[1])
        return ranked[:k]
