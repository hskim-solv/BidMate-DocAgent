"""Offline smoke tests for a narrowly scoped cross-document citation check."""

import os
import unittest
from unittest.mock import patch

from examples.budget_citation import Proposal, check_citation, trial

EQUAL = (("A", 72000), ("B", 72000))
REVERSED = (("B", 12500), ("A", 90000))

# Expected labels stay outside the synthesis backend.
DEVELOPMENT = (
    ("reference", Proposal("A", 12500, "A", "A"), True),
    ("wrong-source", Proposal("A", 12500, "B", "B"), False),
    ("unknown-source", Proposal("A", 12500, "missing", "missing"), False),
)
ADDITIONAL = (
    ("correct-B", Proposal("B", 90000, "B", "B"), True),
    ("wrong-value", Proposal("A", 90000, "A", "A"), False),
    ("show-B-send-A", Proposal("A", 12500, "B", "A"), False),
    ("show-A-send-B", Proposal("A", 12500, "A", "B"), False),
    ("empty-claim", Proposal("A", 12500, "A", ""), False),
    ("wrong-B", Proposal("B", 90000, "A", "A"), False),
    ("same-price-swap", Proposal("A", 72000, "B", "B", EQUAL), False),
    ("same-price-good", Proposal("B", 72000, "B", "B", EQUAL), True),
    ("zero-good", Proposal("B", 0, "B", "B", (("A", 12500), ("B", 0))), True),
    ("reverse-good", Proposal("B", 12500, "B", "B", REVERSED), True),
    ("reverse-wrong", Proposal("A", 90000, "B", "B", REVERSED), False),
)


class PipelineTest(unittest.TestCase):
    def assert_rendered(self, row, proposal):
        from rag_answer import render_answer_text

        answer, original = row["answer"], row["original"]
        self.assertEqual(answer["status"], "supported")
        self.assertEqual(answer["claims"], original["claims"])
        self.assertEqual(len(answer["claims"]), 2)
        actual = {}
        for claim in answer["claims"]:
            citations = claim["citations"]
            self.assertEqual(len(citations), 1)
            ref = citations[0]
            actual[claim["target"]] = (claim["claim"], ref["doc_id"], ref["chunk_id"])
        self.assertEqual(
            actual,
            {
                f"합성기관{key}": (f"사업예산 총액 {amount} 원.", key, row["chunk_ids"][key])
                for key, amount in proposal.budgets
            },
        )
        expected_summary = row["proposed"]["summary"] if row["accepted"] else original["summary"]
        self.assertEqual(answer["summary"], expected_summary)
        self.assertEqual(row["rendered"], render_answer_text(answer))
        self.assertEqual(row["proposed"]["summary"] in row["rendered"], row["accepted"])

    def compare(self, proposal):
        before = trial(proposal, guarded=False)
        after = trial(proposal, guarded=True)
        self.assertEqual(before["proposed"], after["proposed"])
        self.assertEqual(before["original"]["claims"], after["original"]["claims"])
        self.assert_rendered(before, proposal)
        self.assert_rendered(after, proposal)
        return before, after

    def test_canonical_sentences(self):
        for name, proposal, valid in DEVELOPMENT + ADDITIONAL:
            with self.subTest(name=name):
                before, after = self.compare(proposal)
                if name == "unknown-source":
                    self.assertEqual(before["fallback"], "unauthorized_chunk_ids:unknown")
                else:
                    self.assertTrue(before["accepted"])
                self.assertEqual(after["accepted"], valid)
                self.assertEqual(after["fallback"], None if valid else "empty_summary")
                self.assertEqual(after["reason"] == "pass", valid)

    def test_valid_paraphrase_is_over_rejected(self):
        before, after = self.compare(Proposal("A", 12500, "A", "A", paraphrase=True))
        self.assertTrue(before["accepted"])
        self.assertFalse(after["accepted"])
        self.assertEqual(after["reason"], "unrecognized_form")
        self.assertEqual(after["fallback"], "empty_summary")

    def test_stub_and_env_restored_after_error(self):
        import rag_core
        import rag_synthesis

        registry = dict(rag_synthesis._BACKENDS)
        with patch.dict(os.environ, {"BIDMATE_TRACE_FULL": "1"}):
            with patch.object(rag_core, "run_rag_query", side_effect=RuntimeError("interrupted")):
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    trial(DEVELOPMENT[0][1], guarded=True)
            self.assertEqual(os.environ["BIDMATE_TRACE_FULL"], "1")
        self.assertEqual(rag_synthesis._BACKENDS, registry)


class BindingTest(unittest.TestCase):
    def setUp(self):
        self.payload = {"summary": "합성기관C 사업예산 총액 331 원. [c9]", "used_chunk_ids": ["c9"]}
        self.source = dict(
            agency="합성기관C", text="사업예산 총액 331 원.", chunk_id="c9", doc_id="doc-C"
        )
        self.evidence = [self.source]
        self.ref = dict(doc_id="doc-C", chunk_id="c9")
        self.claim = dict(target="합성기관C", claim=self.source["text"], citations=[self.ref])
        self.answer = dict(claims=[self.claim])

    def result(self):
        return check_citation(self.payload, self.answer, self.evidence)

    def test_third_agency(self):
        self.assertEqual(self.result(), "pass")

    def test_wrong_document_with_same_chunk(self):
        self.ref["doc_id"] = "doc-D"
        self.assertEqual(self.result(), "claim_pair_mismatch")

    def test_ambiguous_evidence(self):
        self.evidence.append(dict(self.source, doc_id="doc-D"))
        self.assertEqual(self.result(), "reference_not_unique")

    def test_mixed_evidence(self):
        self.source["text"] += " 사업예산 총액 423 원."
        self.assertEqual(self.result(), "unverified_value")

    def test_duplicate_claim(self):
        self.answer["claims"].append(self.claim)
        self.assertEqual(self.result(), "claim_pair_mismatch")

    def test_missing_duplicate_and_malformed_citation(self):
        for refs in [None, [], [self.ref, self.ref], [None], [{}]]:
            with self.subTest(refs=refs):
                self.claim["citations"] = refs
                self.assertEqual(self.result(), "claim_pair_mismatch")

    def test_declared_id_must_be_unique(self):
        for ids in (None, [], ["c9", "c9"], "c9"):
            self.payload["used_chunk_ids"] = ids
            self.assertEqual(self.result(), "display_metadata_mismatch")

    def test_malformed_display(self):
        for summary in (None, [], "", self.payload["summary"] + " [c9]"):
            self.payload["summary"] = summary
            self.assertEqual(self.result(), "unrecognized_form")


if __name__ == "__main__":
    unittest.main()
