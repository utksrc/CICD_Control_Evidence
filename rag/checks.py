"""Query path, step 4: deterministic control checks (the rules engine).

Where it sits: Logical layer 5 (generation: rules engine). This is the part
that DECIDES pass or fail. It reads only the structured evidence chain from
rag/evidence.py. The LLM (or template) in rag/answer.py only explains these
results and cites the records; it can never change them.

Controls tested for each production deployment:
  PIPELINE       shipped by the approved pipeline, with an artifact that pipeline built
  PEER_REVIEW    pull request approved by someone other than the author
  TESTS          automated tests passed in that pipeline run
  SECURITY_SCAN  scans passed, with no failed scan overridden
  CHANGE_TICKET  approved change ticket (before deploy; emergency within 72h after)
  SOD            segregation of duties on the change ticket
A missing piece of evidence is a FAIL: an auditor cannot accept evidence that is not there.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime

from . import settings

CONTROLS = {
    "PIPELINE": "Deployed only through the approved CI/CD pipeline",
    "PEER_REVIEW": "Independent peer review before merge",
    "TESTS": "Automated tests passed",
    "SECURITY_SCAN": "Security scans passed, none overridden",
    "CHANGE_TICKET": "Approved change ticket",
    "SOD": "Segregation of duties",
}


@dataclass
class CheckResult:
    control: str
    status: str          # PASS | FAIL
    reason: str
    evidence: list[str] = field(default_factory=list)   # record_ids that support the result

    def to_dict(self):
        return {**asdict(self), "control_name": CONTROLS[self.control]}


def _t(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")


def _one(chain, rel):
    items = chain["links"].get(rel) or []
    return items[0] if items else None


# ------------------------------------------------------------------ individual checks
def check_pipeline(chain) -> CheckResult:
    dep = chain["deployment"]
    log = _one(chain, "deploy_log")
    run = _one(chain, "pipeline_run")
    art = _one(chain, "artifact")
    ev = [r["record_id"] for r in (log, run, art) if r]
    if dep["method"] != "pipeline" or not run:
        return CheckResult("PIPELINE", "FAIL",
                           f"Deployed by {dep['actor']} using method '{dep['method']}' with no pipeline run "
                           f"on record.", ev)
    if not art:
        return CheckResult("PIPELINE", "FAIL", "Deployed artifact digest is not in the artifact repository.", ev)
    if art["data"]["built_by_run"] != run["data"]["run_id"]:
        return CheckResult("PIPELINE", "FAIL", "Deployed artifact was built by a different pipeline run.", ev)
    return CheckResult("PIPELINE", "PASS",
                       f"Pipeline run {run['data']['run_id']} built and deployed artifact {art['data']['version']} "
                       f"(digest matches the artifact repository).", ev)


def check_peer_review(chain) -> CheckResult:
    pr = _one(chain, "pull_request")
    if not pr:
        commit = _one(chain, "commit")
        ev = [commit["record_id"]] if commit else []
        return CheckResult("PEER_REVIEW", "FAIL", "No pull request or review found for the deployed code.", ev)
    p = pr["data"]
    approvals = [r for r in p["reviews"] if r["state"] == "APPROVED"]
    independent = [r for r in approvals if r["reviewer"] != p["author"]]
    ev = [pr["record_id"]]
    if len(independent) < settings.MIN_INDEPENDENT_APPROVALS:
        who = ", ".join(r["reviewer"] for r in approvals) or "nobody"
        cfg = chain.get("branch_protection", {})
        ev += cfg.get("changes_before", [])[-2:]
        return CheckResult("PEER_REVIEW", "FAIL",
                           f"PR #{p['number']} by {p['author']} was approved only by {who} (self-approval). "
                           f"Branch protection when this release shipped: required reviews "
                           f"{cfg.get('settings', {}).get('required_approving_reviews')}, self-approval allowed "
                           f"{cfg.get('settings', {}).get('allow_self_approval')}.", ev)
    return CheckResult("PEER_REVIEW", "PASS",
                       f"PR #{p['number']} by {p['author']} approved by "
                       f"{', '.join(r['reviewer'] for r in independent)}.", ev)


def check_tests(chain) -> CheckResult:
    tests = chain["links"].get("tests") or []
    if not tests:
        return CheckResult("TESTS", "FAIL", "No automated test results found for this deployment.", [])
    bad = [t for t in tests if t["data"]["status"] != "passed" or int(t["data"]["failed"]) > 0]
    ev = [t["record_id"] for t in tests]
    if bad:
        return CheckResult("TESTS", "FAIL", f"{len(bad)} test run(s) failed.", ev)
    t = tests[0]["data"]
    return CheckResult("TESTS", "PASS", f"{t['passed']} of {t['total']} tests passed, 0 failed.", ev)


def check_scans(chain) -> CheckResult:
    scans = chain["links"].get("scan") or []
    if not scans:
        return CheckResult("SECURITY_SCAN", "FAIL", "No security scan results found for this deployment.", [])
    ev = [s["record_id"] for s in scans]
    failed = [s["data"] for s in scans if s["data"]["status"] != "passed"
              or any(s["data"]["findings"].get(sev, 0) for sev in settings.SCAN_BLOCKING_SEVERITIES)]
    if failed:
        f = failed[0]
        ov = f.get("override")
        how = (f"overridden by {ov['by']} at {ov['at']} ('{ov['reason']}')" if ov
               else "and the deployment went ahead anyway")
        return CheckResult("SECURITY_SCAN", "FAIL",
                           f"{f['tool']} scan {f['scan_id']} failed ({f['findings']['critical']} critical, "
                           f"{f['findings']['high']} high) {how}.", ev)
    return CheckResult("SECURITY_SCAN", "PASS", f"{len(scans)} scans passed with no critical or high findings.", ev)


def check_change_ticket(chain) -> CheckResult:
    dep = chain["deployment"]
    tkt = _one(chain, "change_ticket")
    if not tkt:
        return CheckResult("CHANGE_TICKET", "FAIL", "No change ticket found for this deployment.",
                           [r["record_id"] for r in chain["links"].get("deploy_log", [])])
    t = tkt["data"]
    ev = [tkt["record_id"]]
    approvals = [a for a in t["approvals"] if a["decision"] == "approved"]
    if not approvals:
        return CheckResult("CHANGE_TICKET", "FAIL", f"Ticket {t['ticket_id']} was never approved.", ev)
    first = min(approvals, key=lambda a: a["at"])
    deployed, approved = _t(dep["deployed_at"]), _t(first["at"])
    note = " (linked by app and version only; the deploy did not quote the ticket)" \
        if chain.get("ticket_linked_by_version_only") else ""
    if t["type"] == "emergency":
        hours = (approved - deployed).total_seconds() / 3600
        if hours > settings.EMERGENCY_RETRO_APPROVAL_HOURS:
            return CheckResult("CHANGE_TICKET", "FAIL",
                               f"Emergency ticket {t['ticket_id']} approved {hours:.0f} hours after deployment "
                               f"(policy: within {settings.EMERGENCY_RETRO_APPROVAL_HOURS} hours).{note}", ev)
        return CheckResult("CHANGE_TICKET", "PASS",
                           f"Emergency ticket {t['ticket_id']} approved within policy ({hours:.0f}h).{note}", ev)
    if approved > deployed:
        return CheckResult("CHANGE_TICKET", "FAIL",
                           f"Ticket {t['ticket_id']} approved after deployment ({first['at']}).{note}", ev)
    return CheckResult("CHANGE_TICKET", "PASS",
                       f"Ticket {t['ticket_id']} approved by {first['approver']} at {first['at']}, before "
                       f"deployment.{note}", ev)


def check_sod(chain) -> CheckResult:
    tkt = _one(chain, "change_ticket")
    commit = _one(chain, "commit")
    if not tkt:
        return CheckResult("SOD", "FAIL", "Cannot confirm segregation of duties: no change ticket.", [])
    t = tkt["data"]
    ev = [tkt["record_id"]] + ([commit["record_id"]] if commit else [])
    author = commit["data"]["author"] if commit else None
    for a in t["approvals"]:
        if a["approver"] == t["requested_by"]:
            return CheckResult("SOD", "FAIL",
                               f"Ticket {t['ticket_id']} was approved by its own requester ({a['approver']}).", ev)
        if author and a["approver"] == author:
            return CheckResult("SOD", "FAIL", f"Ticket approved by the code author ({author}).", ev)
    return CheckResult("SOD", "PASS",
                       f"Requester {t['requested_by']}, approver "
                       f"{', '.join(a['approver'] for a in t['approvals'])} and code author {author} are different "
                       f"people.", ev)


ALL_CHECKS = [check_pipeline, check_peer_review, check_tests, check_scans, check_change_ticket, check_sod]


def run_checks(chain) -> dict:
    """Run every control on one deployment's evidence chain."""
    results = [c(chain) for c in ALL_CHECKS]
    dep = chain["deployment"]
    # A "not found" result still cites something: the deploy log line it was checked against.
    log_ids = [r["record_id"] for r in chain["links"].get("deploy_log", [])]
    for r in results:
        if not r.evidence:
            r.evidence = log_ids
    return {
        "deploy_id": dep["deploy_id"], "app": dep["app"], "version": dep["version"],
        "deployed_at": dep["deployed_at"],
        "overall": "PASS" if all(r.status == "PASS" for r in results) else "FAIL",
        "results": [r.to_dict() for r in results],
    }
