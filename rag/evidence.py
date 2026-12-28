"""Query path, step 3: evidence chain lookup from the evidence graph.

Where it sits: Logical layer 4 (retrieval: graph lookup). Given a deployment,
follow the links written by rag/linking.py to collect every record in its
chain: deploy log line -> pipeline run -> commit -> pull request and reviews ->
tests -> security scans -> artifact -> change ticket, plus the branch
protection settings that applied at deploy time. No search, no model: exact joins.

Also answers two population questions auditors ask:
  completeness()  every production deploy reconciled against pipeline runs and tickets
  config_state()  branch protection settings and their change history for a period
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from . import settings


class EvidenceStore:
    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path or settings.INDEX_DIR / "evidence.db")
        self.con = sqlite3.connect(self.db_path, check_same_thread=False)
        self.con.row_factory = sqlite3.Row

    # ------------------------------------------------------------ records
    def record(self, record_id: str) -> dict | None:
        row = self.con.execute("SELECT * FROM records WHERE record_id=?", (record_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["data"] = json.loads(d.pop("data_json"))
        return d

    def records_of_kind(self, kind: str, apps: list[str]) -> list[dict]:
        q = f"SELECT record_id FROM records WHERE kind=? AND app IN ({','.join('?' * len(apps))}) ORDER BY timestamp"
        return [self.record(r["record_id"]) for r in self.con.execute(q, (kind, *apps))]

    # ------------------------------------------------------------ deployments
    def list_deployments(self, apps: list[str], period=None, versions=None, tickets=None) -> list[dict]:
        """Deployments the user may see, optionally narrowed by period, release version or ticket."""
        if not apps:
            return []
        q = f"SELECT * FROM deployments WHERE app IN ({','.join('?' * len(apps))})"
        rows = [dict(r) for r in self.con.execute(q + " ORDER BY deployed_at", apps)]
        if period:
            rows = [r for r in rows if period[0] <= r["deployed_at"][:10] <= period[1]]
        if versions:
            # "4.3" matches 4.3.0 and 4.3.1; "4.3.0" matches only itself
            rows = [r for r in rows if any(r["version"] == v or r["version"].startswith(v + ".") for v in versions)]
        if tickets:
            rows = [r for r in rows if r["ticket_id"] in tickets]
        return rows

    def chain(self, deploy_id: str) -> dict:
        """Collect every record linked to one deployment, grouped by link type."""
        dep = dict(self.con.execute("SELECT * FROM deployments WHERE deploy_id=?", (deploy_id,)).fetchone())
        chain = {"deployment": dep, "links": {}}

        def add(rel, rid):
            chain["links"].setdefault(rel, []).append(self.record(rid))

        for e in self.con.execute("SELECT dst, relation FROM edges WHERE src=?", (deploy_id,)):
            add(e["relation"].replace("_by_version", ""), e["dst"])
            if e["relation"] == "change_ticket_by_version":
                chain["ticket_linked_by_version_only"] = True
        # second hop: pipeline run -> commit, pull request, tests, scans
        for run in chain["links"].get("pipeline_run", []):
            for e in self.con.execute("SELECT dst, relation FROM edges WHERE src=?", (run["record_id"],)):
                add(e["relation"], e["dst"])
        chain["branch_protection"] = self.protection_at(dep["app"], dep["deployed_at"])
        return chain

    # ------------------------------------------------------------ configuration evidence
    def protection_at(self, app: str, when: str) -> dict:
        """Branch protection settings as they stood at a moment, rebuilt from current state + history."""
        repo = f"bank/{app}"
        cur = self.record(f"branch_protection:{repo}:current")
        if not cur:
            return {}
        state = dict(cur["data"])
        changes = self.records_of_kind("branch_protection_change", [app])
        # walk back from "now": undo every change made after `when`
        for ch in sorted(changes, key=lambda c: c["timestamp"], reverse=True):
            if ch["timestamp"] > when:
                state[ch["data"]["setting"]] = ch["data"]["old"]
        applied = [c["record_id"] for c in changes if c["timestamp"] <= when]
        return {"settings": state, "source_record": cur["record_id"], "changes_before": applied}

    def config_state(self, apps: list[str], period=None) -> list[dict]:
        out = []
        for app in apps:
            changes = self.records_of_kind("branch_protection_change", [app])
            if period:
                changes = [c for c in changes if period[0] <= c["timestamp"][:10] <= period[1]]
            start = (period[0] + "T00:00:00Z") if period else "0000"
            out.append({"app": app, "at_period_start": self.protection_at(app, start),
                        "changes": changes, "current": self.record(f"branch_protection:bank/{app}:current")})
        return out

    # ------------------------------------------------------------ population completeness
    def completeness(self, apps: list[str], period=None) -> dict:
        """Reconcile production deploy events with pipeline runs and change tickets."""
        deps = self.list_deployments(apps, period)
        rows = []
        for d in deps:
            run_ok = bool(d["run_id"]) and self.record(f"pipeline:{d['run_id']}") is not None
            rows.append({**d, "has_pipeline_run": run_ok, "has_ticket": bool(d["ticket_id"]),
                         "log_record": self._deploy_log_record(d["deploy_id"])})
        # pipeline runs that deployed to prod but have no matching production deploy event
        orphan_runs = []
        for run in self.records_of_kind("pipeline_run", apps):
            deployed = any(s["name"] == "deploy_prod" and s["status"] == "passed" for s in run["data"]["stages"])
            if deployed and not any(d["run_id"] == run["data"]["run_id"] for d in deps):
                if not period or period[0] <= run["timestamp"][:10] <= period[1]:
                    orphan_runs.append(run["record_id"])
        return {"deployments": rows, "orphan_pipeline_runs": orphan_runs}

    def _deploy_log_record(self, deploy_id: str) -> str | None:
        row = self.con.execute("SELECT dst FROM edges WHERE src=? AND relation='deploy_log'", (deploy_id,)).fetchone()
        return row["dst"] if row else None
