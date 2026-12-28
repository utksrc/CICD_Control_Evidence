"""Stage 3 of the ingest path: link records into an evidence graph (SQLite).

Where it sits: Logical layer 2 (linking) -> layer 3 (index: the evidence graph).
The vector index finds text; this graph answers "which commit, review, build,
scans and ticket belong to this deployment?" exactly, with no guessing.

Join keys used (the same keys an auditor would follow by hand):
  deployment --pipeline_run--> pipeline run --commit_sha--> commit --pr--> pull request
  pipeline run --run_id--> test results, security scans
  deployment --artifact digest--> artifact (built_by_run, commit)
  deployment --change id--> change ticket   (fallback: app + release version, marked "by_version")

Tables:
  records(record_id, kind, app, timestamp, source_file, text, data_json)
  deployments(deploy_id, app, version, deployed_at, method, actor, run_id, ticket_id, digest)
  edges(src, dst, relation)
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE records (record_id TEXT PRIMARY KEY, kind TEXT, app TEXT, timestamp TEXT,
                      source_file TEXT, text TEXT, data_json TEXT);
CREATE TABLE deployments (deploy_id TEXT PRIMARY KEY, app TEXT, version TEXT, deployed_at TEXT,
                          method TEXT, actor TEXT, run_id TEXT, ticket_id TEXT, digest TEXT);
CREATE TABLE edges (src TEXT, dst TEXT, relation TEXT);
CREATE INDEX edges_src ON edges(src);
"""


def build_graph(records, db_path: Path) -> dict:
    """Write records, deployments and their links to SQLite. Returns simple counts."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)

    con.executemany("INSERT INTO records VALUES (?,?,?,?,?,?,?)",
                    [(r.record_id, r.kind, r.app, r.timestamp, r.source_file, r.text, json.dumps(r.data))
                     for r in records])

    # Lookup tables keyed by each join key.
    by_kind: dict[str, list] = {}
    for r in records:
        by_kind.setdefault(r.kind, []).append(r)
    run_idx = {r.keys["run"]: r for r in by_kind.get("pipeline_run", [])}
    commit_idx = {r.keys["commit"]: r for r in by_kind.get("commit", [])}
    pr_idx = {r.keys["commit"]: r for r in by_kind.get("pull_request", [])}
    artifact_by_digest = {r.keys["digest"]: r for r in by_kind.get("artifact", [])}
    ticket_by_id = {r.keys["ticket"]: r for r in by_kind.get("change_ticket", [])}
    ticket_by_version = {(r.app, r.keys["version"]): r for r in by_kind.get("change_ticket", [])}

    edges = []
    deployments = []
    for r in by_kind.get("deploy_log", []):
        if r.data.get("event") != "deploy":
            continue
        d = r.data
        dep_id = f"deploy:{r.app}@{d['version']}"
        ticket = ticket_by_id.get(r.keys.get("ticket")) if r.keys.get("ticket") else None
        relation = "change_ticket"
        if ticket is None:
            # Fallback join: a ticket that names the same app and release version.
            ticket = ticket_by_version.get((r.app, d["version"]))
            relation = "change_ticket_by_version"
        deployments.append((dep_id, r.app, d["version"], r.timestamp, d.get("method"), d.get("actor"),
                            r.keys.get("run"), ticket.keys["ticket"] if ticket else None, d.get("artifact")))
        edges.append((dep_id, r.record_id, "deploy_log"))
        if r.keys.get("run") in run_idx:
            edges.append((dep_id, run_idx[r.keys["run"]].record_id, "pipeline_run"))
        if d.get("artifact") in artifact_by_digest:
            edges.append((dep_id, artifact_by_digest[d["artifact"]].record_id, "artifact"))
        if ticket:
            edges.append((dep_id, ticket.record_id, relation))

    for run in by_kind.get("pipeline_run", []):
        c = commit_idx.get(run.keys["commit"])
        if c:
            edges.append((run.record_id, c.record_id, "commit"))
        p = pr_idx.get(run.keys["commit"])
        if p:
            edges.append((run.record_id, p.record_id, "pull_request"))
    for kind, rel in (("test_result", "tests"), ("scan_result", "scan")):
        for t in by_kind.get(kind, []):
            if t.keys["run"] in run_idx:
                edges.append((run_idx[t.keys["run"]].record_id, t.record_id, rel))
    for a in by_kind.get("artifact", []):
        if a.keys["run"] in run_idx:
            edges.append((a.record_id, run_idx[a.keys["run"]].record_id, "built_by"))

    con.executemany("INSERT INTO deployments VALUES (?,?,?,?,?,?,?,?,?)", deployments)
    con.executemany("INSERT INTO edges VALUES (?,?,?)", edges)
    con.commit()
    con.close()
    return {"records": len(records), "deployments": len(deployments), "links": len(edges)}
