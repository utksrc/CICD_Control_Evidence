"""Settings shared by the ingest and query paths.

Where it sits: used by every stage. Holds file paths, the control policy
constants the rules engine uses, and the application aliases the question
parser understands. Change values here, not inside the stage modules.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES_DIR = Path(os.environ.get("RAG_SOURCES_DIR", ROOT / "data" / "sources"))
INDEX_DIR = Path(os.environ.get("RAG_INDEX_DIR", ROOT / "data" / "index"))
USERS_FILE = ROOT / "config" / "users.json"
AUDIT_LOG = Path(os.environ.get("RAG_AUDIT_LOG", ROOT / "logs" / "audit_log.jsonl"))

# Which embedder to use: auto | minilm | tfidf | hashing  (see rag/embeddings.py)
EMBEDDER = os.environ.get("RAG_EMBEDDER", "auto")

# ---- Control policy (the rules engine reads these; the LLM never decides) ----
MIN_INDEPENDENT_APPROVALS = 1          # peer reviews from someone other than the author
EMERGENCY_RETRO_APPROVAL_HOURS = 72    # emergency change must be approved within 72h after deploy
SCAN_BLOCKING_SEVERITIES = ("critical", "high")

# ---- Applications in scope and the words people use for them ----
APPS = ["payments-api", "core-ledger", "mobile-banking"]
APP_ALIASES = {
    "payments-api": ["payments-api", "payments api", "payments", "payment"],
    "core-ledger": ["core-ledger", "core ledger", "core banking", "ledger", "core"],
    "mobile-banking": ["mobile-banking", "mobile banking", "mobile app", "mobile"],
}
REPO_TO_APP = {f"bank/{a}": a for a in APPS}

# ---- Retrieval knobs ----
TOP_K = 8            # chunks shown as supporting evidence
CANDIDATES = 40      # candidates pulled from each retriever before fusion
RRF_K = 60           # reciprocal rank fusion constant
