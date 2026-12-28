"""Ingest path: loading, masking, linking, chunking, FAISS index."""
import json
import sqlite3

from rag import masking


def test_every_source_loaded(built):
    by_src = built["report"]["records_by_source"]
    assert len(by_src) == 9
    assert by_src["prod__deployment.log"] == 26
    assert by_src["itsm__change_tickets.json"] == 10
    assert built["report"]["deployments"] == 12


def test_secrets_masked_everywhere(built):
    d = built["dir"]
    blob = (d / "chunks.json").read_text() + str(sqlite3.connect(d / "evidence.db").execute(
        "SELECT group_concat(text || data_json) FROM records").fetchone()[0])
    for secret in ("Sup3rS3cret", "wJalrXUtnFEMI", "4111111111111111"):
        assert secret not in blob
    assert built["report"]["masked_items"] == {"password": 1, "card_number": 1, "aws_secret": 1}


def test_mask_text_patterns():
    text, hits = masking.mask_text("password=abc token ghp_ABCDEFGHIJKLMNOP card 4111 1111 1111 1111")
    assert "abc" not in text and "ghp_ABC" not in text and "4111" not in text
    assert set(hits) == {"password", "token", "card_number"}


def test_links_follow_commit_run_ticket(built):
    chain = built["store"].chain("deploy:payments-api@4.3.0")
    links = chain["links"]
    for rel in ("deploy_log", "pipeline_run", "artifact", "commit", "pull_request", "tests", "scan", "change_ticket"):
        assert links.get(rel), rel
    assert links["change_ticket"][0]["record_id"] == "itsm:CHG0010105"
    assert links["commit"][0]["data"]["sha"] == links["pipeline_run"][0]["data"]["commit_sha"]


def test_manual_hotfix_has_no_pipeline_link(built):
    links = built["store"].chain("deploy:core-ledger@7.1.1")["links"]
    assert "pipeline_run" not in links and "artifact" not in links and "change_ticket" not in links


def test_faiss_index_matches_chunks(built):
    idx = built["index"]
    assert idx.faiss.ntotal == len(idx.chunks) == built["report"]["chunks"]
    assert any(c["chunk_id"].endswith("#1") for c in idx.chunks), "long records should be split into chunks"
    assert all({"app", "source_file", "timestamp", "record_id"} <= c.keys() for c in idx.chunks)
    assert json.loads((built["dir"] / "ingest_report.json").read_text())["embedder"] == "tfidf"
