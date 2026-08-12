"""
Usage:
    python scripts/run_benchmark.py path/to/labelled_dataset.csv [engine_label] [--out report.json]

labelled_dataset.csv must have columns: email,expected_status
expected_status: VALID | INVALID | RISKY | UNKNOWN
(or a specific status like ROLE_BASED / DISPOSABLE / CATCH_ALL / etc. —
mapped to its parent tier automatically).

engine_label is an optional free-text tag (e.g. "v1-baseline", "v2-smtp")
stored in the JSON output so you can diff two runs with
scripts/compare_benchmarks.py.

Recommended workflow for "old vs new" comparison:
    git stash                                   # back to the previous engine
    python scripts/run_benchmark.py data.csv v1-baseline --out bench_v1.json
    git stash pop                                # back to this engine
    python scripts/run_benchmark.py data.csv v2-smtp     --out bench_v2.json
    python scripts/compare_benchmarks.py bench_v1.json bench_v2.json
"""
from __future__ import annotations

import json
import sys

from app.services.benchmark import run_benchmark

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out_path = None
    if "--out" in sys.argv:
        out_path = sys.argv[sys.argv.index("--out") + 1]

    if not args:
        print(__doc__)
        sys.exit(1)

    csv_path = args[0]
    engine_label = args[1] if len(args) > 1 else "unlabelled"

    report = run_benchmark(csv_path, engine_label=engine_label)
    report_dict = report.to_dict()
    print(json.dumps(report_dict, indent=2))

    if out_path:
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report_dict, f, indent=2)
        print(f"\nSaved report to {out_path}")

    if report.mismatches:
        print(f"\n{len(report.mismatches)} mismatch(es). First 10:")
        for m in report.mismatches[:10]:
            print(f"  {m['email']}: expected={m['expected']} actual={m['actual']} reason={m['reason'][:100]}")
