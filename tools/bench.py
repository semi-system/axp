#!/usr/bin/env python3
"""Benchmark driver for AXP (RULE.md §7, PLAN.md §10.H and §11.6).

Discovers benchmarks under bench/<name>/ and writes a JSON report.
Benchmarks become runnable once native code generation lands (M5);
until then the report lists what was found and marks it pending.

Each benchmark directory will contain:
    main.axp        the AXP implementation
    baseline.c      the C baseline (built with gcc -O3 -march=native)
    bench.json      metadata: workload class (PLAN §11.6), ceiling, runs

Usage:
    python3 tools/bench.py --out build/bench/report.json
"""

import argparse
import json
import os
import platform
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH_DIR = os.path.join(ROOT, "bench")
RUNS = 5  # median of 5 (RULE.md §7)


def discover():
    if not os.path.isdir(BENCH_DIR):
        return []
    names = []
    for name in sorted(os.listdir(BENCH_DIR)):
        if os.path.isdir(os.path.join(BENCH_DIR, name)):
            names.append(name)
    return names


def main():
    parser = argparse.ArgumentParser(description="AXP benchmark driver")
    parser.add_argument("--out", default=os.path.join("build", "bench", "report.json"),
                        help="where to write the JSON report")
    parser.add_argument("--vs", default="gcc-O3",
                        help="comma-separated baselines (gcc-O3, clang-O3)")
    args = parser.parse_args()

    benches = discover()
    report = {
        "machine": {
            "system": platform.system(),
            "arch": platform.machine(),
            "python": platform.python_version(),
        },
        "runs_per_benchmark": RUNS,
        "baselines": [b for b in args.vs.split(",") if b],
        "results": [{"name": name, "status": "pending (native codegen lands in M5)"}
                    for name in benches],
    }

    out_path = os.path.join(ROOT, args.out) if not os.path.isabs(args.out) else args.out
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
        handle.write("\n")

    if benches:
        print("found {} benchmark(s): {}".format(len(benches), ", ".join(benches)))
    else:
        print("no benchmarks yet; they become runnable at M5")
    print("report written to " + os.path.relpath(out_path, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
