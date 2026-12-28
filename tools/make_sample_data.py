"""Generate the demo source files in data/sources/.

The files are written to look as if they were fetched from each real system
(source control, CI/CD, test runner, security scanner, artifact repository,
ITSM change tool, production deploy log, branch protection settings).

You do not need to run this: the generated files are already in data/sources/.
It is kept so you can see exactly which exceptions were seeded, and why.

Seeded exceptions (Q3 2026):
  payments-api   4.3.0  self-approved pull request (required approvals lowered to 0)
  mobile-banking 2.8.1  deployed with no change ticket
  core-ledger    7.1.0  failed security scan overridden by a developer
  core-ledger    7.1.1  manual hotfix over SSH, no pipeline run, no ticket
  payments-api   4.3.1  emergency change approved 7 days after deploy (policy 72h)
  mobile-banking 2.9.0  change ticket approved by its own requester (SoD)
All other deployments are clean.
"""
from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "data" / "sources"

REPOS = {"payments-api": "bank/payments-api", "core-ledger": "bank/core-ledger",
         "mobile-banking": "bank/mobile-banking"}
TEAM = {
    "payments-api": {"devs": ["alice.chen", "bob.kumar"], "reviewer": "carol.diaz"},
    "core-ledger": {"devs": ["erin.walsh", "frank.li"], "reviewer": "grace.park"},
    "mobile-banking": {"devs": ["ivy.nguyen", "omar.haddad"], "reviewer": "jack.rossi"},
}
CAB = "henry.adams"

# One row per production deployment in the audit period.
DEPLOYS = [
    dict(app="payments-api", ver="4.2.0", at="2026-07-08T14:02:11Z", flags=[]),
    dict(app="core-ledger", ver="7.0.0", at="2026-07-15T13:40:05Z", flags=[]),
    dict(app="mobile-banking", ver="2.8.0", at="2026-07-22T15:12:44Z", flags=[]),
    dict(app="payments-api", ver="4.2.1", at="2026-08-05T14:20:31Z", flags=[]),
    dict(app="payments-api", ver="4.3.0", at="2026-08-15T16:05:09Z", flags=["self_approved_pr"]),
    dict(app="mobile-banking", ver="2.8.1", at="2026-08-20T11:47:52Z", flags=["no_ticket"]),
    dict(app="core-ledger", ver="7.1.0", at="2026-08-27T14:31:18Z", flags=["scan_override"]),
    dict(app="core-ledger", ver="7.1.1", at="2026-08-29T02:14:37Z", flags=["manual_hotfix"]),
    dict(app="payments-api", ver="4.3.1", at="2026-09-03T22:10:02Z", flags=["emergency_late"]),
    dict(app="mobile-banking", ver="2.9.0", at="2026-09-10T15:03:26Z", flags=["sod_ticket"]),
    dict(app="core-ledger", ver="7.2.0", at="2026-09-17T13:55:40Z", flags=[]),
    dict(app="payments-api", ver="4.4.0", at="2026-09-24T14:44:13Z", flags=[]),
]


def ts(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")


def iso(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def h(*parts: str, n: int = 40) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:n]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    commits, prs, runs, tests, scans, artifacts, tickets, log = [], [], [], [], [], [], [], []
    pr_no = {"payments-api": 310, "core-ledger": 520, "mobile-banking": 140}
    run_no = 1100
    chg_no = 10100

    for i, d in enumerate(DEPLOYS):
        app, ver, dep_at, flags = d["app"], d["ver"], ts(d["at"]), d["flags"]
        team = TEAM[app]
        author = team["devs"][i % 2]
        reviewer = team["reviewer"]
        sha = h(app, ver, "commit")
        pr_no[app] += 1
        pr = pr_no[app]
        chg_no += 1
        ticket_id = f"CHG00{chg_no}"
        manual = "manual_hotfix" in flags
        emergency = "emergency_late" in flags

        # ---- source control: commit + pull request ------------------------
        authored = dep_at - timedelta(days=2, hours=3)
        if manual:
            authored = dep_at - timedelta(hours=1, minutes=20)
        msg = f"{'hotfix' if manual else 'feat'}: {app} release {ver}"
        if app == "payments-api" and ver == "4.2.1":
            # A secret pasted into a commit message: must be masked at ingest.
            msg += " (temp: db password=Sup3rS3cret!42 for staging, remove later)"
        commits.append({
            "sha": sha, "repository": REPOS[app], "branch": "main" if not manual else "hotfix/7.1.1",
            "author": author, "authored_at": iso(authored), "message": msg,
            "pull_request": None if manual else pr,
        })
        if not manual:
            created = authored + timedelta(minutes=30)
            merged = created + timedelta(hours=5)
            if "self_approved_pr" in flags:
                reviews = [{"reviewer": author, "state": "APPROVED", "submitted_at": iso(merged - timedelta(minutes=4))}]
            else:
                reviews = [{"reviewer": reviewer, "state": "APPROVED", "submitted_at": iso(merged - timedelta(minutes=40))}]
                if ver in ("7.1.0", "4.4.0"):
                    reviews.insert(0, {"reviewer": reviewer, "state": "CHANGES_REQUESTED",
                                       "submitted_at": iso(merged - timedelta(hours=3))})
            prs.append({
                "number": pr, "repository": REPOS[app], "title": f"Release {ver}",
                "author": author, "created_at": iso(created), "merged_at": iso(merged),
                "merged_by": author, "merge_commit_sha": sha, "base": "main",
                "body": f"Release {ver} for {app}. Change ticket: {'none' if 'no_ticket' in flags else ticket_id}",
                "reviews": reviews,
            })

        # ---- CI/CD pipeline run, tests, scans, artifact --------------------
        run_id = None
        digest = "sha256:" + h(app, ver, "artifact", n=64)
        if not manual:
            run_no += 1
            run_id = f"PL-{run_no}"
            started = dep_at - timedelta(minutes=48)
            scan_failed = "scan_override" in flags
            overrides = []
            if scan_failed:
                overrides.append({"gate": "security_scan", "by": author, "at": iso(started + timedelta(minutes=21)),
                                  "reason": "false positive, will fix in next sprint"})
            ticket_gate = "skipped" if "no_ticket" in flags else "passed"
            runs.append({
                "run_id": run_id, "pipeline": f"{app}-release", "repository": REPOS[app],
                "commit_sha": sha, "triggered_by": "svc-cicd", "trigger": "merge to main",
                "started_at": iso(started), "finished_at": iso(dep_at + timedelta(minutes=2)),
                "status": "success", "artifact_version": ver,
                "stages": [
                    {"name": "build", "status": "passed"},
                    {"name": "unit_and_integration_tests", "status": "passed"},
                    {"name": "security_scan", "status": "failed" if scan_failed else "passed"},
                    {"name": "change_ticket_gate", "status": ticket_gate},
                    {"name": "publish_artifact", "status": "passed"},
                    {"name": "deploy_prod", "status": "passed"},
                ],
                "overrides": overrides,
            })
            total = 1200 + i * 37
            tests.append({"run_id": run_id, "app": app, "suite": "unit+integration", "total": total,
                          "passed": total - 3, "failed": 0, "skipped": 3, "status": "passed",
                          "finished_at": iso(started + timedelta(minutes=18))})
            for tool in ("sast", "dependency"):
                crit = 1 if (scan_failed and tool == "dependency") else 0
                scans.append({
                    "scan_id": f"SC-{run_no}-{tool}", "run_id": run_id, "app": app, "tool": tool,
                    "finished_at": iso(started + timedelta(minutes=20)),
                    "findings": {"critical": crit, "high": 0 if not crit else 2, "medium": 3, "low": 7},
                    "policy": "block on any critical or high",
                    "status": "failed" if crit else "passed",
                    "detail": "CVE-2026-31337 in json-parser 2.4.1 (critical)" if crit else "",
                    "override": overrides[0] if crit else None,
                })
            artifacts.append({"artifact": app, "version": ver, "digest": digest, "repository": "releases",
                              "built_by_run": run_id, "commit_sha": sha,
                              "published_at": iso(dep_at - timedelta(minutes=6))})
        else:
            digest = "sha256:" + h(app, ver, "local-build", n=64)  # built on a laptop: not in repo

        # ---- ITSM change ticket --------------------------------------------
        if "no_ticket" not in flags and not manual:
            requester = "dan.okafor" if app != "core-ledger" else "maria.lopez"
            approver = CAB
            if "sod_ticket" in flags:
                approver = requester
            if emergency:
                approved_at = dep_at + timedelta(days=7, hours=1)
                ttype = "emergency"
            else:
                approved_at = dep_at - timedelta(days=1, hours=2)
                ttype = "standard"
            comments = [{"by": requester, "at": iso(dep_at - timedelta(days=1, hours=4)),
                         "text": f"Requesting approval to deploy {app} {ver}. Rollback: redeploy previous version."}]
            if emergency:
                comments.append({"by": requester, "at": iso(dep_at - timedelta(minutes=30)),
                                 "text": "Emergency: payment timeouts in production, INC0042551. Deploying fix now, "
                                         "retro CAB approval to follow. Affected test acct 4111111111111111."})
            tickets.append({
                "ticket_id": ticket_id, "type": ttype, "application": app, "release_version": ver,
                "summary": f"Deploy {app} {ver} to production", "requested_by": requester,
                "requested_at": iso(dep_at - timedelta(days=1, hours=5)),
                "approvals": [{"approver": approver, "role": "CAB", "decision": "approved", "at": iso(approved_at)}],
                "planned_start": iso(dep_at - timedelta(minutes=30)), "planned_end": iso(dep_at + timedelta(hours=2)),
                "status": "closed", "implemented_at": iso(dep_at), "comments": comments,
            })
            ticket_ref = ticket_id
        else:
            ticket_ref = "-"

        # ---- production deployment log -------------------------------------
        if manual:
            log.append(f"{iso(dep_at - timedelta(minutes=3))} WARN  ssh session opened host=prod-ledger-02 user=liam.brown")
            log.append(f"{iso(dep_at - timedelta(minutes=1))} DEBUG env dump AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY")
            log.append(f"{iso(dep_at)} INFO  deploy env=prod app={app} version={ver} artifact={digest} "
                       f"pipeline_run=- change=- actor=liam.brown method=manual-ssh result=success "
                       f'note="hotfix for INC0042117 overnight batch failure"')
        else:
            log.append(f"{iso(dep_at)} INFO  deploy env=prod app={app} version={ver} artifact={digest} "
                       f"pipeline_run={run_id} change={ticket_ref} actor=svc-cicd method=pipeline result=success")
        log.append(f"{iso(dep_at + timedelta(minutes=5))} INFO  healthcheck env=prod app={app} version={ver} status=healthy")

    # One pipeline run that built a release candidate but never deployed.
    runs.append({"run_id": "PL-1199", "pipeline": "payments-api-release", "repository": REPOS["payments-api"],
                 "commit_sha": h("payments-api", "4.4.1-rc", "commit"), "triggered_by": "svc-cicd",
                 "trigger": "merge to main", "started_at": "2026-09-29T10:00:00Z",
                 "finished_at": "2026-09-29T10:31:00Z", "status": "failed", "artifact_version": "4.4.1-rc1",
                 "stages": [{"name": "build", "status": "passed"},
                            {"name": "unit_and_integration_tests", "status": "failed"}], "overrides": []})
    tests.append({"run_id": "PL-1199", "app": "payments-api", "suite": "unit+integration", "total": 1650,
                  "passed": 1641, "failed": 9, "skipped": 0, "status": "failed", "finished_at": "2026-09-29T10:25:00Z"})

    # ---- branch protection settings + change history -----------------------
    protection = {
        "exported_at": "2026-10-01T00:00:00Z",
        "current": [
            {"repository": r, "branch": "main", "required_approving_reviews": 1, "dismiss_stale_reviews": True,
             "require_code_owner_review": True, "allow_self_approval": False, "required_status_checks":
                 ["build", "unit_and_integration_tests", "security_scan", "change_ticket_gate"],
             "enforce_admins": True, "allow_force_push": False}
            for r in REPOS.values()],
        "history": [
            {"repository": REPOS["payments-api"], "branch": "main", "changed_at": "2026-08-14T18:22:00Z",
             "changed_by": "repo-admin.sam", "setting": "required_approving_reviews", "old": 1, "new": 0,
             "reason": "unblock release while reviewer on leave"},
            {"repository": REPOS["payments-api"], "branch": "main", "changed_at": "2026-08-14T18:23:10Z",
             "changed_by": "repo-admin.sam", "setting": "allow_self_approval", "old": False, "new": True,
             "reason": "unblock release while reviewer on leave"},
            {"repository": REPOS["payments-api"], "branch": "main", "changed_at": "2026-08-17T09:05:00Z",
             "changed_by": "repo-admin.sam", "setting": "required_approving_reviews", "old": 0, "new": 1,
             "reason": "restore standard setting"},
            {"repository": REPOS["payments-api"], "branch": "main", "changed_at": "2026-08-17T09:05:40Z",
             "changed_by": "repo-admin.sam", "setting": "allow_self_approval", "old": True, "new": False,
             "reason": "restore standard setting"},
        ],
    }

    log.sort()
    write_json("source_control__commits.json", commits)
    write_json("source_control__pull_requests.json", prs)
    write_json("cicd__pipeline_runs.json", runs)
    with open(OUT / "test_runner__test_results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(tests[0].keys()))
        w.writeheader()
        w.writerows(tests)
    write_json("security_scanner__scan_results.json", scans)
    write_json("artifact_repo__artifacts.json", artifacts)
    write_json("itsm__change_tickets.json", tickets)
    (OUT / "prod__deployment.log").write_text("\n".join(log) + "\n")
    write_json("source_control__branch_protection.json", protection)
    print(f"wrote sample sources to {OUT}")


def write_json(name: str, data) -> None:
    (OUT / name).write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
