"""Replay the original judge without distributing prediction logs."""

from __future__ import annotations

import hashlib
import json

from ._frozen import HERE, MODES, REPORT, grade, predict, report, summarize

__all__ = ["HERE", "grade", "predict", "replay", "report", "summarize", "verify_snapshot"]


def verify_snapshot(name, records):
    manifest = (HERE / "published.sha256").read_text(encoding="utf-8")
    hashes = {key: digest for digest, key in (line.split() for line in manifest.splitlines())}
    data = json.dumps(
        records, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    if hashlib.sha256(data).hexdigest() != hashes[name]:
        raise ValueError(f"prediction or score drift: {name}")


def replay(dataset, prefix):
    records, table = report(dataset)
    verify_snapshot(prefix + "raw.json", records)
    if table != (REPORT / (prefix + "metrics.md")).read_text(encoding="utf-8"):
        raise ValueError("summary drift")
    return records, table


if __name__ == "__main__":
    for directory, label in [(HERE, ""), (HERE / "blind", "blind-")]:
        records, table = replay(directory, label)
        print(directory.name, table, sep="\n")
        if not label:
            for method in MODES:
                row = records["trace"][method]
                print(method, row["ranked"], row["answer_text"])
