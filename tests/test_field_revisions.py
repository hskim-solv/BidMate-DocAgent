"""Synthetic, normalized field facts retrieved with BidMate's lexical scorer."""
from itertools import permutations

import pytest

from examples import field_check
from rag_retrieval import lexical_similarity
from rag_text_processing import tokenize


# (issuer, field, value, source, replaces, confirmed). A document can supply two fields.
ORIGINAL = [
    ("A", "기간", 20, "a", None, True),
    ("A", "예산", 0, "a", None, True),
    ("B", "기간", 12, "b", None, True),
]
CHANGE = ("A", "기간", 25, "v2", "a", True)
DRAFT = ("A", "기간", 35, "draft", "v2", False)
KEY = ("A", "기간")


def retrieve(rows):
    query = set(tokenize("기간 예산"))
    hits = []
    for row in rows:
        org, field, value, *_ = row
        score = lexical_similarity(query, [], {"agency": org, "text": f"{field} {value}"})
        if score > 0:
            hits.append((score, row))
    return [row for _, row in sorted(hits, key=lambda hit: -hit[0])]


@pytest.mark.parametrize("updates, expected, review", [
    ([], ("supported", 20, ("a",)), ()),
    ([CHANGE], ("supported", 25, ("v2",)), ()),
    ([CHANGE, DRAFT], ("supported", 25, ("v2",)), ("draft",)),
])
def test_only_confirmed_field_changes(updates, expected, review):
    hits = retrieve(ORIGINAL + updates + [("B", "주소", 8, "other", None, True)])
    assert len(hits) == 3 + len(updates)
    baseline = field_check.compare([row[:4] for row in hits], "AB", ("기간", "예산"))
    assert baseline[KEY][0] == ("conflict" if updates else "supported")
    for order in permutations(hits):
        result, history, pending = field_check.compare_revisions(order, "AB", ("기간", "예산"))
        assert result[KEY] == expected
        assert result["A", "예산"] == ("supported", 0, ("a",))
        assert result["B", "기간"] == ("supported", 12, ("b",))
        assert result["B", "예산"] == ("missing", None, ())
        assert history[KEY] == {r[3]: (r[2], r[4], r[5]) for r in hits if r[:2] == KEY}
        assert pending[KEY] == review


def test_competing_confirmed_edits_and_replay():
    fork = ("A", "기간", 35, "fork", "a", True)
    result, _, _ = field_check.compare_revisions(ORIGINAL + [CHANGE, CHANGE, fork], "A", ["기간"])
    assert result[KEY] == ("conflict", None, ("fork", "v2"))


@pytest.mark.parametrize("bad", [
    [("A", "기간", 30, "x", "b", True)],  # other issuer
    [("A", "예산", 30, "x", "v2", True)],  # other field
    [("A", "기간", 30, "x", "draft", True)],
    [("A", "기간", 30, "x", "a", "false")],
    [("A", "기간", 30, "v2", "a", True)],
    [("A", "기간", 30, " ", "a", True)],
    [("A", "기간", 30, "x", "y", True), ("A", "기간", 31, "y", "x", True)],
])
def test_invalid_chain_cannot_replace_a_value(bad):
    with pytest.raises(ValueError):
        field_check.compare_revisions(ORIGINAL + [CHANGE, DRAFT] + bad, "AB", ["기간", "예산"])


def test_draft_alone_is_not_an_answer():
    draft = ("A", "기간", 35, "only", None, False)
    result, _, pending = field_check.compare_revisions([draft], "A", ["기간"])
    assert result[KEY] == ("missing", None, ())
    assert pending[KEY] == ("only",)
