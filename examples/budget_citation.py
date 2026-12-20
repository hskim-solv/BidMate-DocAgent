"""Run with python -m examples.budget_citation from the repository root.

Offline, single-process demonstration for two fictional procurement notices.
The supported language is one exact budget sentence followed by one citation.
It deliberately falls back on paraphrases. The normal query path is unchanged.
"""

from copy import deepcopy
from dataclasses import dataclass
import os
import re
from unittest.mock import patch


LINE = re.compile(
    r"(?P<agency>합성기관[A-Z]+) 사업예산 총액 (?P<value>0|[1-9][0-9]*) 원\. \[(?P<chunk>[^\s\[\]]+)\]"
)


def check_citation(payload: dict, answer: dict, evidence: list[dict]) -> str:
    """Check the shown amount against one unambiguous extractive citation."""
    summary = payload.get("summary")
    match = LINE.fullmatch(summary.strip()) if isinstance(summary, str) else None
    if not match:
        return "unrecognized_form"
    agency, value, chunk = match.group("agency", "value", "chunk")
    if payload.get("used_chunk_ids") != [chunk]:
        return "display_metadata_mismatch"
    matches = [e for e in evidence if e.get("chunk_id") == chunk]
    if len(matches) != 1:
        return "reference_not_unique"
    source = matches[0]
    if source.get("agency") != agency:
        return "organization_mismatch"
    doc = source.get("doc_id")
    amount = f"사업예산 총액 {value} 원."
    if not isinstance(doc, str) or not doc.strip() or source.get("text") != amount:
        return "unverified_value"
    claims = [c for c in answer.get("claims") or [] if c.get("target") == agency]
    if len(claims) != 1 or claims[0].get("claim") != amount:
        return "claim_pair_mismatch"
    refs = claims[0].get("citations")
    if not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0], dict):
        return "claim_pair_mismatch"
    if (refs[0].get("doc_id"), refs[0].get("chunk_id")) != (doc, chunk):
        return "claim_pair_mismatch"
    return "pass"


@dataclass(frozen=True)
class Proposal:
    agency: str
    value: int
    shown: str
    declared: str
    budgets: tuple[tuple[str, int], ...] = (("A", 12500), ("B", 90000))
    paraphrase: bool = False


def trial(proposal: Proposal, *, guarded: bool) -> dict:
    """Exercise synthesis and the existing fallback with a deterministic stub."""
    docs = [
        dict(
            doc_id=key,
            title=f"합성기관{key} 입찰",
            agency=f"합성기관{key}",
            project=f"계획{key}",
            metadata={},
            sections=[dict(heading="예산", text=f"사업예산 총액 {amount} 원.")],
            source_path=f"{key}.txt",
        )
        for key, amount in proposal.budgets
    ]
    env = dict(
        BIDMATE_INDEX_BACKEND="memory",
        BIDMATE_SYNTHESIS_BACKEND="stub",
        BIDMATE_TRACE_BACKEND="none",
        BIDMATE_TRACE_FULL="0",
        BIDMATE_ORCHESTRATOR="direct",
        BIDMATE_PLANNER_BACKEND="static",
        BIDMATE_QUERY_EXPANSION_BACKEND="static",
        LANGCHAIN_TRACING_V2="false",
        LANGSMITH_TRACING="false",
        HF_HUB_OFFLINE="1",
    )
    with patch.dict(os.environ, env):
        import rag_core
        import rag_synthesis

        index = rag_core.build_index_payload_from_documents(
            docs, source_dir="synthetic", embedding_backend="hashing"
        )
        chunks = index["chunks"]
        ids = {chunk["doc_id"]: chunk["chunk_id"] for chunk in chunks}
        if (
            len(chunks) != 2
            or set(ids) != {"A", "B"}
            or len(set(ids.values())) != 2
            or not all(ids.values())
        ):
            raise ValueError("Expected one distinct chunk per fictional notice")
        shown = ids.get(proposal.shown, "unknown")
        declared = [ids.get(proposal.declared, "unknown")] if proposal.declared else []
        subject = f"합성기관{proposal.agency}"
        line = (
            f"{subject}의 사업예산은 {proposal.value}원입니다. [{shown}]"
            if proposal.paraphrase
            else f"{subject} 사업예산 총액 {proposal.value} 원. [{shown}]"
        )
        payload = dict(summary=line, used_chunk_ids=declared)
        observations = []

        def synthesize(*, answer, evidence, **_):
            reason = check_citation(payload, answer, evidence) if guarded else "baseline"
            observations.append((reason, deepcopy(answer)))
            if guarded and reason != "pass":
                # Trigger the existing empty_summary path without dropping claims.
                return {"summary": "", "used_chunk_ids": []}
            return payload.copy()

        with patch.dict(rag_synthesis._BACKENDS, {"stub": synthesize}, clear=True):
            response = rag_core.run_rag_query(
                index,
                "사업예산 총액은?",
                pipeline="agentic_full_llm",
                verifier_retry=True,
                retrieval_backend="dense",
                rerank_cross_encoder=False,
            )
    if len(observations) != 1:
        raise RuntimeError("Expected exactly one invocation of the local stub")
    reason, original = observations[0]
    meta = response["diagnostics"]["synthesis"]
    return dict(
        accepted=not meta["fell_back"],
        fallback=meta.get("fallback_reason"),
        reason=reason,
        proposed=payload,
        original=original,
        answer=response["answer"],
        rendered=response["answer_text"],
        chunk_ids=ids,
    )


if __name__ == "__main__":
    # The amount belongs to A. The cited chunk is retrieved, but belongs to B.
    example = Proposal("A", 12500, "B", "B")
    for guarded in (False, True):
        result = trial(example, guarded=guarded)
        print(result["reason"], result["fallback"], result["rendered"], sep="\n")
