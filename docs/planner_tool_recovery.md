# 도구 선택이 실패한 뒤에도 근거 있는 답을 돌려줄 수 있을까?

공개 합성 문서에서 AI가 구현하고 실행한 회귀 실험이다. 실제 모델 호출·사용자 평가·운영 배포·개발자 본인 재현은 포함하지 않았다.

## 한 질문을 따라가기

[기관 A 문서](../eval/fixtures/smoke_rfp/raw/rfp_agency_a_ai_quality.json)의 AI 요구사항에는 권한 변경 기록과 로그 추적이 있다. “기관 A의 보안 통제 요구사항은?”을 물은 뒤 모의 SDK에 시간 초과를 주면 정적 계획은 만들어졌다. 그러나 기준 [c1c68b9](https://github.com/hskim-solv/BidMate-DocAgent/tree/c1c68b91227d5707bd15ca7eb3abf12ee8da2f68)에서 검색 도구는 질의 인수를 빠뜨렸다. 실제 반환값도 후보 목록인데 두 값으로 풀려고 했다. 이 오류가 빈 검색 결과로 처리돼 기본 반복 한도 다섯 번을 소진했다. 별도로 검증 도구의 인수와 최종 답변에 전달할 검증 상태도 맞지 않았다.

이제 [계획기](../rag_planner.py)가 단일 호출의 완료 신호와 [도구 명세](../rag_agent_tools.py)를 확인한다. 시간 초과와 잘못된 선택은 정적 계획으로 돌아간다. [ReAct 루프](../rag_graph_react.py)는 정적 계획을 한 번 실행하고 검증한 근거만 넘긴다. 두 단계 도구 선택에서는 실제 검색된 청크 ID를 다음 차례에 전달한다. 없는 ID를 섞으면 보류한다. 전송이 차단된 경우 SDK 객체를 만들지 않는다.

| 검사 | 기준 | 변경 후 |
| --- | ---: | ---: |
| [계획 응답과 전송 경계](../tests/test_planner_tool_response.py) | 7/26 통과 | 26/26 통과 |
| [실제 LangGraph 검색과 검증](../tests/test_react_tool_execution.py) | 0/7 통과 | 7/7 통과 |
| 정적 agent_react에서 답할 수 있는 공개 질문 | 0/4 정답 | 4/4 정답 |
| 정적 agent_react에서 근거가 없는 공개 질문 | 1/1 보류 | 1/1 보류 |

세부 테스트는 SDK만 모의 처리했다. 정상 도구 선택, 시간 초과, 도구 블록 없음은 각각 한 번, private_local은 0번 모의 호출했다. 실제 SDK 내부 재시도는 측정하지 않았다. 필터 내부의 값은 검사하지 않는다. 빈 ID 목록은 형식상 허용되지만 근거 검증을 통과하지 못한다.

## 재현

Python 3.12.16, pytest 9.2.0, NumPy 2.4.6, PyYAML 6.0.3, LangGraph 1.3.5, Chroma 1.5.9, rank-bm25 0.2.2, bm25s 0.3.17을 사용했다. 저장소 루트에서 외부 전송 설정과 키가 없는 환경으로 실행한다.

```bash
python -m pytest --noconftest -q tests/test_planner_tool_response.py tests/test_react_tool_execution.py
python -m pytest --noconftest -q tests/test_{planner_protocol,agent_react_planner,agent_react,agent_tools,external_payload_boundary}_regression.py
BIDMATE_PLANNER_BACKEND=static BIDMATE_SYNTHESIS_BACKEND=stub EMBEDDING_BACKEND=hashing make smoke
python - <<'PY'
import json
with open("reports/eval_summary.json") as f:
    runs = json.load(f)["ablation"]["runs"]
row = next(r for r in runs if r["name"] == "agent_react")
print(row["num_predictions"], row["accuracy"], row["abstention_outcomes"]["correct_refusal"])
PY
```

기대 결과는 신규 33건, 관련 기존 97건 통과와 마지막 출력 `5 1.0 1`이다. LangGraph가 없으면 통합 검사 7건이 생략된다. 스모크 검사는 원본과 변경본 모두 종료 코드 0을 반환할 수 있으므로 세부 행을 직접 대조한다.

## 검토 질문과 10분 실습

- **왜 기존 검사가 놓쳤나?** 오류를 삼킨 뒤 빈 목록을 반환해도 형식 검사가 통과했다. 새 검사는 최종 답변의 인용까지 본다.
- **모델이 실제로 적절한 도구를 골랐나?** 선택 응답은 합성했다. 여기서 확인한 범위는 그 선택을 받거나 거부한 이후의 동작이다.
- **다른 문서에서도 정답이 늘었나?** 기존 공개 문서 5개에 질문 5개를 반복했다. 별도 평가 집합에서의 성능은 미확인이다.

통합 검사에서 정상 ID에 `missing`을 추가하기 전후로 예상 상태를 적고 `-k only_verified_ids`를 실행한다. 이어서 검색 후 반복 한도를 1로 줄였을 때 검증하지 못한 자료로 확답하지 않는지 확인한다.
