import pytest

from rag_comparison_transfer import resolve_candidate

LOG = "접속 기록 보관 기간"
BUDGET = "사업 예산"


@pytest.mark.parametrize(
    "field,text",
    [
        (LOG, "접속 기록은 지우고 결제 자료는 4년간 보관한다."),
        (LOG, "접속 기록은 7일간 보관한다는 안이 기각됐다."),
        (LOG, "접속 기록은 4년간 보관한다. 단, 이 수치는 잠정치다."),
        (LOG, "접속 기록은 최소 7일간 보관한다."),
        (LOG, "접속 기록은 3~5일간 보관한다."),
        (BUDGET, "사업 예산 중 교육비는 880만원이다."),
        (BUDGET, "사업 예산은 3억 5000만원이다."),
        (BUDGET, "사업 예산은 56만원이다. 이 금액은 취소되었다."),
        (BUDGET, "본 사업 예산은 지난해 800만원이었다."),
    ],
)
def test_hold_unsupported(field, text):
    assert resolve_candidate(field, [{"text": text}])[0] is None


@pytest.mark.parametrize(
    "field,text",
    [
        (LOG, "접속 기록을 14일 동안 보관합니다."),
        (LOG, "접속 기록은 등록일로부터 8개월간 보관한다."),
        (BUDGET, "올해 사업 예산은 9,800만원으로 책정됐다."),
    ],
)
def test_complete_quote(field, text):
    source = {"chunk_id": "sample", "text": text}
    assert resolve_candidate(field, [source]) == (source, "bound")


def test_cross_form_conflict():
    docs = [{"text": "접속 기록 보관 기간은 1년이다."}, {"text": "접속 기록을 2년간 보관한다."}]
    assert resolve_candidate(LOG, docs) == (None, "conflict")
    assert resolve_candidate(LOG, docs[::-1]) == (None, "conflict")


def test_shared_candidates_and_no_hidden_conflict_lookup():
    from eval.comparison_transfer.run import predict

    case = [
        "case",
        "기관 A",
        "기관 B",
        LOG,
        ["접속 기록 보관 기간은 5일이다.", "접속 기록은 7일간 보관한다."],
        ["접속 기록 보관 기간은 2년이다."],
    ]
    full, tight, verified = predict([case])
    assert full["binding"]["answer"]["status"] == "partial"
    assert "conflict" in full["binding"]["answer_text"]
    assert tight["binding"]["answer"]["status"] == "supported"
    for run in [full, tight, verified]:
        for c in run["binding"]["answer"]["claims"]:
            ref = c["citations"][0]["chunk_id"]
            assert ref in run["ranked"]
            assert any(
                item["chunk_id"] == ref and c["support"] in item["text"]
                for item in run["binding"]["evidence"]
            )


def test_frozen_transfer_results():
    from eval.comparison_check.run import verify_snapshot
    from eval.comparison_transfer.run import report, OUT

    records, table = report()
    assert table == (OUT / "metrics.md").read_text()
    verify_snapshot("results.json", records)
