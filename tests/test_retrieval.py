"""Query path retrieval: entitlement filter, hybrid search, rerank."""
from rag.auth import get_user
from rag.question import parse
from rag.retrieve import allowed_chunk_ids, hybrid_search


def test_entitlement_filter_hides_other_apps(built):
    idx = built["index"]
    rm = get_user("release_mgr")
    ids = allowed_chunk_ids(idx, rm)
    assert ids and all(idx.chunks[i]["app"] in ("payments-api", "mobile-banking") for i in ids)
    # the FAISS search itself never returns a hidden chunk, even for a core-ledger question
    q = parse("manual ssh hotfix on prod-ledger overnight batch failure")
    for i, _ in idx.vector_search(q.text, ids, 50) + idx.keyword_search(q.text, ids, 50):
        assert idx.chunks[i]["app"] != "core-ledger"


def test_auditor_sees_unassigned_infra_logs_others_do_not(built):
    idx = built["index"]
    unassigned = [i for i, c in enumerate(idx.chunks) if c["app"] is None]
    assert unassigned
    assert set(unassigned) <= set(allowed_chunk_ids(idx, get_user("auditor")))
    assert not set(unassigned) & set(allowed_chunk_ids(idx, get_user("core_lead")))


def test_exact_ticket_id_ranks_first(built):
    hits = hybrid_search(built["index"], parse("emergency change CHG0010109 retro approval"), get_user("auditor"))
    assert hits[0].chunk["record_id"] == "itsm:CHG0010109"
    assert any("exact id" in w for w in hits[0].why)


def test_free_text_finds_the_right_log_line(built):
    hits = hybrid_search(built["index"], parse("overnight batch failure incident"), get_user("auditor"))
    assert hits[0].chunk["record_id"] == "deploylog:L17"
    assert hits[0].vector_rank is not None and hits[0].keyword_rank is not None   # both retrievers agreed


def test_unrelated_question_returns_nothing(built):
    assert hybrid_search(built["index"], parse("xyzzy quantum banana"), get_user("auditor")) == []
