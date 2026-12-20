"""Replay only the transfer study. Recreate the baseline from public inputs before scoring."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from eval.comparison_check.run import HERE as PREVIOUS, grade, summarize, verify_snapshot, replay

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = ROOT / "docs/comparison-transfer"
MODES = ("base", "strict", "binding")
HEADER = [
    "| 자료 | k | 검증·재시도 | 방식 | 양 문서 | 정답 | 근거 일치 | 보류 위반 | 숫자 오확답 추정 | 답변 가능 오답 | 과잉 거절 |",
    "|" + "---|" * 11,
]


def check_manifest(file, root):
    for line in file.read_text().splitlines():
        digest, name = line.split()
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"frozen file mismatch: {name}")


def predict(rows, development=False, *, paired=False):
    # The child only needs public inputs. Refuse reference-file reads even via imports.
    launch = """
import runpy,sys
def deny(event,args):
    if event=='open' and str(args[0]).endswith(('.json','.md','.jsonl')):
        raise RuntimeError('unexpected reference read: '+str(args[0]))
sys.addaudithook(deny)
runpy.run_module(sys.argv.pop(1),run_name='__main__')
"""
    env = {
        "PATH": os.environ["PATH"],
        "BIDMATE_INDEX_BACKEND": "memory",
        "EMBEDDING_BACKEND": "hashing",
        "PYTHONUTF8": "1",
    }
    module = "eval.comparison_transfer.paired.infer" if paired else "eval.comparison_transfer.infer"
    cmd = [sys.executable, "-c", launch, module]
    if development:
        cmd.append("--dev")
    return json.loads(
        subprocess.run(
            cmd,
            cwd=ROOT,
            env=env,
            check=True,
            input=json.dumps(rows).encode(),
            stdout=subprocess.PIPE,
        ).stdout
    )


def validate(rows, gold):
    if len(rows) != len(gold) or {r[0] for r in rows} != set(gold):
        raise ValueError("non-unique or missing key")
    for key, left, right, field, *sections in rows:
        if left == right or len(sections) != 2:
            raise ValueError(key)
        for source, label in zip(sections, gold[key], strict=True):
            value, positions, *why = label
            if not positions or not all(1 <= p <= len(source) for p in positions):
                raise ValueError(f"invalid source in {key}")
            if value is None and not why:
                raise ValueError(f"missing abstention reason in {key}")
            if value is not None and not any(
                value in source[p - 1].replace(",", "").replace(" ", "") for p in positions
            ):
                raise ValueError(f"unsupported value in {key}")


def decisions(runs):
    def sides(mode):
        return {(r["id"], s["target"]): s for r in runs for s in r[mode]["grade"]["sides"]}

    new = sides("binding")
    strict = sides("strict")
    base = sides("base")

    def count(mapping, key):
        return sum(s[key] for s in mapping.values())

    def exact(mode):
        return sum(r[mode]["grade"]["exact"] for r in runs)

    lost = [key for key, old in strict.items() if old["correct"] and not new[key]["correct"]]
    bad = [key for key, s in new.items() if s["wrong_claim"] or s["unsafe"]]
    beats_strict = (
        not lost
        and not bad
        and exact("binding") > exact("strict")
        and count(new, "grounded") > count(strict, "grounded")
        and count(new, "refusal") < count(strict, "refusal")
    )
    return {
        "strict_correct_sides_lost": lost,
        "binding_unsafe_or_wrong": bad,
        "base_grounded_sides_lost": [
            key for key, s in base.items() if s["grounded"] and not new[key]["grounded"]
        ],
        "binding_overrefusals": [key for key, s in new.items() if s["refusal"]],
        "always_abstain_exact": sum(
            all(s["expected"][0] is None for s in r["base"]["grade"]["sides"]) for r in runs
        ),
        "passes_strict_gate": beats_strict,
        "passes_base_gate": beats_strict
        and count(new, "grounded") >= count(base, "grounded")
        and not count(new, "numeric"),
    }


def trial(dataset, tag, dev=False):
    check_manifest(dataset / "SHA256SUMS", dataset)
    rows = json.loads((dataset / "inputs.json").read_bytes())
    runs = predict(rows, dev)
    gold = json.loads((dataset / "gold.json").read_bytes())
    validate(rows, gold)
    if dev:
        old = replay(dataset, "blind-" if dataset.name == "blind" else "")[0]["runs"]
        old = {r["id"]: r for r in old if r["k"] == 4 and not r["retry"]}
        for r in runs:
            if r["ranked"] != old[r["id"]]["on"]["ranked"] or r["query"] != old[r["id"]]["query"]:
                raise ValueError("prior candidate set or question changed")
    settings = [(4, False)] if dev else [(4, False), (2, False), (4, True)]
    if len(runs) != len(rows) * len(settings):
        raise ValueError("unexpected run count")
    lines = []
    for k, retry in settings:
        group = [r for r in runs if (r["k"], r["retry"]) == (k, retry)]
        if [r["id"] for r in group] != [r[0] for r in rows]:
            raise ValueError("incomplete trial")
        for mode in ("binding",) if dev else MODES:
            for row, r in zip(rows, group, strict=True):
                result = r[mode]
                result["grade"] = grade(row, gold[r["id"]], {**result, "ranked": r["ranked"]})
            counts = summarize([r[mode]["grade"] for r in group])
            lines.append(
                "| " + " | ".join([tag, str(k), "ON" if retry else "OFF", mode, *counts]) + " |"
            )
    return runs, lines


def report():
    check_manifest(HERE / "policy.sha256", ROOT)
    records = {}
    lines = HEADER.copy()
    for tag, dataset, dev in [
        ("개발 12", PREVIOUS, True),
        ("개발 8", PREVIOUS / "blind", True),
        ("독립", HERE, False),
    ]:
        runs, summary = trial(dataset, tag, dev)
        records[tag] = runs
        lines.extend(summary)
    primary = [r for r in records["독립"] if r["k"] == 4 and not r["retry"]]
    records["primary_decision"] = decisions(primary)
    return records, "\n".join(lines) + "\n"


def main():
    records, table = report()
    print(table)
    print(json.dumps(records["primary_decision"], ensure_ascii=False, indent=2))
    verify_snapshot("results.json", records)
    if (OUT / "metrics.md").read_text(encoding="utf-8") != table:
        raise SystemExit("summary mismatch")
    print("OK · frozen comparison transfer")


if __name__ == "__main__":
    main()
