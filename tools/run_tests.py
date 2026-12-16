#!/usr/bin/env python3
"""Layered test runner for AXP (RULE.md §6, PLAN.md §9).

Stages run in order: repo, determinism, parse, diag, sema, layout,
ir-interp, encode, native, repro. A stage becomes active when its
milestone lands; until then it is reported as PENDING. The native and
repro stages need Linux; elsewhere they are reported as SKIPPED with a
warning, never silently.

Usage:
    python3 tools/run_tests.py                 # all stages
    python3 tools/run_tests.py --stage repo    # one stage (repeatable)
"""

import argparse
import os
import platform
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

REQUIRED_FILES = [
    "PLAN.md",
    "RULE.md",
    "PROGRESS.md",
    "README.md",
    ".github/workflows/ci.yml",
    "tools/run_tests.py",
    "tools/bench.py",
    "tools/check_commits.py",
]

# (stage name, milestone that activates it, needs Linux)
STAGES = [
    ("repo", "M0", False),
    ("determinism", "M0", False),
    ("parse", "M1", False),
    ("diag", "M1", False),
    ("sema", "M2", False),
    ("layout", "M2", False),
    ("ir-interp", "M3", False),
    ("encode", "M4", False),
    ("native", "M4", True),
    ("repro", "M4", True),
]

PASS, FAIL, PENDING, SKIPPED = "PASS", "FAIL", "PENDING", "SKIPPED"


def is_linux():
    return platform.system() == "Linux"


def stage_repo():
    """Every file the rules depend on must exist."""
    missing = [p for p in REQUIRED_FILES if not os.path.isfile(os.path.join(ROOT, p))]
    for path in missing:
        print("  missing: " + path)
    return FAIL if missing else PASS


# Iterating a set (or frozenset) leaks hash order into output (PLAN §5).
SET_ITERATION = re.compile(r"\bfor\b[^\n#]*\bin\s+(frozenset|set)\s*\(")


def python_sources(subdir):
    base = os.path.join(ROOT, subdir)
    if not os.path.isdir(base):
        return []
    found = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames.sort()
        for name in sorted(filenames):
            if name.endswith(".py"):
                found.append(os.path.join(dirpath, name))
    return found


def stage_determinism():
    """Lint bootstrap sources for patterns that break reproducible output."""
    failures = 0
    for path in python_sources("bootstrap"):
        with open(path, encoding="utf-8") as handle:
            for lineno, line in enumerate(handle, start=1):
                if SET_ITERATION.search(line):
                    failures += 1
                    rel = os.path.relpath(path, ROOT)
                    print("  {}:{}: iterating a set; use sorted(...) or a dict".format(rel, lineno))
    return FAIL if failures else PASS


def stage_pending():
    return PENDING


HANDLERS = {
    "repo": stage_repo,
    "determinism": stage_determinism,
}


def main():
    parser = argparse.ArgumentParser(description="AXP layered test runner")
    parser.add_argument("--stage", action="append", default=[],
                        help="run only this stage (repeatable)")
    args = parser.parse_args()

    known = [name for name, _, _ in STAGES]
    for name in args.stage:
        if name not in known:
            print("unknown stage: {} (known: {})".format(name, ", ".join(known)), file=sys.stderr)
            return 2

    results = []
    for name, milestone, needs_linux in STAGES:
        if args.stage and name not in args.stage:
            continue
        print("[{}] (from {})".format(name, milestone))
        if needs_linux and not is_linux():
            print("  WARNING: needs Linux to run ELF binaries; use CI or WSL")
            status = SKIPPED
        else:
            status = HANDLERS.get(name, stage_pending)()
        print("  -> " + status)
        results.append((name, status))

    print()
    for name, status in results:
        print("{:<12} {}".format(name, status))
    failed = [name for name, status in results if status == FAIL]
    if failed:
        print("FAILED: " + ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
