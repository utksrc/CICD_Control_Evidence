"""Audit trail of every question, the records retrieved and the answer given.

Where it sits: Logical layer 7 (governance & observability) and the NFR
"Auditability". One JSON line per event in logs/audit_log.jsonl.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from . import settings


def log_event(event: str, user: str, **fields) -> None:
    settings.AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
    entry = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "event": event, "user": user, **fields}
    with open(settings.AUDIT_LOG, "a") as f:
        f.write(json.dumps(entry) + "\n")
