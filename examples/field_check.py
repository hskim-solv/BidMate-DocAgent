"""Synthetic contract for comparing two documents, independent of the RAG app.

Run python field_check.py. Inputs are already normalized, authorized facts:
(issuer, field, value, citation). Never compare across issuers or unrelated fields.
Citations must be nonblank strings. Their original IDs are preserved.
No NLP, retrieval, or document parsing is evaluated. AI-assisted exercise.
"""
from collections import defaultdict
from itertools import permutations


def compare(facts, issuers, fields):
    index = defaultdict(lambda: defaultdict(set))
    for org, field, value, source in facts:
        if isinstance(source, str) and source.strip() and value is not None:
            index[org, field][value].add(source)
    answers = {}
    for org in issuers:
        for field in fields:
            values = index[org, field]
            sources = tuple(sorted(set().union(*values.values())))
            if len(values) == 1:
                answers[org, field] = ("supported", next(iter(values)), sources)
            else:
                status = "conflict" if values else "missing"
                answers[org, field] = (status, None, sources)
    return answers


if __name__ == "__main__":
    rows = [("A", "days", 90, "a1"), ("A", "days", 60, "a2"),
            ("B", "training_days", 30, "b0"), ("A", "budget", 0, "a3"),
            ("B", "budget", 80, "b2"), ("B", "days", 30, "")]
    expected = {("A", "days"): ("conflict", None, ("a1", "a2")),
                ("B", "days"): ("missing", None, ()),
                ("A", "budget"): ("supported", 0, ("a3",)),
                ("B", "budget"): ("supported", 80, ("b2",))}
    for i, ordering in enumerate(permutations(rows), 1):
        if compare(ordering, "AB", ("days", "budget")) != expected:
            raise RuntimeError(ordering)
    print(f"{i} permutations of one synthetic case passed")
    # An empty citation must neither supply an answer nor contradict a cited one.
    for blank in (" ", "\t\n", "\u3000", None, 1):
        uncited = [("B", "days", 30, blank), ("A", "budget", 10, blank)]
        if compare(rows + uncited, "AB", ("days", "budget")) != expected:
            raise RuntimeError(f"Uncited facts changed the comparison: {blank!r}")
    print("Blank citations left the missing period and cited zero budget intact")

    extra = rows + [("B", "days", 30, "b1"), ("B", "days", 30, "b3")]
    expected["B", "days"] = ("supported", 30, ("b1", "b3"))
    if compare(extra, "AB", ("days", "budget")) != expected:
        raise RuntimeError("Repeated sources must not create a conflict")
    print("Additional evidence resolved the missing field only")
