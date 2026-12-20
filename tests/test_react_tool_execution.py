"""Offline public-fixture integration from tool choice to cited answer."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rag_core import build_index_payload, run_rag_query

QUERY = "기관 A의 보안 통제 요구사항은?"
FIXTURES = Path(__file__).resolve().parents[1] / "eval/fixtures/smoke_rfp/raw"


@pytest.fixture
def offline(monkeypatch):
    pytest.importorskip("langgraph.graph")
    monkeypatch.setenv("BIDMATE_INDEX_BACKEND", "memory")
    monkeypatch.setenv("BIDMATE_PLANNER_BACKEND", "anthropic")
    monkeypatch.setenv("BIDMATE_PLANNER_MAX_ITERATIONS", "2")
    monkeypatch.setenv("BIDMATE_DATA_SURFACE", "public_fixture")
    monkeypatch.delenv("BIDMATE_EGRESS_PROFILE", raising=False)
    sdk = Mock()
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=sdk))
    index = build_index_payload(FIXTURES, embedding_backend="hashing")
    return index, sdk


def response(name, args):
    return SimpleNamespace(
        stop_reason="tool_use",
        content=[SimpleNamespace(type="tool_use", name=name, input=args)],
        usage=SimpleNamespace(input_tokens=10, output_tokens=3),
    )


def ask(index, query=QUERY):
    return run_rag_query(index, query, pipeline="agent_react", retrieval_backend="dense")


@pytest.mark.parametrize("failure", ["blocked", "timeout", "unknown", "no_block"])
def test_failure_still_retrieves_and_verifies_once(offline, monkeypatch, failure):
    index, sdk = offline
    create = sdk.return_value.messages.create
    if failure == "blocked":
        monkeypatch.setenv("BIDMATE_DATA_SURFACE", "private_local")
    elif failure == "timeout":
        create.side_effect = TimeoutError()
    elif failure == "unknown":
        create.return_value = response("unregistered", {})
    else:
        create.return_value = SimpleNamespace(stop_reason="tool_use", content=[])
    result = ask(index)
    diag = result["diagnostics"]
    assert diag["answer_status"] == "supported"
    assert diag["citation_count"] > 0
    assert {chunk["doc_id"] for chunk in result["evidence"]} == {"rfp-agency-a-ai-quality"}
    attempts = diag["filter_stage_attempts"]
    assert len(attempts) == 1
    assert attempts[0]["planner_meta"]["backend"] == "anthropic_fallback"
    assert attempts[0]["verified"]
    assert create.call_count == sdk.call_count == (0 if failure == "blocked" else 1)


def test_static_plan_cannot_confirm_missing_topic(offline, monkeypatch):
    index, sdk = offline
    monkeypatch.setenv("BIDMATE_PLANNER_BACKEND", "static")
    result = ask(index, "기관 A의 블록체인 납품 실적은?")
    assert result["answer"]["status"] == "insufficient"
    assert result["diagnostics"]["retrieved_chunk_ids"]
    assert result["diagnostics"]["verification_reasons"]
    assert not result["evidence"]
    sdk.assert_not_called()


@pytest.mark.parametrize("extra_id", [False, True])
def test_only_verified_ids_reach_answer(offline, extra_id):
    index, sdk = offline
    expected_id = next(
        c["chunk_id"]
        for c in index["chunks"]
        if c["agency"] == "기관 A" and "로그 추적" in c["text"]
    )
    create = sdk.return_value.messages.create
    create.side_effect = [
        response("retrieve_evidence", {"stage": "strict", "top_k": 1}),
        response(
            "verify_grounding", {"evidence_ids": [expected_id] + (["missing"] if extra_id else [])}
        ),
    ]
    result = ask(index)
    assert create.call_count == 2
    assert expected_id in create.call_args.kwargs["messages"][0]["content"]
    assert result["answer"]["status"] == ("insufficient" if extra_id else "supported")
    assert [e["chunk_id"] for e in result["evidence"]] == ([] if extra_id else [expected_id])
