"""Opt-in exact-field check for two-agency, flat, extractive comparison results."""

from __future__ import annotations

import re

from rag_answer import generate_answer

_DURATION = r"[0-9]+\s*(?:년|개월|일)"
_AMOUNT = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\s*(?:억|만)?원"


def _field(query: str, agencies: list[str]) -> str:
    if len(set(agencies)) != 2 or len(agencies) != 2:
        raise ValueError("two distinct agencies required")
    names = "|".join(map(re.escape, agencies))
    match = re.fullmatch(
        rf"({names})(?:와|과) ({names})의 (사업 예산|[가-힣A-Za-z0-9 ]+ (?:보관|보존) 기간)을 비교해줘[.?]?",
        query.strip(),
    )
    if not match or match[1] == match[2]:
        raise ValueError("unsupported comparison question")
    return match[3]


def _resolve(field: str, chunks: list[dict]) -> tuple[dict | None, str]:
    # An explicit but unparsed assertion can invalidate another amount.
    unit = _AMOUNT if field.endswith("예산") else _DURATION
    statement = re.compile(
        rf"{re.escape(field)}(?:은|는|:)?\s*({unit})(?:이다|입니다|으로 책정했다)?[.]?"
    )
    matches = {}
    for chunk in chunks:
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", chunk["text"]):
            sentence = sentence.strip()
            if field not in sentence:
                continue
            parsed = statement.fullmatch(sentence)
            if not parsed:
                return None, "unresolved"
            value = re.sub(r"[,\s]", "", parsed[1])
            matches.setdefault(value, {**chunk, "text": sentence})
    if len(matches) != 1:
        return None, "conflict" if matches else "missing"
    return next(iter(matches.values())), "explicit"


def checked_comparison(index: dict, result: dict) -> dict:
    """Rebuild the answer only from the actual final candidate IDs, before evidence pruning."""
    analysis = result["analysis"]
    if analysis["query_type"] != "comparison" or result["plan"]["retrieval_mode"] != "flat":
        raise ValueError("requires a flat comparison")
    agencies = analysis["entities"]
    field = _field(result["query"], agencies)
    by_id = {c["chunk_id"]: c for c in index["chunks"]}
    candidates = [by_id[key] for key in result["diagnostics"]["retrieved_chunk_ids"]]
    evidence, reasons = [], []
    for agency in agencies:
        item, reason = _resolve(field, [c for c in candidates if c["agency"] == agency])
        if item:
            evidence.append(item)
        else:
            reasons.append(f"missing_comparison_field:{agency}:{reason}")
    answer, text, _ = generate_answer(result["query"], analysis, evidence, not reasons, reasons)
    return {"answer": answer, "answer_text": text}
