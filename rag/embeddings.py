"""Stage 5 of the ingest path (and step 1 of retrieval): turn text into vectors.

Where it sits: Logical layer 3 (index) and layer 4 (retrieval). The same
embedder must encode the chunks at ingest time and the question at query time.

Three interchangeable embedders, picked with RAG_EMBEDDER (see rag/settings.py):
  minilm   sentence-transformers all-MiniLM-L6-v2 (best quality; needs the model download)
  tfidf    scikit-learn TF-IDF over words and word pairs (offline, fitted on the corpus)
  hashing  scikit-learn hashing vectorizer (offline, no fitting, fixed size)
  auto     try minilm, fall back to tfidf if the model can't be loaded (the default)

To plug in an enterprise embedding endpoint, add a class with the same two
methods (fit, encode) and register it in get_embedder().
"""
from __future__ import annotations

import numpy as np


class Embedder:
    name = "base"
    min_score = 0.05   # cosine below this is treated as "not related" (drops noise hits)

    def fit(self, texts: list[str]) -> "Embedder":
        return self

    def encode(self, texts: list[str]) -> np.ndarray:  # returns L2-normalized float32 rows
        raise NotImplementedError


def _normalize(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype="float32")
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


class TfidfEmbedder(Embedder):
    name = "tfidf"

    def __init__(self):
        from sklearn.feature_extraction.text import TfidfVectorizer
        self.vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=1,
                                   token_pattern=r"(?u)\b[\w.\-]+\b")

    def fit(self, texts):
        self.vec.fit(texts)
        return self

    def encode(self, texts):
        return _normalize(self.vec.transform(texts).toarray())


class HashingEmbedder(Embedder):
    name = "hashing"

    def __init__(self, dim: int = 2048):
        from sklearn.feature_extraction.text import HashingVectorizer
        self.vec = HashingVectorizer(n_features=dim, ngram_range=(1, 2), alternate_sign=False, norm=None)

    def encode(self, texts):
        return _normalize(self.vec.transform(texts).toarray())


class MiniLMEmbedder(Embedder):
    name = "minilm"
    min_score = 0.25   # dense models give every pair some similarity, so the floor is higher

    def __init__(self, model: str = "sentence-transformers/all-MiniLM-L6-v2"):
        from sentence_transformers import SentenceTransformer  # optional dependency
        self.model_name = model
        self.model = SentenceTransformer(model)

    def encode(self, texts):
        return _normalize(self.model.encode(texts, show_progress_bar=False))

    # The model itself is not pickled; it is reloaded by name.
    def __getstate__(self):
        return {"model_name": self.model_name}

    def __setstate__(self, state):
        self.__init__(state["model_name"])


def get_embedder(name: str = "auto") -> Embedder:
    if name in ("auto", "minilm"):
        try:
            return MiniLMEmbedder()
        except Exception as exc:  # no package, or the model can't be downloaded
            if name == "minilm":
                raise
            print(f"[embeddings] MiniLM unavailable ({type(exc).__name__}); falling back to TF-IDF")
            return TfidfEmbedder()
    if name == "tfidf":
        return TfidfEmbedder()
    if name == "hashing":
        return HashingEmbedder()
    raise ValueError(f"unknown embedder {name!r}")
