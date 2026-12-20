"""Exercise the public /query contract with deliberately misbound model output."""

from __future__ import annotations

import json
from itertools import permutations
import shutil
import socket
import subprocess
import threading
import time

import pytest
from fastapi.testclient import TestClient
from starlette.datastructures import State

import rag_synthesis
from api.main import app
from rag_core import build_index_payload_from_documents

QUERY = "기관 A와 기관 B의 감사 기록 보관 기간을 비교해줘."
IDS = ["A::chunk-001", "B::chunk-001"]
LEFT = "기관 A의 감사 기록 보관 기간은 17개월이다 [A::chunk-001]."
RIGHT = "기관 B의 감사 기록 보관 기간은 32개월이다 [B::chunk-001]."
VALID = f"{LEFT} {RIGHT}"
SWAPPED = (
    "기관 A의 감사 기록 보관 기간은 17개월이다 [B::chunk-001]. "
    "기관 B의 감사 기록 보관 기간은 32개월이다 [A::chunk-001]."
)
BASE = "기관 A: 감사 기록 보관 기간은 17개월이다. 기관 B: 감사 기록 보관 기간은 32개월이다."


def index(second=32):
    docs = [
        dict(
            doc_id=doc,
            agency=f"기관 {doc}",
            title=f"공고 {doc}",
            source_path=f"{doc}.json",
            sections=[dict(heading="기준", text=f"감사 기록 보관 기간은 {months}개월이다.")],
        )
        for doc, months in (("A", 17), ("B", second))
    ]
    return build_index_payload_from_documents(
        docs, source_dir="fixture", embedding_backend="hashing"
    )


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("BIDMATE_INDEX_BACKEND", "memory")
    monkeypatch.setenv("BIDMATE_SYNTHESIS_BACKEND", "stub")
    monkeypatch.setattr(
        app, "state", State(dict(index=index(), default_pipeline="agentic_full_llm"))
    )
    # No application startup. It would load an on-disk index instead.
    instance = TestClient(app, raise_server_exceptions=False)
    yield instance
    instance.close()


def post(client, monkeypatch, summary, declared):
    def model(**kwargs):
        return {"summary": summary, "used_chunk_ids": declared}

    monkeypatch.setitem(rag_synthesis._BACKENDS, "stub", model)
    response = client.post("/query", json={"query": QUERY})
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize(
    "summary,declared,reason",
    [
        (VALID, IDS, None),
        (f"{RIGHT} {LEFT}", IDS[::-1], None),
        (
            "기관 A: 감사 기록 보관 기간은 17개월이다. [A::chunk-001]\n"
            "기관 B: 감사 기록 보관 기간은 32개월이다. [B::chunk-001]",
            IDS,
            None,
        ),
        (SWAPPED, IDS, "comparison_citation_mismatch"),
        (VALID.replace("17개월", "32개월"), IDS, "comparison_citation_mismatch"),
        (VALID.replace("B::", "A::"), IDS, "comparison_citation_mismatch"),
        (VALID + " 따라서 두 기관 모두 17개월이다.", IDS, "comparison_citation_mismatch"),
        (VALID, IDS[:1], "comparison_citation_mismatch"),
        (VALID, [*IDS, IDS[0]], "comparison_citation_mismatch"),
        (VALID.replace("A::", "Q::"), IDS, "comparison_citation_mismatch"),
        (VALID, [], "comparison_citation_mismatch"),
        (LEFT, IDS, "comparison_citation_mismatch"),
        (VALID, ["Q::chunk-001"], "unauthorized_chunk_ids:Q::chunk-001"),
    ],
    ids=[
        "valid",
        "reverse",
        "verbatim",
        "swap",
        "wrong-value",
        "duplicate",
        "extra-text",
        "missing-declaration",
        "duplicate-declaration",
        "hidden-unknown",
        "empty",
        "missing-clause",
        "declared-unknown",
    ],
)
def test_comparison_placement(client, monkeypatch, summary, declared, reason):
    result = post(client, monkeypatch, summary, declared)
    answer = result["answer"]
    meta = result["diagnostics"]["synthesis"]
    assert answer["status"] == "supported"
    assert [(c["target"], c["citations"][0]["doc_id"]) for c in answer["claims"]] == [
        ("기관 A", "A"),
        ("기관 B", "B"),
    ]
    assert meta["fell_back"] is (reason is not None)
    assert meta["fallback_reason"] == reason
    expected = BASE if reason else summary
    assert answer["summary"] == expected
    assert result["answer_text"].startswith(expected + "\n")
    assert "기관 A: 감사 기록 보관 기간은 17개월이다. [A::chunk-001]" in result["answer_text"]
    assert "기관 B: 감사 기록 보관 기간은 32개월이다. [B::chunk-001]" in result["answer_text"]


def test_same_values_are_not_interchangeable(client, monkeypatch):
    app.state.index = index(second=17)
    for text, should_fallback in [(VALID, False), (SWAPPED, True)]:
        result = post(client, monkeypatch, text.replace("32개월", "17개월"), IDS)
        assert result["diagnostics"]["synthesis"]["fell_back"] is should_fallback


def test_unchanged_stub_summary(client):
    result = client.post("/query", json={"query": QUERY}).json()
    assert result["answer"]["summary"] == BASE
    assert result["diagnostics"]["synthesis"]["fell_back"] is False


def test_partial_must_keep_missing_target(client, monkeypatch):
    original = client.post("/query", json={"query": QUERY}).json()
    answer = dict(
        original["answer"],
        status="partial",
        claims=original["answer"]["claims"][:1],
        summary="기관 B 근거 부족",
        insufficiency={"missing_targets": ["기관 B"]},
    )
    monkeypatch.setitem(
        rag_synthesis._BACKENDS, "stub", lambda **kw: {"summary": LEFT, "used_chunk_ids": IDS[:1]}
    )
    updated, meta = rag_synthesis.synthesize_answer(
        QUERY, {"query_type": "comparison"}, answer, original["evidence"], backend="stub"
    )
    assert updated is None and meta["fallback_reason"] == "comparison_citation_mismatch"


@pytest.mark.skipif(not shutil.which("node"), reason="optional Node.js 18+ integration")
def test_node_reads_real_http_response(client, monkeypatch):
    import uvicorn

    samples = iter([VALID, SWAPPED])
    monkeypatch.setitem(
        rag_synthesis._BACKENDS,
        "stub",
        lambda **kw: {"summary": next(samples), "used_chunk_ids": IDS},
    )
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
    with socket.create_server(("127.0.0.1", 0)) as sock:
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            until = time.monotonic() + 5
            while not server.started and time.monotonic() < until:
                time.sleep(0.01)
            assert server.started
            cmd = [
                "node",
                "--input-type=module",
                "-e",
                """
const rows = [];
for (let i = 0; i < 2; i++) {
  const res = await fetch(process.argv[1], {
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({query:process.argv[2]})
  });
  if (!res.ok) throw Error(String(res.status));
  const {answer, answer_text, diagnostics} = await res.json();
  if (!answer_text.startsWith(answer.summary)) throw Error('inconsistent output');
  rows.push([answer.summary, diagnostics.synthesis.fell_back]);
}
console.log(JSON.stringify(rows));
""",
                f"http://127.0.0.1:{sock.getsockname()[1]}/query",
                QUERY,
            ]
            output = subprocess.check_output(cmd, text=True, timeout=15)
            print(output.strip())
            assert json.loads(output) == [[VALID, False], [BASE, True]]
        finally:
            server.should_exit = True
            worker.join(timeout=5)
            assert not worker.is_alive()


def test_three_document_cross_product(client, monkeypatch):
    """All 6 sentence orders times 6 source assignments. Two values coincide."""
    facts = [("실습 가람원", "s9", 63), ("실습 나래원", "q4", 85), ("실습 다온원", "w7", 63)]
    docs = [
        dict(
            doc_id=doc,
            agency=org,
            title=org + " 합성 공고",
            source_path=doc + ".json",
            sections=[dict(heading="수행", text=f"계약 수행 기간은 착수일부터 {days}일이다.")],
        )
        for org, doc, days in facts
    ]
    app.state.index = build_index_payload_from_documents(
        docs, source_dir="fixture", embedding_backend="hashing"
    )
    query = "실습 가람원과 실습 나래원, 실습 다온원의 계약 수행 기간을 비교해줘."
    ids = [doc + "::chunk-001" for _, doc, _ in facts]
    original = client.post("/query", json={"query": query, "pipeline": "agentic_full"}).json()
    assert original["answer"]["status"] == "supported"
    assert len(original["answer"]["claims"]) == len(facts)
    approved = rejected = 0
    for order in permutations(range(3)):
        for assignment in permutations(range(3)):
            text = " ".join(
                f"{facts[i][0]}: 계약 수행 기간은 착수일부터 {facts[i][2]}일이다. [{ids[j]}]"
                for i, j in zip(order, assignment, strict=True)
            )
            monkeypatch.setitem(
                rag_synthesis._BACKENDS,
                "stub",
                lambda summary=text, **kw: {"summary": summary, "used_chunk_ids": ids},
            )
            result = client.post("/query", json={"query": query}).json()
            assert result["answer"]["claims"] == original["answer"]["claims"]
            if order == assignment:
                approved += int(result["answer"]["summary"] == text)
            else:
                rejected += int(
                    result["answer_text"] == original["answer_text"]
                    and result["answer"]["summary"] == original["answer"]["summary"]
                    and result["diagnostics"]["synthesis"]["fell_back"]
                )
    print(f"correct kept {approved}/6, wrong replaced {rejected}/30")
    assert (approved, rejected) == (6, 30)


@pytest.mark.parametrize("mismatch", ["duplicate", "agency", "doc_id"])
def test_ambiguous_source_never_allows_a_rewrite(client, monkeypatch, mismatch):
    result = client.post("/query", json={"query": QUERY, "pipeline": "agentic_full"}).json()
    evidence = result["evidence"]
    if mismatch == "duplicate":
        evidence.append(dict(evidence[0], doc_id="unrelated"))
    else:
        evidence[0][mismatch] = "unrelated"
    monkeypatch.setitem(
        rag_synthesis._BACKENDS, "stub", lambda **kw: {"summary": VALID, "used_chunk_ids": IDS}
    )
    updated, meta = rag_synthesis.synthesize_answer(
        QUERY, {"query_type": "comparison"}, result["answer"], evidence, backend="stub"
    )
    assert updated is None and meta["fallback_reason"] == "comparison_citation_mismatch"


def test_bad_declaration_type_does_not_turn_into_http_500(client, monkeypatch):
    result = post(client, monkeypatch, VALID, 5)
    assert result["answer"]["summary"] == BASE
    assert result["diagnostics"]["synthesis"]["fallback_reason"] == "invalid_used_chunk_ids"


def test_valid_paraphrase_loses_style_but_preserves_original_facts(client, monkeypatch):
    concise = "기관 A 보관 기간 17개월 [A::chunk-001]. 기관 B 보관 기간 32개월 [B::chunk-001]."
    result = post(client, monkeypatch, concise, IDS)
    assert result["diagnostics"]["synthesis"]["fallback_reason"] == "comparison_citation_mismatch"
    assert result["answer"]["summary"] == BASE
    assert result["answer"]["status"] == "supported"


@pytest.mark.parametrize("declared", ["AB", {"A": False, "B": True}, ["A", "B"]])
def test_model_adapter_keeps_declared_id_types(monkeypatch, declared):
    """A string or a mapping must not turn into an apparent array of IDs."""
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock

    model = Mock()
    model.return_value.chat.completions.create.return_value = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=json.dumps(
                        {
                            "summary": "A: 1일 [A] B: 5일 [B]",
                            "used_chunk_ids": declared,
                        }
                    )
                )
            )
        ]
    )
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=model))
    monkeypatch.setenv(rag_synthesis.ENV_BASE_URL, "http://127.0.0.1:1")
    monkeypatch.setenv(rag_synthesis.ENV_API_KEY, "local-test")
    monkeypatch.setenv(rag_synthesis.ENV_MODEL, "test")
    claims = [
        {"target": k, "claim": term, "citations": [{"chunk_id": k, "doc_id": k}]}
        for k, term in [("A", "1일"), ("B", "5일")]
    ]
    output, meta = rag_synthesis.synthesize_answer(
        "두 기관의 기간을 비교해줘",
        {"query_type": "comparison"},
        {"summary": "원문", "claims": claims, "status": "supported"},
        [{"agency": k, "chunk_id": k, "doc_id": k} for k in "AB"],
        backend=rag_synthesis.LOCAL_OPENAI_BACKEND,
    )
    model.return_value.chat.completions.create.assert_called_once()
    if isinstance(declared, list):
        assert output and not meta["fell_back"]
    else:
        assert output is None
        assert meta["fallback_reason"] == "invalid_used_chunk_ids"
