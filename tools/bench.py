#!/usr/bin/env python3
"""Benchmark driver for AXP (RULE.md §7, docs/spec/bench.md).

Discovers benchmarks under bench/<name>/ and writes a JSON report.
Benchmarks become runnable once native code generation lands (M5);
until then the report lists what was found and marks it pending.

Each benchmark directory contains:
    main.axp        the AXP implementation
    baseline.c      the C baseline (built with gcc/clang -O3 -march=native)
    baseline.rs     the Rust baseline (rustc -C opt-level=3 -C target-cpu=native);
                    required for function benchmarks under bench/fn/<name>/
    bench.json      metadata: kind, class, ceiling, reference, runs, requires

Gating rules (bench.md §5, §6):
  * a benchmark whose "requires" lists a CPU feature the runner lacks is
    reported as "skipped (needs <feature>)" -- never failed, never faked;
  * %-of-peak gates are authoritative only on a dedicated runner
    (AXP_BENCH_RUNNER=bench-x86_64); on shared runners they are skipped
    and numbers are relative only.

Usage:
    python3 tools/bench.py --out build/bench/report.json
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cpu_probe  # noqa: E402  (tools/ is not a package)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH_DIR = os.path.join(ROOT, "bench")
RUNS = 5  # median of 5 (RULE.md §7)
DEDICATED_RUNNER = "bench-x86_64"


FUNCTION_FILES = ["main.axp", "baseline.c", "baseline.rs", "bench.json"]


def discover():
    """Program benchmarks are bench/<name>/, function benchmarks bench/fn/<name>/."""
    if not os.path.isdir(BENCH_DIR):
        return []
    names = []
    for name in sorted(os.listdir(BENCH_DIR)):
        path = os.path.join(BENCH_DIR, name)
        if not os.path.isdir(path):
            continue
        if name == "fn":
            for fn_name in sorted(os.listdir(path)):
                if os.path.isdir(os.path.join(path, fn_name)):
                    names.append("fn/" + fn_name)
        else:
            names.append(name)
    return names


def load_meta(name):
    path = os.path.join(BENCH_DIR, name, "bench.json")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def plan_benchmark(name, meta, machine, dedicated):
    """Decide the status of one benchmark before any measurement."""
    result = {"name": name, "class": meta.get("class", "unknown")}
    if name.startswith("fn/"):
        absent = [f for f in FUNCTION_FILES
                  if not os.path.isfile(os.path.join(BENCH_DIR, name, f))]
        if absent:
            result["status"] = "invalid (function benchmark missing {})".format(", ".join(absent))
            return result
    missing = cpu_probe.missing_features(machine, meta.get("requires", []))
    if missing:
        result["status"] = "skipped (needs {})".format(", ".join(missing))
        return result
    result["status"] = "pending (native codegen lands in M5)"
    result["peak_gate"] = "active" if dedicated else "skipped (shared runner: relative numbers only)"
    return result


def main():
    parser = argparse.ArgumentParser(description="AXP benchmark driver")
    parser.add_argument("--out", default=os.path.join("build", "bench", "report.json"),
                        help="where to write the JSON report")
    parser.add_argument("--vs", default="gcc-O3,clang-O3,rustc-O3",
                        help="comma-separated baselines (gcc-O3, clang-O3, rustc-O3)")
    args = parser.parse_args()

    machine = cpu_probe.probe()
    dedicated = machine["runner"] == DEDICATED_RUNNER
    benches = discover()
    report = {
        "machine": machine,
        "authoritative": dedicated,
        "runs_per_benchmark": RUNS,
        "baselines": [b for b in args.vs.split(",") if b],
        "results": [plan_benchmark(name, load_meta(name), machine, dedicated) for name in benches],
    }

    out_path = args.out if os.path.isabs(args.out) else os.path.join(ROOT, args.out)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
        handle.write("\n")

    print("runner: {} ({})".format(machine["runner"], "authoritative" if dedicated else "relative only"))
    print("cpu:    {}; x86-64-v4: {}".format(machine["cpu"], "yes" if machine["groups"]["x86-64-v4"] else "no"))
    if benches:
        for result in report["results"]:
            print("  {:<20} {}".format(result["name"], result["status"]))
    else:
        print("no benchmarks yet; they become runnable at M5")
    print("report written to " + os.path.relpath(out_path, ROOT))
    invalid = [r["name"] for r in report["results"] if r["status"].startswith("invalid")]
    if invalid:
        print("INVALID: " + ", ".join(invalid))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
