"""
Usage:
    python scripts/compare_benchmarks.py bench_v1.json bench_v2.json

Diffs two JSON reports produced by scripts/run_benchmark.py --out, and
prints the delta in accuracy, per-tier precision/recall/F1, false-
positive rate, false-negative rate, and uncertain (RISKY+UNKNOWN) rate.
Use this to justify (or catch a regression in) a classification-engine
change before shipping it — never claim an accuracy improvement without
running both benchmarks against the SAME labelled dataset.
"""
from __future__ import annotations

import json
import sys


def _fmt_delta(old: float, new: float) -> str:
    delta = new - old
    arrow = "▲" if delta > 0 else ("▼" if delta < 0 else "▬")
    sign = "+" if delta >= 0 else ""
    return f"{old:.4f} -> {new:.4f}  ({sign}{delta:.4f} {arrow})"


def compare(path_a: str, path_b: str) -> None:
    with open(path_a, encoding="utf-8") as f:
        a = json.load(f)
    with open(path_b, encoding="utf-8") as f:
        b = json.load(f)

    print(f"=== {a.get('engine_label', 'A')}  vs  {b.get('engine_label', 'B')} ===\n")

    if a.get("total") != b.get("total"):
        print(
            f"WARNING: different total record counts ({a.get('total')} vs {b.get('total')}) — "
            "make sure both runs used the exact same labelled dataset, or this comparison is not valid.\n"
        )

    print(f"Accuracy:            {_fmt_delta(a['accuracy'], b['accuracy'])}")
    print(f"False positive rate: {_fmt_delta(a['false_positive_rate'], b['false_positive_rate'])}")
    print(f"False negative rate: {_fmt_delta(a['false_negative_rate'], b['false_negative_rate'])}")
    print(f"Uncertain rate:      {_fmt_delta(a['uncertain_rate'], b['uncertain_rate'])}")
    print(f"Duration (s):        {a.get('duration_seconds', '?')} -> {b.get('duration_seconds', '?')}")

    print("\nPer-tier F1:")
    all_labels = sorted(set(a.get("per_class", {})) | set(b.get("per_class", {})))
    for label in all_labels:
        old_f1 = a.get("per_class", {}).get(label, {}).get("f1", 0.0)
        new_f1 = b.get("per_class", {}).get(label, {}).get("f1", 0.0)
        print(f"  {label:10s} {_fmt_delta(old_f1, new_f1)}")

    print(f"\nMismatch count: {a.get('mismatch_count')} -> {b.get('mismatch_count')}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    compare(sys.argv[1], sys.argv[2])
