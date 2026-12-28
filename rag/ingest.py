"""INGEST PATH (run once, or whenever sources change):  python -m rag.ingest

Flow (logical layers 1 -> 3):
  1. sources.load_all()      read every source file into normalized records
  2. masking.mask_records()  mask secrets / card numbers before anything is stored
  3. linking.build_graph()   link records by commit, run, ticket, version -> evidence.db
  4. chunking.chunk_records() split records into searchable chunks with metadata
  5. embeddings + index      embed chunks, store them in FAISS, build BM25
  6. save                    everything lands in data/index/
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from . import chunking, embeddings, linking, masking, settings, sources
from .index import EvidenceIndex


def run_ingest(sources_dir: Path | None = None, index_dir: Path | None = None,
               embedder_name: str | None = None, quiet: bool = False) -> dict:
    t0 = time.time()
    index_dir = Path(index_dir or settings.INDEX_DIR)

    records = sources.load_all(sources_dir)                       # 1. load
    masked = masking.mask_records(records)                        # 2. mask
    graph = linking.build_graph(records, index_dir / "evidence.db")  # 3. link
    chunks = chunking.chunk_records(records)                      # 4. chunk
    embedder = embeddings.get_embedder(embedder_name or settings.EMBEDDER)
    index = EvidenceIndex.build(chunks, embedder)                 # 5. embed + index
    index.save(index_dir)                                         # 6. save

    report = {
        "records": len(records),
        "records_by_source": _count(r.source_file for r in records),
        "masked_items": masked,
        "deployments": graph["deployments"],
        "links": graph["links"],
        "chunks": len(chunks),
        "embedder": embedder.name,
        "vector_dim": index.faiss.d,
        "seconds": round(time.time() - t0, 2),
    }
    (index_dir / "ingest_report.json").write_text(json.dumps(report, indent=2))
    if not quiet:
        print(json.dumps(report, indent=2))
    return report


def _count(items) -> dict:
    out: dict[str, int] = {}
    for i in items:
        out[i] = out.get(i, 0) + 1
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Build the evidence graph and search index")
    ap.add_argument("--embedder", choices=["auto", "minilm", "tfidf", "hashing"], default=None)
    ap.add_argument("--sources", type=Path, default=None)
    ap.add_argument("--index", type=Path, default=None)
    a = ap.parse_args()
    run_ingest(a.sources, a.index, a.embedder)
