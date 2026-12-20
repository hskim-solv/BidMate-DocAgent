"""Run each matched example with a single real balanced retrieval."""

import json
import logging
import sys

from rag_core import run_rag_query
from rag_indexing import build_index_payload_from_documents
from rag_comparison_transfer import compare_candidates
from rag_comparison_veto import veto_claims


def infer(row):
    key, left, right, field, first, second = row
    docs = [
        dict(
            doc_id=letter,
            agency=agency,
            title="공고 " + letter,
            source_path=letter + ".json",
            sections=[dict(heading="내역", text=s) for s in sections],
        )
        for letter, agency, sections in (("A", left, first), ("B", right, second))
    ]
    index = build_index_payload_from_documents(
        docs, source_dir="synthetic", embedding_backend="hashing"
    )
    particle = "과" if (ord(left[-1]) - ord("가")) % 28 else "와"
    query = f"{left}{particle} {right}의 {field}을 비교해줘."
    result = run_rag_query(
        index,
        query,
        top_k=4,
        pipeline="agentic_full",
        retrieval_mode="flat",
        retrieval_backend="hybrid",
        bm25_tokenizer="regex",
        verifier_retry=False,
        comparison_balance={"enabled": True, "min_per_target": 1},
    )
    ranked = result["diagnostics"]["retrieved_chunk_ids"]
    revised = veto_claims(index, result)
    if any(c not in result["answer"]["claims"] for c in revised["answer"]["claims"]):
        raise ValueError("unexpected new claim")
    return {
        "id": key,
        "query": query,
        "ranked": ranked,
        "base": {k: result[k] for k in ("answer", "answer_text")},
        "binding": compare_candidates(index, result),
        "veto": revised,
    }


if __name__ == "__main__":
    logging.disable(logging.INFO)
    json.dump([infer(r) for r in json.load(sys.stdin)], sys.stdout, ensure_ascii=False)
