"""Synthetic comparison claims. Run python -m pytest -q tests/test_comparison_provenance_regression.py."""
from unittest.mock import patch

import pytest

import rag_answer
from rag_verifier import verify_evidence


def rows():
    return [
        dict(agency="A", doc_id="one", chunk_id="a", text="기간 21일.", score=0.9),
        dict(agency="B", doc_id="two", chunk_id="b", text="기간 42일.", score=0.9),
    ]


def answer(evidence):
    analysis = dict(query_type="comparison", entities=["A", "B"], matched_doc_ids=["one", "two"])
    verified, reasons = verify_evidence(analysis, evidence)
    assert verified and not reasons  # Coverage alone cannot detect a wrong citation.
    return rag_answer.generate_answer("기간 비교", analysis, evidence, verified, reasons)


@pytest.mark.parametrize("ids", [("a", "b"), (0, 1)])
def test_valid_comparison(ids):
    evidence = rows()
    for item, chunk in zip(evidence, ids):
        item["chunk_id"] = chunk
    result, text, refused = answer(evidence[::-1] + evidence)
    assert result["status"] == "supported" and not refused
    assert [c["target"] for c in result["claims"]] == ["A", "B"]
    assert f"A: 기간 21일. [{ids[0]}]" in text
    assert f"B: 기간 42일. [{ids[1]}]" in text


@pytest.mark.parametrize("ids", [("a", "a"), (1, "1"), ("a", "  ")])
def test_ambiguous_or_blank_chunk(ids):
    evidence = rows()
    for item, chunk in zip(evidence, ids):
        item["chunk_id"] = chunk
    result, text, refused = answer(evidence)
    if ids[1].strip():
        assert refused and not result["claims"]
        assert "21일" not in text
    else:
        assert result["status"] == "partial" and not refused
        assert "21일" in text
    assert "42일" not in text


@pytest.mark.parametrize("both", [False, True])
def test_foreign_citation_after_extraction(both):
    build = rag_answer.build_claims

    def corrupt(analysis, evidence):
        first, second = build(analysis, evidence)
        original = first["citations"]
        first["citations"] = second["citations"]
        if both:
            second["citations"] = original
        return [first, second]

    with patch.object(rag_answer, "build_claims", corrupt):
        result, text, refused = answer(rows())
    assert "21일" not in text
    assert not result["status_reason"]["verified"]
    if both:
        assert refused and not result["claims"] and "42일" not in text
    else:
        assert result["status"] == "partial" and not refused
        assert result["insufficiency"]["missing_targets"] == ["A"]
        assert "B: 기간 42일. [b]" in text


def test_foreign_sentence_with_unchanged_citation():
    build = rag_answer.build_claims

    def corrupt(analysis, evidence):
        first, second = build(analysis, evidence)
        first["claim"] = second["claim"]
        return [first, second]

    with patch.object(rag_answer, "build_claims", corrupt):
        result, text, refused = answer(rows())
    assert result["status"] == "partial" and not refused
    assert "A: 기간 42일" not in text
    assert "B: 기간 42일. [b]" in text
