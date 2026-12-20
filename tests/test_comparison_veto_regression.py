import pytest

from rag_comparison_veto import _check_claim

LOG = "접속 기록 보관 기간"
BUDGET = "사업 예산"


def check(field, text, other=None, ref="X"):
    quote = text.split(". ")[0].rstrip(".") + "."
    claims = [
        {
            "target": "기관",
            "claim": quote,
            "support": text,
            "citations": [dict(agency="기관", doc_id="D", chunk_id=ref)],
        }
    ]
    source = [dict(chunk_id="X", doc_id="D", text=text)]
    if other:
        source.append(dict(chunk_id="Y", doc_id="D", text=other))
    return _check_claim(field, "기관", claims, source)


@pytest.mark.parametrize(
    "field,text",
    [
        (BUDGET, "교육 부문의 총예산은 200만원이다. 전체 사업비는 미정이다."),
        (BUDGET, "참고로 지난해 사업 예산은 900만원이다."),
        (BUDGET, "사업 예산 중 교육비는 880만원이다."),
        (BUDGET, "사업 예산은 3억 5000만원이다."),
        (LOG, "접속 기록은 30일간 보관한다. 해당 조항은 폐지되었다."),
        (LOG, "접속 기록은 10일간 보관한다는 안이 기각됐다."),
        (LOG, "접속 기록은 2~3일간 보관한다."),
        (LOG, "접속 기록은 지우고 결제 자료는 4년간 보관한다."),
    ],
)
def test_veto_unsupported(field, text):
    assert check(field, text)[0] is None


def test_verify_citation_and_context():
    text = "접속 기록은 생성 후 20일 동안 보관합니다."
    assert check(LOG, text)[1] == "kept"
    assert check(LOG, text, ref="bad")[1] == "source_mismatch"
    assert check(LOG, text, "접속 기록 보관 기간은 12일이다.")[1] == "conflict"
    assert check(BUDGET, "사업 예산은 1250만원으로 확정하였다.")[1] == "kept"


def test_matched_challenge_is_stateless():
    import json
    from eval.comparison_check.run import verify_snapshot
    from eval.comparison_transfer.paired.run import build, HERE, OUT, predict

    records, table = build()
    assert table == (OUT / "paired-metrics.md").read_text()
    verify_snapshot("paired-results.json", records)
    rows = json.loads((HERE / "inputs.json").read_bytes())
    reverse = predict(rows[::-1], paired=True)
    for original, replayed in zip(records["runs"], reversed(reverse), strict=True):
        assert original["id"] == replayed["id"]
        assert original["ranked"] == replayed["ranked"]
        for mode in ("base", "binding", "veto"):
            assert original[mode]["answer"] == replayed[mode]["answer"]


def test_invalid_matched_pair_rejected():
    from eval.comparison_transfer.paired.run import matched

    row = ["1", "a", "b", "사업 예산", ["예산 미정"], ["예산 미정"]]
    with pytest.raises(ValueError, match="one document"):
        matched([row] * 24, {})
