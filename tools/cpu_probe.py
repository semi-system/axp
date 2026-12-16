#!/usr/bin/env python3
"""Detect the CPU model and the ISA features AXP gates depend on.

Implements docs/spec/bench.md §5 (feature detection): benchmark and
test gates that need a feature the current runner lacks are reported
as SKIPPED, never failed and never faked.

Reads /proc/cpuinfo on Linux. On other systems the features are
reported as unknown (an empty list).

Usage:
    python3 tools/cpu_probe.py               # print a short report
    python3 tools/cpu_probe.py --json PATH   # also write the report as JSON
    python3 tools/cpu_probe.py --summary     # also append to $GITHUB_STEP_SUMMARY
"""

import argparse
import json
import os
import platform
import sys

# Linux /proc/cpuinfo flag -> AXP feature id (std/cpu/features.axp, altinstr.md §2)
FLAG_TO_FEATURE = [
    ("sse2", "sse2"),
    ("sse4_2", "sse4_2"),
    ("popcnt", "popcnt"),
    ("avx", "avx"),
    ("avx2", "avx2"),
    ("fma", "fma"),
    ("bmi1", "bmi1"),
    ("bmi2", "bmi2"),
    ("abm", "lzcnt"),
    ("avx512f", "avx512f"),
    ("avx512bw", "avx512bw"),
    ("avx512vl", "avx512vl"),
    ("avx512dq", "avx512dq"),
    ("avx512cd", "avx512cd"),
    ("avx512_vnni", "avx512vnni"),
    ("avx512vbmi", "avx512vbmi"),
    ("avx512_vbmi2", "avx512vbmi2"),
    ("avx512_bitalg", "avx512bitalg"),
    ("avx512_vpopcntdq", "avx512vpopcntdq"),
    ("avx512ifma", "avx512ifma"),
    ("avx512_bf16", "avx512bf16"),
    ("avx512_fp16", "avx512fp16"),
    ("avx_vnni", "avx_vnni"),
    ("amx_tile", "amx_tile"),
    ("amx_bf16", "amx_bf16"),
    ("amx_int8", "amx_int8"),
    ("gfni", "gfni"),
    ("vaes", "vaes"),
    ("vpclmulqdq", "vpclmulqdq"),
    ("sha_ni", "sha"),
]

# Feature groups that gates refer to.
GROUPS = {
    "x86-64-v3": ["avx2", "fma", "bmi1", "bmi2", "lzcnt"],
    "x86-64-v4": ["avx512f", "avx512bw", "avx512vl", "avx512dq", "avx512cd"],
    "amx": ["amx_tile", "amx_bf16"],
}


def read_cpuinfo():
    """Return (model, set_of_linux_flags) from /proc/cpuinfo, or (None, None)."""
    if platform.system() != "Linux":
        return None, None
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return None, None
    model = None
    flags = None
    for line in text.splitlines():
        key, _, value = line.partition(":")
        key = key.strip()
        if key == "model name" and model is None:
            model = value.strip()
        elif key == "flags" and flags is None:
            flags = value.split()
        if model is not None and flags is not None:
            break
    return model, flags


def probe():
    """Return the probe report as a dict with deterministic ordering."""
    model, flags = read_cpuinfo()
    if flags is None:
        features = []
        known = False
    else:
        present = dict.fromkeys(flags)
        features = [feature for flag, feature in FLAG_TO_FEATURE if flag in present]
        known = True
    groups = {}
    for name in sorted(GROUPS):
        groups[name] = known and all(f in features for f in GROUPS[name])
    return {
        "system": platform.system(),
        "arch": platform.machine(),
        "cpu": model or "unknown",
        "features_known": known,
        "features": features,
        "groups": groups,
        "runner": os.environ.get("AXP_BENCH_RUNNER", "shared"),
    }


def missing_features(report, required):
    """Return the required features the CPU lacks (all of them if unknown)."""
    have = dict.fromkeys(report["features"])
    return [feature for feature in required if feature not in have]


def main():
    parser = argparse.ArgumentParser(description="AXP CPU feature probe")
    parser.add_argument("--json", default="", help="write the report to this path")
    parser.add_argument("--summary", action="store_true",
                        help="append a Markdown summary to $GITHUB_STEP_SUMMARY")
    args = parser.parse_args()

    report = probe()
    print("cpu:      " + report["cpu"])
    print("arch:     " + report["arch"])
    print("runner:   " + report["runner"])
    for name, ok in report["groups"].items():
        print("{:<9} {}".format(name + ":", "yes" if ok else "no"))
    print("features: " + (" ".join(report["features"]) if report["features_known"] else "unknown"))

    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2, sort_keys=True)
            handle.write("\n")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if args.summary and summary_path:
        lines = [
            "### Runner CPU",
            "",
            "| | |",
            "|---|---|",
            "| CPU | {} |".format(report["cpu"]),
            "| Runner | {} |".format(report["runner"]),
        ]
        for name, ok in report["groups"].items():
            lines.append("| {} | {} |".format(name, "yes" if ok else "no"))
        lines.append("")
        lines.append("Gates needing a missing feature are reported as SKIPPED (docs/spec/bench.md §6).")
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
