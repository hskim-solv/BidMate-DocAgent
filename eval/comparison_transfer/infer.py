"""No labels or reference predictions. Compare policies on one retrieved candidate list."""

import json
import logging
import sys

from rag_comparison_check import checked_comparison
from rag_comparison_transfer import compare_candidates
from rag_core import run_rag_query
from rag_indexing import build_index_payload_from_documents


def measure(row, settings, development):
    key, left, right, field, first, second = row
    docs = [
        dict(
            doc_id=letter,
            agency=agency,
            title="공고 " + letter,
            source_path=letter + ".json",
            sections=[dict(heading="내역", text=section) for section in sections],
        )
        for letter, agency, sections in (("A", left, first), ("B", right, second))
    ]
    index = build_index_payload_from_documents(
        docs, source_dir="synthetic", embedding_backend="hashing"
    )
    query = f"{left}와 {right}의 {field}을 비교해줘."
    for k, retry in settings:
        result = run_rag_query(
            index,
            query,
            top_k=k,
            pipeline="agentic_full",
            retrieval_mode="flat",
            retrieval_backend="hybrid",
            bm25_tokenizer="regex",
            verifier_retry=retry,
            comparison_balance={"enabled": True, "min_per_target": 1},
        )
        diag = result["diagnostics"]
        row_out = {
            "id": key,
            "query": query,
            "k": k,
            "retry": retry,
            "ranked": diag["retrieved_chunk_ids"],
            "attempts": [
                {
                    "verified": a["verified"],
                    "coverage": a.get("comparison_coverage", {}).get("after"),
                }
                for a in diag["filter_stage_attempts"]
            ],
            "binding": compare_candidates(index, result),
        }
        if not development:
            row_out["base"] = {key: result[key] for key in ("answer", "answer_text")}
            row_out["strict"] = checked_comparison(index, result)
        yield row_out


if __name__ == "__main__":
    logging.disable(logging.INFO)
    dev = sys.argv[1:] == ["--dev"]
    settings = [(4, False)] if dev else [(4, False), (2, False), (4, True)]
    rows = json.load(sys.stdin)
    json.dump(
        [r for row in rows for r in measure(row, settings, dev)], sys.stdout, ensure_ascii=False
    )
