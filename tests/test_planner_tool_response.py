"""Exercise the real egress guard and static plan with an in-process SDK double."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bidmate_data_boundary import DATA_SURFACE_ENV, EGRESS_PROFILE_ENV
from rag_agent_tools import AGENT_REACT_TOOLS
from rag_planner import LLMPlanner, StaticPlanner


def tool(name, args):
    return SimpleNamespace(type="tool_use", name=name, input=args)


@pytest.fixture
def sdk(monkeypatch):
    monkeypatch.setenv(DATA_SURFACE_ENV, "public_fixture")
    monkeypatch.delenv(EGRESS_PROFILE_ENV, raising=False)
    client = Mock()
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=client))
    create = client.return_value.messages.create
    create.return_value = SimpleNamespace(
        content=[],
        stop_reason="tool_use",
        usage=SimpleNamespace(input_tokens=17, output_tokens=9),
    )
    return client, create


def plan(planner):
    return planner.plan_next(
        analysis={"query_type": "single_doc", "entities": ["기관 A"]},
        history=[],
        budget={"iterations_left": 2},
    )


def check_fallback(reason):
    preset = {"top_k": 7, "rerank": False}
    expected, _ = plan(StaticPlanner(preset_kwargs=preset))
    assert expected["tool"] == "retrieve_evidence"
    action, meta = plan(LLMPlanner(preset_kwargs=preset))
    assert action == expected
    assert meta["backend"] == "anthropic_fallback"
    assert meta["fell_back"] is True
    assert reason in meta["fallback_reason"]
    assert "DO_NOT_ECHO" not in str(meta)


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("retrieve_evidence", {"stage": "strict", "top_k": 1}),
        ("retrieve_evidence", {"stage": "relaxed", "top_k": 50, "filters": {}}),
        ("expand_query_hyde", {"query": "납기 조건"}),
        ("verify_grounding", {"evidence_ids": ["RFP-1", "RFP-2"]}),
        ("abstain", {"reason": "no_evidence"}),
    ],
)
def test_one_valid_tool_preserves_arguments_and_usage(sdk, name, args):
    _, create = sdk
    create.return_value.content = [SimpleNamespace(type="text"), tool(name, args)]
    action, meta = plan(LLMPlanner())
    create.assert_called_once()
    assert create.call_args.kwargs["tools"] == AGENT_REACT_TOOLS
    assert action == {"tool": name, "args": args}
    assert meta["backend"] == "anthropic"
    assert meta["fell_back"] is False
    assert meta["fallback_reason"] is None
    assert (meta["input_tokens"], meta["output_tokens"]) == (17, 9)


@pytest.mark.parametrize(
    "blocks",
    [
        [SimpleNamespace(type="text")],
        [tool("DO_NOT_ECHO", {})],
        [tool("abstain", {"reason": "stop"}), tool("expand_query_hyde", {"query": "q"})],
        [tool("retrieve_evidence", {"stage": "strict"})],
        [tool("retrieve_evidence", {"stage": "DO_NOT_ECHO", "top_k": 4})],
        [tool("retrieve_evidence", {"stage": "strict", "top_k": 0})],
        [tool("retrieve_evidence", {"stage": "strict", "top_k": 51})],
        [tool("retrieve_evidence", {"stage": "strict", "top_k": True})],
        [tool("retrieve_evidence", {"stage": "strict", "top_k": "4"})],
        [tool("retrieve_evidence", {"stage": "strict", "top_k": 4, "filters": []})],
        [tool("retrieve_evidence", {"stage": "strict", "top_k": 4, "args": {}})],
        [tool("expand_query_hyde", {"query": "  "})],
        [tool("verify_grounding", {"evidence_ids": "one"})],
        [tool("verify_grounding", {"evidence_ids": ["one", 2]})],
        [tool("abstain", None)],
        [tool("abstain", [["reason", "DO_NOT_ECHO"]])],
        [tool("abstain", {"reason": 1})],
    ],
)
def test_invalid_output_uses_real_static_plan(sdk, blocks):
    _, create = sdk
    create.return_value.content = blocks
    check_fallback("ValueError")
    create.assert_called_once()


@pytest.mark.parametrize("stop_reason", ["max_tokens", "missing"])
def test_incomplete_tool_is_not_a_decision(sdk, stop_reason):
    _, create = sdk
    if stop_reason == "missing":
        del create.return_value.stop_reason
    else:
        create.return_value.stop_reason = stop_reason
    create.return_value.content = [tool("abstain", {"reason": "partial"})]
    check_fallback("ValueError")
    create.assert_called_once()


def test_timeout_does_not_retry_or_leak_exception_text(sdk):
    _, create = sdk
    create.side_effect = TimeoutError("DO_NOT_ECHO")
    check_fallback("TimeoutError")
    create.assert_called_once()


def test_private_surface_never_constructs_client(sdk, monkeypatch):
    client, create = sdk
    monkeypatch.setenv(DATA_SURFACE_ENV, "private_local")
    check_fallback("ExternalPayloadBlocked")
    client.assert_not_called()
    create.assert_not_called()
