"""Compare responses before and after changing just one side of a question."""

import json
from pathlib import Path

from eval.comparison_check.run import grade, summarize, verify_snapshot
from eval.comparison_transfer.run import ROOT, OUT, check_manifest, validate, predict

HERE = Path(__file__).resolve().parent
MODES = ("base", "binding", "veto")


def matched(rows, gold):
    if len(rows) != 24:
        raise ValueError("expected twelve matched pairs")
    changes = []
    for before, after in zip(rows[::2], rows[1::2], strict=True):
        if before[1:4] != after[1:4]:
            raise ValueError("question changed")
        changed = [i for i in (0, 1) if before[4 + i] != after[4 + i]]
        if len(changed) != 1:
            raise ValueError("one document must change")
        i = changed[0]
        if sum(a != b for a, b in zip(before[4 + i], after[4 + i], strict=True)) != 1:
            raise ValueError("must change one sentence")
        first, second = gold[before[0]], gold[after[0]]
        if first[1 - i][:2] != second[1 - i][:2] or (first[i][0] is None) == (second[i][0] is None):
            raise ValueError("expected one status flip")
        changes.append(i)
    return changes


def build():
    check_manifest(HERE / "policy.sha256", ROOT)
    check_manifest(HERE / "SHA256SUMS", HERE)
    rows = json.loads((HERE / "inputs.json").read_bytes())
    # Group structure, roles, abstention labels and pairing never enter the model.
    predictions = predict(rows, paired=True)
    gold = json.loads((HERE / "gold.json").read_bytes())
    validate(rows, gold)
    changes = matched(rows, gold)
    lines = [
        "| 방식 | 양 문서 | 정답 | 근거 일치 | 보류 위반 | 숫자 오확답 추정 | 답변 가능 오답 | 과잉 거절 | 두 질문 정답 | 변경 대상 정답 | 고정 대상 정답 |",
        "|" + "---|" * 11,
    ]
    scores = {}
    for mode in MODES:
        grades = []
        for row, r in zip(rows, predictions, strict=True):
            if r["id"] != row[0]:
                raise ValueError("row mismatch")
            g = grade(row, gold[row[0]], {**r[mode], "ranked": r["ranked"]})
            r[mode]["grade"] = g
            grades.append(g)
        pairs = list(zip(grades[::2], grades[1::2], strict=True))
        both = sum(a["exact"] and b["exact"] for a, b in pairs)

        def side_success(other):
            return sum(
                all(g["sides"][i ^ other]["correct"] for g in pair)
                for i, pair in zip(changes, pairs, strict=True)
            )

        totals = [f"{n}/{len(pairs)}" for n in (both, side_success(0), side_success(1))]
        lines.append("| " + " | ".join([mode, *summarize(grades), *totals]) + " |")
        scores[mode] = {
            "both": both,
            "sides": {
                (r["id"], s["target"]): s
                for r, g in zip(predictions, grades, strict=True)
                for s in g["sides"]
            },
        }

    def keys(mode, kind):
        return {key for key, v in scores[mode]["sides"].items() if v[kind]}

    wrong = keys("veto", "wrong_claim") | keys("veto", "unsafe")
    regressions = wrong - (keys("binding", "wrong_claim") | keys("binding", "unsafe"))
    lost = keys("base", "grounded") - keys("veto", "grounded")
    wins = (
        scores["veto"]["both"] > scores["binding"]["both"]
        and len(keys("veto", "grounded")) > len(keys("binding", "grounded"))
        and not regressions
    )
    decision = {
        "wrong_or_unsafe": sorted(wrong),
        "new_wrong_vs_binding": sorted(regressions),
        "lost_grounded_vs_base": sorted(lost),
        "passes_binding_gate": wins,
        "passes_base_gate": not lost and not wrong,
        "always_abstain_questions": sum(
            all(label[0] is None for label in labels) for labels in gold.values()
        ),
        "always_abstain_pairs": 0,
    }
    return {"runs": predictions, "decision": decision}, "\n".join(lines) + "\n"


def main():
    records, table = build()
    print(table, json.dumps(records["decision"], ensure_ascii=False, indent=2))
    verify_snapshot("paired-results.json", records)
    if (OUT / "paired-metrics.md").read_text(encoding="utf-8") != table:
        raise SystemExit("summary mismatch")
    print("OK · 12 matched pairs")


if __name__ == "__main__":
    main()
