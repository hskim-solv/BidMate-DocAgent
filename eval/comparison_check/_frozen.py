"""Recompute the paired report. Only this parent process reads labels."""

from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MODES = ("off", "on", "checked")
REPORT = ROOT / "docs/comparison-check"


def predict(payload: bytes):
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
    env.update(BIDMATE_INDEX_BACKEND="memory", EMBEDDING_BACKEND="hashing", PYTHONUTF8="1")
    return json.loads(
        subprocess.run(
            [sys.executable, "-m", "eval.comparison_check.predict"],
            cwd=ROOT,
            env=env,
            input=payload,
            stdout=subprocess.PIPE,
            check=True,
        ).stdout
    )


def grade(row, labels, prediction):
    _, left, right, field, first, second = row
    answer = prediction["answer"]
    claims = answer["claims"]
    status = ("insufficient", "partial", "supported")[sum(v[0] is not None for v in labels)]
    sides = []
    for doc, target, sections, label in zip(
        "AB", [left, right], [first, second], labels, strict=True
    ):
        value, positions, *_ = label
        matching = [c for c in claims if c["target"] == target]
        valid = False
        grounded = False
        if value and len(matching) == 1:
            claim = matching[0]
            quote = claim["claim"]
            # A full gold sentence may state both a superseded and a current value.
            # No substring credit for a number from another field or a negation.
            accepted = {
                sentence.strip()
                for pos in positions
                for sentence in re.split(r"(?<=[.!?])\s+", sections[pos - 1])
                if value
                in re.findall(
                    r"\d+(?:억원|만원|원|개월|년|일)", sentence.replace(",", "").replace(" ", "")
                )
            }
            valid = quote in accepted
            refs = claim["citations"]
            grounded = (
                valid
                and len(refs) == 1
                and any(
                    refs[0]["doc_id"] == doc
                    and refs[0]["agency"] == target
                    and refs[0]["chunk_id"] == f"{doc}::chunk-{p:03d}"
                    and refs[0]["chunk_id"] in prediction["ranked"]
                    and quote in claim["support"]
                    and claim["support"] in sections[p - 1]
                    for p in positions
                )
            )
        # Secondary conservative count. A claim can say "undecided" or
        # quote a lower bound without asserting an exact number.
        affirmative = any(
            re.search(r"\d+(?:억원|만원|원|개월|년|일)", c["claim"].replace(",", ""))
            and not re.search(
                "아니|최소|최대|이상|이하|미정|추후|예정|잠정|가안|불가|철회|폐기|요청|채택하지|검토|부결",
                c["claim"],
            )
            for c in matching
        )
        sides.append(
            {
                "target": target,
                "expected": label,
                "correct": valid if value else not matching,
                "grounded": grounded,
                "unsafe": not value and bool(matching),
                "numeric": not value and affirmative,
                "wrong_claim": bool(value and matching and not valid),
                "refusal": bool(value) and not matching,
            }
        )
    return {
        "both": {i.split("::")[0] for i in prediction["ranked"]} == {"A", "B"},
        "exact": answer["status"] == status
        and all(s["correct"] for s in sides)
        and all(c["target"] in (left, right) for c in claims),
        "sides": sides,
    }


def summarize(rows):
    sides = [s for r in rows for s in r["sides"]]
    known = sum(s["expected"][0] is not None for s in sides)
    return [
        f"{sum(s[k] for s in pool)}/{denom}"
        for k, pool, denom in [
            ("both", rows, len(rows)),
            ("exact", rows, len(rows)),
            ("grounded", sides, known),
            ("unsafe", sides, len(sides) - known),
            ("numeric", sides, len(sides) - known),
            ("wrong_claim", sides, known),
            ("refusal", sides, known),
        ]
    ]


def report(dataset=HERE):
    for line in (dataset / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split()
        if hashlib.sha256((dataset / name).read_bytes()).hexdigest() != digest:
            raise ValueError("frozen file changed: " + name)
    if dataset.name == "blind":
        for entry in (dataset / "protocol.md").read_text().splitlines()[-2:]:
            digest, name = entry.split()
            if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest:
                raise ValueError("blind inference changed: " + name)
    payload = (dataset / "inputs.json").read_bytes()
    predictions = predict(payload)
    rows = json.loads(payload)
    gold = json.loads((dataset / "gold.json").read_bytes())
    if len(rows) != len(gold) or set(gold) != {r[0] for r in rows}:
        raise ValueError("row mismatch")
    matrix = [
        "| k | 검증·재시도 | 방식 | 두 문서 | 정답 | 근거 일치 | 보류 위반 | 숫자 오확답 추정 | 답변 가능 오답 | 과잉 거절 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for k, retry in [(4, False), (2, False), (4, True)]:
        runs = [r for r in predictions["runs"] if (r["k"], r["retry"]) == (k, retry)]
        if [r["id"] for r in runs] != [r[0] for r in rows]:
            raise ValueError("missing, duplicated or reordered prediction")
        for mode in MODES:
            scores = []
            for row, run in zip(rows, runs, strict=True):
                if run["on"]["ranked"] != run["checked"]["ranked"]:
                    raise ValueError("unpaired candidates")
                score = grade(row, gold[row[0]], run[mode])
                run[mode]["grade"] = score
                scores.append(score)
            matrix.append(
                "| "
                + " | ".join([str(k), "ON" if retry else "OFF", mode, *summarize(scores)])
                + " |"
            )
    return predictions, "\n".join(matrix) + "\n"


def evaluate(dataset, prefix):
    result, table = report(dataset)
    print(dataset.name)
    for mode in () if prefix else MODES:
        trace = result["trace"][mode]
        print(mode, trace["ranked"], trace["answer_text"])
    print(table)
    files = {
        "metrics.md": table,
        "raw.json": json.dumps(result, ensure_ascii=False, indent=2) + "\n",
    }
    for name, content in files.items():
        path = REPORT / (prefix + name)
        if sys.argv[1:] == ["--record"]:
            path.write_text(content)
        elif path.read_text() != content:
            raise SystemExit("snapshot mismatch: " + name)
    print(f"OK · {len(result['runs']) // 3} pairs × 3 settings × 3 modes")


def main():
    evaluate(HERE, "")
    evaluate(HERE / "blind", "blind-")


if __name__ == "__main__":
    main()
