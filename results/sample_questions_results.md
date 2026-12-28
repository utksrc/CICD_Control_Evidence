| # | User | Question | Expected | Intent | Result |
|---|---|---|---|---|---|
| 1 | auditor | Show the evidence chain for payments-api release 4.3.0 | FAIL: only peer review (self-approved PR) | evidence | PASS |
| 2 | auditor | Which production deployments in Q3 2026 failed a control? | All 6 seeded exceptions, no clean deployment flagged | exceptions | PASS |
| 3 | auditor | Were any failed security scans overridden? | core-ledger 7.1.0 scan overridden by erin.walsh | exceptions | PASS |
| 4 | auditor | Is the deployment population complete? List any deploys with no pipeline record | core-ledger 7.1.1 has no pipeline record; 2.8.1 and 7.1.1 have no ticket | completeness | PASS |
| 5 | auditor | Which emergency changes were approved late? | payments-api 4.3.1 approved 169h after deploy | exceptions | PASS |
| 6 | auditor | Who approved change CHG0010110? | mobile-banking 2.9.0, approved by its own requester dan.okafor | evidence | PASS |
| 7 | auditor | What branch protection settings applied to payments-api in August 2026? | Required reviews lowered 1 → 0 on Aug 14, restored Aug 17 | config | PASS |
| 8 | auditor | evidence for release 4.2 of the payments app | payments-api 4.2.0 and 4.2.1, both PASS | evidence | PASS |
| 9 | auditor | What happened with the overnight batch failure incident? | Top source is the manual SSH deploy log line | search | PASS |
| 10 | auditor | Did payments-api 4.2.1 leak any passwords? | Secret in the commit message is masked everywhere | evidence | PASS |
| 11 | auditor | Show evidence for payments-api release 9.9.9 | Says not found instead of guessing | evidence | PASS |
| 12 | release_mgr | Which production deployments in Q3 2026 failed a control? | Only payments + mobile exceptions (4 of 6); nothing from core-ledger | exceptions | PASS |
| 13 | release_mgr | Show the evidence chain for core-ledger release 7.1.1 | Access denied message, no core-ledger evidence | evidence | PASS |
| 14 | core_lead | Is the deployment population complete? | 4 core-ledger deploys; 7.1.1 has no pipeline record | completeness | PASS |

**14/14 passed**
