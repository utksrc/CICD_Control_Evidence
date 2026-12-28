"""Build a fresh index in a temp folder once per test run (TF-IDF, fully offline)."""
import os
import sys
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="rag_test_"))
os.environ["RAG_INDEX_DIR"] = str(_TMP / "index")
os.environ["RAG_AUDIT_LOG"] = str(_TMP / "audit_log.jsonl")
os.environ["RAG_EMBEDDER"] = "tfidf"
os.environ["RAG_LLM"] = "off"

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import pytest  # noqa: E402

from rag.ingest import run_ingest  # noqa: E402


@pytest.fixture(scope="session")
def built():
    report = run_ingest(quiet=True)
    from rag.query import load_backends
    load_backends.cache_clear()
    index, store = load_backends()
    return {"report": report, "index": index, "store": store, "dir": Path(os.environ["RAG_INDEX_DIR"])}
