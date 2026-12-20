from copy import deepcopy
import json

import pytest

from eval.comparison_check.run import HERE, grade, predict
from rag_comparison_check import _field, _resolve


def test_development_trace_and_field_check():
    result = predict(b"[]")["trace"]
    assert result["off"]["answer"]["status"] == "partial"
    assert {k[0] for k in result["off"]["ranked"]} == {"A"}
    assert result["on"]["answer"]["status"] == "supported"
    assert "점검 주기" in result["on"]["answer_text"]
    assert result["on"]["ranked"] == result["checked"]["ranked"]
    assert result["checked"]["answer"]["status"] == "partial"
    assert "점검 주기" not in result["checked"]["answer_text"]
    assert "3개월" in result["checked"]["answer_text"]


def test_grading_is_independent_of_prediction_and_rejects_wrong_source():
    row = json.loads((HERE / "inputs.json").read_text())[0]
    labels = json.loads((HERE / "gold.json").read_text())[row[0]]
    prediction = predict(json.dumps([row]).encode())["runs"][0]["on"]
    before = deepcopy(prediction)
    assert grade(row, labels, prediction)["exact"]
    labels[0][0] = "88년"
    assert not grade(row, labels, prediction)["exact"]
    assert prediction == before
    prediction["answer"]["claims"][1]["citations"][0]["doc_id"] = "A"
    assert not grade(row, labels, prediction)["sides"][1]["grounded"]


def test_conflicting_amounts_resolve_only_if_identical():
    def check(*sentences):
        return _resolve("사업 예산", [{"text": s} for s in sentences])[1]

    assert check("사업 예산은 1,000원이다.", "사업 예산은 1000원이다.") == "explicit"
    assert check("사업 예산은 1,000원이다.", "사업 예산은 2000원이다.") == "conflict"
    assert check("사업 예산은 1000원이다. 사업 예산은 미정이다.") == "unresolved"
    assert check("보증금은 1000원이다.") == "missing"
    with pytest.raises(ValueError):
        _field("금액이 얼마야?", ["가", "나"])


def test_wrong_quantity_is_not_a_substring_match():
    labels = [["8개월", [1]], [None, [1], "없음"]]
    row = ["new", "가", "나", "문서 보존 기간", ["문서 보존 기간은 18개월이다."], ["미정"]]
    answer = {
        "status": "partial",
        "claims": [{"target": "가", "claim": row[4][0], "citations": []}],
    }
    score = grade(row, labels, {"ranked": [], "answer": answer})
    assert score["sides"][0]["wrong_claim"] and not score["exact"]


def test_frozen_inputs_and_paired_outputs():
    from eval.comparison_check.run import replay

    replay(HERE, "")
    replay(HERE / "blind", "blind-")


def test_predictor_never_opens_labels_or_saved_predictions():
    """Run the real child on both datasets and reject even indirect label I/O."""
    import os
    import subprocess
    import sys

    script = """
import runpy, sys
def guard(event, args):
    if event == "open" and str(args[0]).endswith(("gold.json", "raw.json", "protocol.md")):
        raise RuntimeError("unexpected evaluation file in inference")
sys.addaudithook(guard)
runpy.run_module("eval.comparison_check.predict", run_name="__main__")
"""
    rows = json.loads((HERE / "inputs.json").read_bytes())
    rows.extend(json.loads((HERE / "blind/inputs.json").read_bytes()))
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=HERE.parents[1],
        env={
            "PATH": os.environ["PATH"],
            "BIDMATE_INDEX_BACKEND": "memory",
            "EMBEDDING_BACKEND": "hashing",
            "PYTHONUTF8": "1",
        },
        input=json.dumps(rows).encode(),
        stdout=subprocess.PIPE,
        check=True,
    )
    assert len(json.loads(result.stdout)["runs"]) == len(rows) * 3


def test_changed_prediction_does_not_match_published_digest():
    from eval.comparison_check.run import verify_snapshot

    with pytest.raises(ValueError, match="prediction or score drift"):
        verify_snapshot("raw.json", {"runs": [], "trace": {}})


def test_public_cli_prints_both_sets_without_stored_traces():
    import subprocess
    import sys

    run = subprocess.run(
        [sys.executable, "-m", "eval.comparison_check.run"],
        cwd=HERE.parents[1],
        check=True,
        text=True,
        capture_output=True,
    )
    assert "comparison_check" in run.stdout and "blind" in run.stdout
    assert "점검 주기" in run.stdout and "3개월" in run.stdout
