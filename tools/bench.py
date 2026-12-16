#!/usr/bin/env python3
"""Benchmark driver for AXP (RULE.md §7, docs/spec/bench.md).

Discovers benchmarks and writes two reports:
  * JSON   build/bench/report.json  (machine-readable, bench.md §8)
  * Markdown build/bench/report.md  (human-readable; with --summary it is
    also appended to $GITHUB_STEP_SUMMARY so it renders on the Actions run
    page, bench.md §9)

Benchmark kinds:
  bench/<name>/      program benchmark: main.axp, baseline.c, [baseline.rs], bench.json
  bench/fn/<name>/   function benchmark: main.axp, baseline.c, baseline.rs,
                     baseline.zig, bench.json (all required, bench.md §4)

Benchmarks become runnable once native code generation lands (M5);
until then every benchmark is reported as pending.

Gating rules (bench.md §6, §7):
  * a benchmark whose "requires" lists a CPU feature the runner lacks is
    reported as "skipped (needs <feature>)" -- never failed, never faked;
  * %-of-peak gates are authoritative only on the dedicated runner
    (AXP_BENCH_RUNNER=bench-x86_64); elsewhere numbers are relative only.

Usage:
    python3 tools/bench.py --out build/bench/report.json --summary
"""

import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cpu_probe  # noqa: E402  (tools/ is not a package)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH_DIR = os.path.join(ROOT, "bench")
RUNS = 5  # median of 5 (RULE.md §7)
DEDICATED_RUNNER = "bench-x86_64"

FUNCTION_FILES = ["main.axp", "baseline.c", "baseline.rs", "baseline.zig", "bench.json"]

# Baseline id -> (display name, toolchain command whose first output line is the version)
BASELINES = [
    ("gcc-O3", "gcc", ["gcc", "--version"]),
    ("clang-O3", "clang", ["clang", "--version"]),
    ("rustc-O3", "rustc", ["rustc", "--version"]),
    ("rustc-O3-unchecked", "rustc (unchecked)", ["rustc", "--version"]),
    ("zig-ReleaseFast", "zig", ["zig", "version"]),
    ("zig-ReleaseSafe", "zig (safe)", ["zig", "version"]),
]
DEFAULT_VS = "gcc-O3,clang-O3,rustc-O3,zig-ReleaseFast"
# Function benchmarks always add the safe/unchecked variants (bench.md §4.1).
FUNCTION_VARIANTS = {"rustc-O3": "rustc-O3-unchecked", "zig-ReleaseFast": "zig-ReleaseSafe"}


def toolchain_version(command):
    try:
        out = subprocess.run(command, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    lines = (out.stdout or out.stderr).strip().splitlines()
    return lines[0].strip() if lines else None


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


def plan_benchmark(name, meta, machine, dedicated, baselines):
    """Decide the status of one benchmark before any measurement."""
    is_fn = name.startswith("fn/")
    result = {
        "name": name,
        "kind": "function" if is_fn else "program",
        "class": "function" if is_fn else meta.get("class", "unknown"),
        "axp_ns": None,
        "ceiling_pct": None,
        "baseline_ns": {b: None for b in baselines},
    }
    if is_fn:
        absent = [f for f in FUNCTION_FILES if not os.path.isfile(os.path.join(BENCH_DIR, name, f))]
        if absent:
            result["status"] = "invalid (missing {})".format(", ".join(absent))
            return result
    missing = cpu_probe.missing_features(machine, meta.get("requires", []))
    if missing:
        result["status"] = "skipped (needs {})".format(", ".join(missing))
        return result
    result["status"] = "pending (native codegen lands in M5)"
    result["peak_gate"] = "active" if dedicated else "skipped (relative numbers only)"
    return result


def fmt_ns(value):
    return "—" if value is None else "{:.2f}".format(value)


def best_ratio(result):
    """AXP time / fastest baseline time, or None when not measured."""
    times = [t for t in result["baseline_ns"].values() if t]
    if result["axp_ns"] is None or not times:
        return None
    return result["axp_ns"] / min(times)


def render_markdown(report):
    machine = report["machine"]
    groups = machine["groups"]
    lines = ["## AXP benchmarks ({})".format(machine["arch"]), ""]
    lines.append("**Runner:** {} ({}) · **CPU:** {} · **x86-64-v4 (AVX-512):** {} · **AMX:** {}".format(
        machine["runner"],
        "authoritative" if report["authoritative"] else "relative numbers only",
        machine["cpu"],
        "yes" if groups.get("x86-64-v4") else "no",
        "yes" if groups.get("amx") else "no"))
    container = machine.get("container")
    if container:
        lines.append("")
        lines.append("**Container (identical limits for every language):** image `{}`, "
                     "cpuset `{}`, memory `{}` (no swap), network `{}`".format(
                         container["image"], container["cpuset"], container["memory"], container["network"]))
    else:
        lines.append("")
        lines.append("**Container:** none. Results are not comparable with containerised runs (bench.md §10).")
    lines.append("")

    lines += ["### Toolchains", "", "| Baseline | Version |", "|---|---|"]
    for baseline_id, display, _ in BASELINES:
        if baseline_id in report["toolchains"]:
            version = report["toolchains"][baseline_id] or "**not installed**"
            lines.append("| {} (`{}`) | {} |".format(display, baseline_id, version))
    lines.append("")

    fn_results = [r for r in report["results"] if r["kind"] == "function"]
    prog_results = [r for r in report["results"] if r["kind"] == "program"]
    fn_baselines = report["function_baselines"]

    lines += ["### Function benchmarks: AXP vs C vs Rust vs Zig",
              "", "ns per call, lower is better. **AXP / best** < 1.00 means AXP is faster than every baseline.", ""]
    if fn_results:
        header = ["Function", "AXP"] + fn_baselines + ["AXP / best", "Status"]
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|" + "---|" * len(header))
        for r in fn_results:
            ratio = best_ratio(r)
            row = [r["name"][3:], fmt_ns(r["axp_ns"])]
            row += [fmt_ns(r["baseline_ns"].get(b)) for b in fn_baselines]
            row += ["—" if ratio is None else "{:.2f}×".format(ratio), r["status"]]
            lines.append("| " + " | ".join(row) + " |")
    else:
        lines.append("_No function benchmarks yet. They are added under `bench/fn/` and run from M5._")
    lines.append("")

    lines += ["### Program benchmarks", ""]
    if prog_results:
        lines.append("| Benchmark | Class | AXP (ns) | AXP / best baseline | % of ceiling | Status |")
        lines.append("|---|---|---|---|---|---|")
        for r in prog_results:
            ratio = best_ratio(r)
            pct = "—" if r["ceiling_pct"] is None else "{:.1f}%".format(r["ceiling_pct"])
            lines.append("| {} | {} | {} | {} | {} | {} |".format(
                r["name"], r["class"], fmt_ns(r["axp_ns"]),
                "—" if ratio is None else "{:.2f}×".format(ratio), pct, r["status"]))
    else:
        lines.append("_No program benchmarks yet. They run from M5._")
    lines.append("")

    counts = {}
    for r in report["results"]:
        key = r["status"].split(" ")[0]
        counts[key] = counts.get(key, 0) + 1
    summary = ", ".join("{} {}".format(n, k) for k, n in sorted(counts.items())) or "nothing to run"
    lines += ["### Summary", "", "{} benchmark(s): {}.".format(len(report["results"]), summary), ""]
    lines.append("Rules: median of {} runs; regression gate > 2% and reproducible; "
                 "missing CPU features → SKIPPED (docs/spec/bench.md).".format(report["runs_per_benchmark"]))
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description="AXP benchmark driver")
    parser.add_argument("--out", default=os.path.join("build", "bench", "report.json"),
                        help="where to write the JSON report (report.md is written next to it)")
    parser.add_argument("--vs", default=DEFAULT_VS,
                        help="comma-separated baselines: " + ", ".join(b for b, _, _ in BASELINES))
    parser.add_argument("--summary", action="store_true",
                        help="append the Markdown report to $GITHUB_STEP_SUMMARY")
    args = parser.parse_args()

    known = [b for b, _, _ in BASELINES]
    baselines = [b for b in args.vs.split(",") if b]
    for b in baselines:
        if b not in known:
            print("unknown baseline: {} (known: {})".format(b, ", ".join(known)), file=sys.stderr)
            return 2
    fn_baselines = []
    for b in baselines:
        fn_baselines.append(b)
        if b in FUNCTION_VARIANTS:
            fn_baselines.append(FUNCTION_VARIANTS[b])

    commands = {b: cmd for b, _, cmd in BASELINES}
    toolchains = {b: toolchain_version(commands[b]) for b in fn_baselines}

    machine = cpu_probe.probe()
    dedicated = machine["runner"] == DEDICATED_RUNNER
    if os.environ.get("AXP_BENCH_CONTAINER") == "1":
        machine["container"] = {
            "cpuset": os.environ.get("AXP_BENCH_CPUSET", "?"),
            "memory": os.environ.get("AXP_BENCH_MEMORY", "?"),
            "network": "none",
            "image": "docker/bench.Dockerfile",
        }
    else:
        machine["container"] = None
    results = []
    for name in discover():
        cols = fn_baselines if name.startswith("fn/") else baselines
        results.append(plan_benchmark(name, load_meta(name), machine, dedicated, cols))

    report = {
        "machine": machine,
        "authoritative": dedicated,
        "runs_per_benchmark": RUNS,
        "baselines": baselines,
        "function_baselines": fn_baselines,
        "toolchains": toolchains,
        "results": results,
    }

    out_path = args.out if os.path.isabs(args.out) else os.path.join(ROOT, args.out)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
        handle.write("\n")
    markdown = render_markdown(report)
    md_path = os.path.splitext(out_path)[0] + ".md"
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(markdown)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if args.summary and summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(markdown)

    print(markdown)
    print("reports written to {} and {}".format(os.path.relpath(out_path, ROOT), os.path.relpath(md_path, ROOT)))
    missing_tools = [b for b, v in toolchains.items() if v is None]
    if missing_tools:
        print("WARNING: toolchains not installed: " + ", ".join(missing_tools))
    invalid = [r["name"] for r in results if r["status"].startswith("invalid")]
    if invalid:
        print("INVALID: " + ", ".join(invalid))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
