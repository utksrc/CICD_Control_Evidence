"""Stage 1 of the ingest path: read each source file into normalized records.

Where it sits: Logical layer 1 (evidence sources) -> layer 2 (ingestion).
In production these records would arrive by webhook or API from source control,
CI/CD, the scanners, the artifact repository and the ITSM tool. In this demo
they are read from files in data/sources/, one file per source system.

Every record gets:
  - record_id   a stable id used for citations (e.g. "itsm:CHG0010105")
  - source_file the file it came from (shown in citations)
  - app         the application it belongs to (used for entitlements)
  - timestamp   when the event happened (shown in citations)
  - keys        the join keys used to link records: commit, pr, run, ticket, version
  - text        a readable sentence version of the record (what gets searched)
  - data        the original structured record (what the rules engine reads)
"""
from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import settings


@dataclass
class Record:
    record_id: str
    source: str
    source_file: str
    kind: str
    app: str | None
    timestamp: str
    text: str
    data: dict
    keys: dict = field(default_factory=dict)


def _load_json(path: Path):
    return json.loads(path.read_text())


def _app_from_repo(repo: str) -> str | None:
    return settings.REPO_TO_APP.get(repo)


# ---------------------------------------------------------------- source control
def load_commits(d: Path) -> list[Record]:
    f = "source_control__commits.json"
    out = []
    for c in _load_json(d / f):
        app = _app_from_repo(c["repository"])
        pr = c.get("pull_request")
        text = (f"Commit {c['sha'][:12]} in {c['repository']} on branch {c['branch']} by {c['author']} "
                f"at {c['authored_at']}: {c['message']}. "
                + (f"Merged through pull request #{pr}." if pr else "Not linked to any pull request."))
        out.append(Record(f"commit:{c['sha'][:12]}", "source_control", f, "commit", app, c["authored_at"],
                          text, c, {"commit": c["sha"], "pr": pr}))
    return out


def load_pull_requests(d: Path) -> list[Record]:
    f = "source_control__pull_requests.json"
    out = []
    for p in _load_json(d / f):
        app = _app_from_repo(p["repository"])
        reviews = "; ".join(f"{r['reviewer']} {r['state']} at {r['submitted_at']}" for r in p["reviews"]) or "none"
        text = (f"Pull request #{p['number']} '{p['title']}' in {p['repository']} authored by {p['author']}, "
                f"merged by {p['merged_by']} at {p['merged_at']} into {p['base']} as commit "
                f"{p['merge_commit_sha'][:12]}. Reviews: {reviews}. Description: {p['body']}")
        out.append(Record(f"pr:{p['repository']}#{p['number']}", "source_control", f, "pull_request", app,
                          p["merged_at"], text, p, {"commit": p["merge_commit_sha"], "pr": p["number"]}))
    return out


def load_branch_protection(d: Path) -> list[Record]:
    f = "source_control__branch_protection.json"
    doc = _load_json(d / f)
    out = []
    for cur in doc["current"]:
        app = _app_from_repo(cur["repository"])
        text = (f"Branch protection for {cur['repository']} branch {cur['branch']} as exported at "
                f"{doc['exported_at']}: required approving reviews {cur['required_approving_reviews']}, "
                f"allow self approval {cur['allow_self_approval']}, code owner review "
                f"{cur['require_code_owner_review']}, enforce for admins {cur['enforce_admins']}, "
                f"required status checks {', '.join(cur['required_status_checks'])}.")
        out.append(Record(f"branch_protection:{cur['repository']}:current", "source_control", f,
                          "branch_protection", app, doc["exported_at"], text, cur, {}))
    for i, hst in enumerate(doc["history"]):
        app = _app_from_repo(hst["repository"])
        text = (f"Branch protection change on {hst['repository']} {hst['branch']} at {hst['changed_at']} by "
                f"{hst['changed_by']}: {hst['setting']} changed from {hst['old']} to {hst['new']}. "
                f"Reason: {hst['reason']}.")
        out.append(Record(f"branch_protection:{hst['repository']}:change{i + 1}", "source_control", f,
                          "branch_protection_change", app, hst["changed_at"], text, hst, {}))
    return out


# ---------------------------------------------------------------- CI/CD
def load_pipeline_runs(d: Path) -> list[Record]:
    f = "cicd__pipeline_runs.json"
    out = []
    for r in _load_json(d / f):
        app = _app_from_repo(r["repository"])
        stages = ", ".join(f"{s['name']} {s['status']}" for s in r["stages"])
        ov = "; ".join(f"gate {o['gate']} overridden by {o['by']} at {o['at']} ({o['reason']})"
                       for o in r["overrides"]) or "no overrides"
        text = (f"Pipeline run {r['run_id']} ({r['pipeline']}) for commit {r['commit_sha'][:12]} triggered by "
                f"{r['triggered_by']} on {r['trigger']}, started {r['started_at']}, status {r['status']}, "
                f"artifact version {r['artifact_version']}. Stages: {stages}. Overrides: {ov}.")
        out.append(Record(f"pipeline:{r['run_id']}", "cicd", f, "pipeline_run", app, r["started_at"], text, r,
                          {"commit": r["commit_sha"], "run": r["run_id"], "version": r["artifact_version"]}))
    return out


def load_test_results(d: Path) -> list[Record]:
    f = "test_runner__test_results.csv"
    out = []
    with open(d / f, newline="") as fh:
        for row in csv.DictReader(fh):
            for k in ("total", "passed", "failed", "skipped"):
                row[k] = int(row[k])
            text = (f"Test results for pipeline run {row['run_id']} ({row['app']}, suite {row['suite']}): "
                    f"{row['passed']} passed, {row['failed']} failed, {row['skipped']} skipped of "
                    f"{row['total']}; status {row['status']} at {row['finished_at']}.")
            out.append(Record(f"tests:{row['run_id']}", "test_runner", f, "test_result", row["app"],
                              row["finished_at"], text, row, {"run": row["run_id"]}))
    return out


def load_scans(d: Path) -> list[Record]:
    f = "security_scanner__scan_results.json"
    out = []
    for s in _load_json(d / f):
        fnd = s["findings"]
        ov = s.get("override")
        text = (f"Security scan {s['scan_id']} ({s['tool']}) for pipeline run {s['run_id']} ({s['app']}) at "
                f"{s['finished_at']}: {fnd['critical']} critical, {fnd['high']} high, {fnd['medium']} medium, "
                f"{fnd['low']} low findings. Policy: {s['policy']}. Status {s['status']}. {s.get('detail') or ''} "
                + (f"Failure overridden by {ov['by']} at {ov['at']}: {ov['reason']}." if ov else ""))
        out.append(Record(f"scan:{s['scan_id']}", "security_scanner", f, "scan_result", s["app"],
                          s["finished_at"], text.strip(), s, {"run": s["run_id"]}))
    return out


def load_artifacts(d: Path) -> list[Record]:
    f = "artifact_repo__artifacts.json"
    out = []
    for a in _load_json(d / f):
        text = (f"Artifact {a['artifact']} version {a['version']} digest {a['digest'][:19]}… published to "
                f"{a['repository']} at {a['published_at']}, built by pipeline run {a['built_by_run']} from "
                f"commit {a['commit_sha'][:12]}.")
        out.append(Record(f"artifact:{a['artifact']}@{a['version']}", "artifact_repo", f, "artifact",
                          a["artifact"], a["published_at"], text, a,
                          {"commit": a["commit_sha"], "run": a["built_by_run"], "version": a["version"],
                           "digest": a["digest"]}))
    return out


# ---------------------------------------------------------------- ITSM
def load_change_tickets(d: Path) -> list[Record]:
    f = "itsm__change_tickets.json"
    out = []
    for t in _load_json(d / f):
        appr = "; ".join(f"{a['decision']} by {a['approver']} ({a['role']}) at {a['at']}" for a in t["approvals"])
        com = " ".join(f"[{c['at']} {c['by']}] {c['text']}" for c in t["comments"])
        text = (f"Change ticket {t['ticket_id']} ({t['type']} change) for {t['application']} release "
                f"{t['release_version']}: {t['summary']}. Requested by {t['requested_by']} at "
                f"{t['requested_at']}. Approvals: {appr}. Planned window {t['planned_start']} to "
                f"{t['planned_end']}. Implemented {t['implemented_at']}, status {t['status']}. Comments: {com}")
        out.append(Record(f"itsm:{t['ticket_id']}", "itsm", f, "change_ticket", t["application"],
                          t["requested_at"], text, t,
                          {"ticket": t["ticket_id"], "version": t["release_version"]}))
    return out


# ---------------------------------------------------------------- production
_KV = re.compile(r'(\w+)=("[^"]*"|\S+)')


def parse_log_line(line: str) -> dict:
    parts = line.split(None, 2)
    rec = {"timestamp": parts[0], "level": parts[1], "raw": line}
    rest = parts[2] if len(parts) > 2 else ""
    rec["event"] = rest.split(" ", 1)[0]
    for k, v in _KV.findall(rest):
        rec[k] = v.strip('"')
    return rec


def _app_from_host(host: str | None) -> str | None:
    """Map a production host name to its application (e.g. prod-ledger-02 -> core-ledger)."""
    if not host:
        return None
    for app in settings.APPS:
        if app.split("-")[-1] in host or app.split("-")[0] in host:
            return app
    return None


def load_deploy_log(d: Path) -> list[Record]:
    f = "prod__deployment.log"
    out = []
    for n, line in enumerate((d / f).read_text().splitlines(), start=1):
        if not line.strip():
            continue
        e = parse_log_line(line)
        keys = {}
        if e.get("event") == "deploy":
            run = None if e.get("pipeline_run") in (None, "-") else e["pipeline_run"]
            tkt = None if e.get("change") in (None, "-") else e["change"]
            keys = {"run": run, "ticket": tkt, "version": e.get("version"), "digest": e.get("artifact")}
        app = e.get("app") or _app_from_host(e.get("host"))
        out.append(Record(f"deploylog:L{n}", "production", f, "deploy_log", app, e["timestamp"],
                          line, e, keys))
    return out


LOADERS = [load_commits, load_pull_requests, load_branch_protection, load_pipeline_runs, load_test_results,
           load_scans, load_artifacts, load_change_tickets, load_deploy_log]


def load_all(sources_dir: Path | None = None) -> list[Record]:
    d = Path(sources_dir or settings.SOURCES_DIR)
    records: list[Record] = []
    for loader in LOADERS:
        records.extend(loader(d))
    return records
