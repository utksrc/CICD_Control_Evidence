"""Rules engine: each seeded exception is caught, clean deployments pass."""
import copy

import pytest

from rag.checks import run_checks

EXPECTED = {
    "deploy:payments-api@4.2.0": set(),
    "deploy:core-ledger@7.0.0": set(),
    "deploy:mobile-banking@2.8.0": set(),
    "deploy:payments-api@4.2.1": set(),
    "deploy:payments-api@4.3.0": {"PEER_REVIEW"},
    "deploy:mobile-banking@2.8.1": {"CHANGE_TICKET", "SOD"},
    "deploy:core-ledger@7.1.0": {"SECURITY_SCAN"},
    "deploy:core-ledger@7.1.1": {"PIPELINE", "PEER_REVIEW", "TESTS", "SECURITY_SCAN", "CHANGE_TICKET", "SOD"},
    "deploy:payments-api@4.3.1": {"CHANGE_TICKET"},
    "deploy:mobile-banking@2.9.0": {"SOD"},
    "deploy:core-ledger@7.2.0": set(),
    "deploy:payments-api@4.4.0": set(),
}


@pytest.mark.parametrize("deploy_id,fails", EXPECTED.items())
def test_controls(built, deploy_id, fails):
    v = run_checks(built["store"].chain(deploy_id))
    assert {r["control"] for r in v["results"] if r["status"] == "FAIL"} == fails
    assert v["overall"] == ("FAIL" if fails else "PASS")
    assert all(r["evidence"] for r in v["results"]), "every result must cite at least one record"


def test_emergency_within_72h_passes(built):
    chain = copy.deepcopy(built["store"].chain("deploy:payments-api@4.3.1"))
    chain["links"]["change_ticket"][0]["data"]["approvals"][0]["at"] = "2026-09-05T09:00:00Z"   # +35h
    r = {x["control"]: x for x in run_checks(chain)["results"]}
    assert r["CHANGE_TICKET"]["status"] == "PASS"


def test_artifact_digest_mismatch_fails(built):
    chain = copy.deepcopy(built["store"].chain("deploy:payments-api@4.4.0"))
    chain["links"]["artifact"][0]["data"]["built_by_run"] = "PL-9999"
    r = {x["control"]: x for x in run_checks(chain)["results"]}
    assert r["PIPELINE"]["status"] == "FAIL"
