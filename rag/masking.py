"""Stage 2 of the ingest path: mask secrets and customer data before anything is indexed.

Where it sits: Logical layer 2 (ingestion & classification). Runs on every
record, on both the searchable text and the structured data, so a secret never
reaches the vector index, the evidence graph, the LLM or the screen.

The patterns are deliberately simple for the demo. A real deployment would add
the bank's own secret scanners and data-loss-prevention rules.
"""
from __future__ import annotations

import re

PATTERNS = [
    # name, regex, replacement
    ("password", re.compile(r"(?i)(password|passwd|pwd)\s*[=:]\s*\S+"), r"\1=[MASKED:password]"),
    ("aws_secret", re.compile(r"(?i)(aws_secret_access_key)\s*[=:]\s*\S+"), r"\1=[MASKED:secret]"),
    ("aws_key_id", re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[MASKED:access_key]"),
    ("token", re.compile(r"\b(ghp|glpat|xox[bp])[-_][A-Za-z0-9_-]{10,}\b"), "[MASKED:token]"),
    ("bearer", re.compile(r"(?i)bearer\s+[A-Za-z0-9._-]{16,}"), "Bearer [MASKED:token]"),
    ("card_number", re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[MASKED:card]"),
]


def mask_text(text: str) -> tuple[str, list[str]]:
    """Return the masked text and the names of the patterns that fired."""
    hits = []
    for name, rx, repl in PATTERNS:
        text, n = rx.subn(repl, text)
        if n:
            hits.append(name)
    return text, hits


def mask_value(value):
    """Mask every string inside a nested dict / list structure."""
    if isinstance(value, str):
        return mask_text(value)[0]
    if isinstance(value, list):
        return [mask_value(v) for v in value]
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if _SECRET_KEY.search(k) and isinstance(v, str):
                out[k] = "[MASKED:secret]"          # e.g. a parsed log field AWS_SECRET_ACCESS_KEY=...
            else:
                out[k] = v if k in _SAFE_KEYS else mask_value(v)
        return out
    return value


_SECRET_KEY = re.compile(r"(?i)(secret|password|passwd|token|api_?key|access_key)")


# Keys that hold identifiers which look like long numbers or hashes but are not secrets.
_SAFE_KEYS = {"sha", "merge_commit_sha", "commit_sha", "digest", "artifact", "timestamp"}


def mask_records(records) -> dict:
    """Mask records in place. Returns a count of masked items per pattern (for the ingest report)."""
    counts: dict[str, int] = {}
    for r in records:
        r.text, hits = mask_text(r.text)
        for h in hits:
            counts[h] = counts.get(h, 0) + 1
        r.data = mask_value(r.data)
    return counts
