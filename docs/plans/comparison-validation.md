# Comparison citation validation and replay

- Status — review on `portfolio/e-comparison-validation`
- Owner — Implementer and Evaluator
- Related task — [T-2026-0082](../../tasks/queue.md)
- Issue and PR — none. This is a branch-only review.
- Created and updated — 2026-12-20 UTC

## Problem and desired behavior

An ID allowlist accepts a comparison with two valid sources in the wrong places. Reproduce this at the HTTP boundary, restore the extractive answer if a comparison rewrite cannot be attributed, and allow reordering of intact clauses. Evaluate separate refusal policies offline before considering any default change.

## Constraints and architecture impact

Preserve the extractive baseline, answer schema, retrieval settings and synthesis opt-in. Require a list of string IDs at the model boundary. Check the target, claim, document and inline source for rewritten comparisons. Keep this branch's synthetic examples exploratory under ADRs 0001, 0003 and 0005. No promotion to a required evaluation surface, private score, external model or release.

## Affected interfaces and data

- `rag_synthesis.py` and the existing `/query` fallback diagnostics.
- Load-bearing paths `eval/comparison_check` and `eval/comparison_transfer`. Prediction runs without labels on stdin. The separate scorer checks synthetic inputs, predicted records and tables.
- [Review guide](../comparison-public.md) with exact commands, observed limits and the public synthetic data boundary. No stored prediction logs.
- Dev install includes Beautiful Soup for existing collection. Logging tests distinguish application handlers from capture handlers without changing the runtime logger.

## Acceptance criteria and validation

- [x] Six correct assignments preserved and thirty misassignments replaced, including equal numbers.
- [x] HTTP and optional Node.js consumer agree on both displayed answer fields.
- [x] Reproduce development and new sets separately. Reject default adoption if a previously grounded side is lost.
- [x] Demonstrate and reject malformed and duplicated ID declarations.
- [x] Inspect the staged file list and added lines for unintended data before publication.

```bash
python -m pytest -q tests/test_comparison_citation_placement_regression.py tests/test_bidmate_logging.py
python -m eval.comparison_check.run
python -m eval.comparison_transfer.run
python -m eval.comparison_transfer.paired.run
bash scripts/test.sh
```

## Failure modes, observability and rollback

Check `diagnostics.synthesis.fell_back` and `fallback_reason`. Verify that a correct terse paraphrase falls back too. Test previously correct sides before interpreting any reduction in unsafe assertions. The paired experiment lost six grounded sides versus base, so all experimental selection policies remain offline. To avoid rewriting, use the existing extractive pipeline. The default branch stays unchanged. Preserve the published input hashes and results even when testing a different rule.

## Reviewer and handoff notes

The branch base matched upstream main at `c1c68b9`. Local path scans and the open PR inventory showed no competing changes. The issue-based preflight could not validate a branch without an issue number. Run it with an actual issue and matching branch before any future PR. No merge or PR is part of this review. Run the paired command first and inspect both acceptance flags. Independent human review and real-data validation remain open.
