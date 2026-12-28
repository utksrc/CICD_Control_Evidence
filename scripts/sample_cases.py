"""Sample test questions with the result each one must produce.

Used by scripts/run_sample_questions.py (writes a results table) and by
tests/test_sample_questions.py (pytest). Each check gets the full query result.
"""

SEEDED = {"payments-api 4.3.0", "mobile-banking 2.8.1", "core-ledger 7.1.0", "core-ledger 7.1.1",
          "payments-api 4.3.1", "mobile-banking 2.9.0"}


def failing(r):
    return {f"{v['app']} {v['version']}" for v in r["verdicts"] if v["overall"] == "FAIL"}


def fails_of(r, dep):
    for v in r["verdicts"]:
        if f"{v['app']} {v['version']}" == dep:
            return {x["control"] for x in v["results"] if x["status"] == "FAIL"}
    return None


def listed(r):
    """Deployments the answer lists as exceptions (exceptions intent)."""
    return {d for d in SEEDED | {f"{v['app']} {v['version']}" for v in r["verdicts"]} if f"**{d}**" in r["answer"]}


CASES = [
    ("auditor", "Show the evidence chain for payments-api release 4.3.0",
     "FAIL: only peer review (self-approved PR)",
     lambda r: fails_of(r, "payments-api 4.3.0") == {"PEER_REVIEW"}),
    ("auditor", "Which production deployments in Q3 2026 failed a control?",
     "All 6 seeded exceptions, no clean deployment flagged",
     lambda r: failing(r) == SEEDED and len(r["verdicts"]) == 12),
    ("auditor", "Were any failed security scans overridden?",
     "core-ledger 7.1.0 scan overridden by erin.walsh",
     lambda r: "core-ledger 7.1.0" in listed(r) and "overridden by erin.walsh" in r["answer"]),
    ("auditor", "Is the deployment population complete? List any deploys with no pipeline record",
     "core-ledger 7.1.1 has no pipeline record; 2.8.1 and 7.1.1 have no ticket",
     lambda r: "No pipeline record: core-ledger 7.1.1" in r["answer"]
     and "No change ticket: mobile-banking 2.8.1" in r["answer"]),
    ("auditor", "Which emergency changes were approved late?",
     "payments-api 4.3.1 approved 169h after deploy",
     lambda r: "payments-api 4.3.1" in listed(r) and "169 hours" in r["answer"]),
    ("auditor", "Who approved change CHG0010110?",
     "mobile-banking 2.9.0, approved by its own requester dan.okafor",
     lambda r: fails_of(r, "mobile-banking 2.9.0") == {"SOD"} and "dan.okafor" in r["answer"]),
    ("auditor", "What branch protection settings applied to payments-api in August 2026?",
     "Required reviews lowered 1 → 0 on Aug 14, restored Aug 17",
     lambda r: "required_approving_reviews 1 → 0" in r["answer"] and "0 → 1" in r["answer"]),
    ("auditor", "evidence for release 4.2 of the payments app",
     "payments-api 4.2.0 and 4.2.1, both PASS",
     lambda r: {f"{v['app']} {v['version']}": v["overall"] for v in r["verdicts"]}
     == {"payments-api 4.2.0": "PASS", "payments-api 4.2.1": "PASS"}),
    ("auditor", "What happened with the overnight batch failure incident?",
     "Top source is the manual SSH deploy log line",
     lambda r: r["sources"] and r["sources"][0]["record_id"] == "deploylog:L17"),
    ("auditor", "Did payments-api 4.2.1 leak any passwords?",
     "Secret in the commit message is masked everywhere",
     lambda r: "Sup3rS3cret" not in str(r) and "MASKED:password" in str(r)),
    ("auditor", "Show evidence for payments-api release 9.9.9",
     "Says not found instead of guessing",
     lambda r: "Not found" in r["answer"] and not r["verdicts"]),
    ("release_mgr", "Which production deployments in Q3 2026 failed a control?",
     "Only payments + mobile exceptions (4 of 6); nothing from core-ledger",
     lambda r: failing(r) == {"payments-api 4.3.0", "mobile-banking 2.8.1", "payments-api 4.3.1",
                              "mobile-banking 2.9.0"} and "core-ledger" not in str(r["sources"])),
    ("release_mgr", "Show the evidence chain for core-ledger release 7.1.1",
     "Access denied message, no core-ledger evidence",
     lambda r: "don't have access" in r["answer"] and not r["verdicts"] and "core-ledger 7.1.1" not in str(r["sources"])),
    ("core_lead", "Is the deployment population complete?",
     "4 core-ledger deploys; 7.1.1 has no pipeline record",
     lambda r: "has 4 deployments" in r["answer"] and "core-ledger 7.1.1" in r["answer"]),
]
