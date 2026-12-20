"""Read only public inputs on stdin. Emit paired predictions on stdout."""

import json
import logging
import sys

from rag_comparison_check import checked_comparison
from rag_core import run_rag_query
from rag_indexing import build_index_payload_from_documents


def evaluate(row, k, retry):
    key, left, right, field, first, second = row
    docs = [
        dict(
            doc_id=i,
            agency=agency,
            title="공고 " + i,
            source_path=i + ".json",
            sections=[dict(heading="내역", text=s) for s in sections],
        )
        for i, agency, sections in (("A", left, first), ("B", right, second))
    ]
    index = build_index_payload_from_documents(
        docs, source_dir="synthetic", embedding_backend="hashing"
    )
    query = f"{left}와 {right}의 {field}을 비교해줘."
    record = {"id": key, "query": query, "k": k, "retry": retry}
    for mode in ("off", "on"):
        result = run_rag_query(
            index,
            query,
            top_k=k,
            pipeline="agentic_full",
            retrieval_mode="flat",
            retrieval_backend="hybrid",
            bm25_tokenizer="regex",
            verifier_retry=retry,
            comparison_balance={"enabled": mode == "on", "min_per_target": 1},
        )
        diagnostics = result["diagnostics"]
        record[mode] = {
            "ranked": diagnostics["retrieved_chunk_ids"],
            "attempts": [
                {
                    "verified": a["verified"],
                    "coverage": a.get("comparison_coverage", {}).get("after"),
                }
                for a in diagnostics["filter_stage_attempts"]
            ],
            "answer": result["answer"],
            "answer_text": result["answer_text"],
        }
        if mode == "on":
            record["checked"] = {
                "ranked": record["on"]["ranked"],
                **checked_comparison(index, result),
            }
    return record


def main():
    logging.disable(logging.INFO)
    rows = json.load(sys.stdin)
    dev = [
        "dev",
        "기관 A",
        "기관 B",
        "보안 로그 보관 기간",
        [f"보안 로그 보관 기간은 3개월이다. 적용 대상은 서버 {n}번이다." for n in range(18)],
        ["보안 로그 점검 주기는 2개월이다."],
    ]
    out = {
        "development": dev,
        "trace": evaluate(dev, 2, True),
        "runs": [
            evaluate(row, k, retry)
            for k, retry in [(4, False), (2, False), (4, True)]
            for row in rows
        ],
    }
    json.dump(out, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
