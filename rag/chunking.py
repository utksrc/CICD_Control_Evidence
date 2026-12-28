"""Stage 4 of the ingest path: turn records into searchable chunks.

Where it sits: Logical layer 3 (index). Most records here are short (one
ticket, one log line), so each record is one chunk. Long records (for
example a ticket with many comments) are split into overlapping windows so a
search hit points at the right part. Each chunk keeps its record's metadata
(app for entitlements, source file and timestamp for citations, join keys for
the reranker).
"""
from __future__ import annotations

import re

MAX_CHARS = 500
OVERLAP_SENTENCES = 1


def _split_sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if s]


def chunk_record(r) -> list[dict]:
    meta = {
        "record_id": r.record_id, "app": r.app, "kind": r.kind, "source": r.source,
        "source_file": r.source_file, "timestamp": r.timestamp,
        # join keys as plain strings, used for exact-match boosts in reranking
        "ids": sorted({str(v).lower() for v in r.keys.values() if v}),
    }
    if len(r.text) <= MAX_CHARS:
        return [{**meta, "chunk_id": f"{r.record_id}#0", "text": r.text}]
    chunks, window = [], []
    for sent in _split_sentences(r.text):
        if window and sum(len(s) for s in window) + len(sent) > MAX_CHARS:
            chunks.append(" ".join(window))
            window = window[-OVERLAP_SENTENCES:]
        window.append(sent)
    if window:
        chunks.append(" ".join(window))
    return [{**meta, "chunk_id": f"{r.record_id}#{i}", "text": t} for i, t in enumerate(chunks)]


def chunk_records(records) -> list[dict]:
    out = []
    for r in records:
        out.extend(chunk_record(r))
    return out
