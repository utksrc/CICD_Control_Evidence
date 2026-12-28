"""End-to-end query path on every sample question, plus answer guardrails."""
import re

import pytest

from rag import answer as answer_mod
from rag.auth import authenticate, get_user
from rag.query import answer_question
from sample_cases import CASES


@pytest.mark.parametrize("user,question,expected,check", CASES, ids=[c[1][:50] for c in CASES])
def test_sample_question(built, user, question, expected, check):
    r = answer_question(question, get_user(user), built["index"], built["store"], log=False)
    assert check(r), expected
    # every [n] in the answer points to a listed source
    nums = {s["n"] for s in r["sources"]}
    assert {int(n) for n in re.findall(r"\[(\d+)\]", r["answer"])} <= nums


def test_login():
    assert authenticate("auditor", "Audit#2026").role == "auditor"
    assert authenticate("auditor", "wrong") is None
    assert authenticate("nobody", "x") is None


def test_llm_output_with_unknown_citation_is_rejected(monkeypatch):
    """If an LLM cites a source that doesn't exist, the template answer is used instead."""
    sources = [{"n": 1, "source_file": "f", "record_id": "r", "timestamp": "t", "text": "x"}]

    class FakeBlock:
        type, text = "text", "The ticket was approved late [7]."

    class FakeResp:
        stop_reason, content = "end_turn", [FakeBlock()]

    class FakeClient:
        class beta:
            class messages:
                @staticmethod
                def create(**kw):
                    return FakeResp()

    import types
    fake = types.SimpleNamespace(Anthropic=lambda: FakeClient())
    monkeypatch.setitem(__import__("sys").modules, "anthropic", fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("RAG_LLM", "on")
    assert answer_mod.llm_answer("q", "draft [1]", sources) is None
    FakeBlock.text = "The ticket was approved late [1]."
    assert answer_mod.llm_answer("q", "draft [1]", sources) == "The ticket was approved late [1]."


def test_audit_log_written(built, tmp_path):
    from rag import settings
    answer_question("Who approved change CHG0010110?", get_user("auditor"), built["index"], built["store"])
    assert "CHG0010110" in settings.AUDIT_LOG.read_text()
