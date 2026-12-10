#!/usr/bin/env python3
"""Compile and run every tests/cases/*.axp and compare with the expectations.

Usage: run.py [axp-runner]

A case file name.axp goes with name.out (expected stdout). Optional first line
comments set expectations:
    // exit: 3
    // error: text that the compile error or stderr must contain
"""
import pathlib
import re
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.stdout.reconfigure(encoding="utf-8")
failed = []

runner = ["--runner", str(pathlib.Path(sys.argv[1]).resolve())] if len(sys.argv) > 1 else []
sources = sorted((HERE / "cases").glob("*.axp")) + sorted((HERE.parent / "examples").glob("*.axp"))

for source in sources:
    text = source.read_text(encoding="utf-8")
    head = text.split("\n", 2)[:2]
    expected = {k: v.strip() for line in head for k, v in re.findall(r"^// (exit|error): (.*)", line)}
    with tempfile.TemporaryDirectory() as folder:        # tests may write files
        result = subprocess.run([sys.executable, str(HERE.parent / "axp.py"), "run", str(source), *runner],
                                capture_output=True, timeout=60, cwd=folder)
    output = result.stdout.decode("utf-8", "replace")
    errors = result.stderr.decode("utf-8", "replace")
    expected_file = source.with_suffix(".out")
    want_output = expected_file.read_text(encoding="utf-8") if expected_file.exists() else ""
    want_exit = int(expected.get("exit", 1 if "error" in expected else 0))
    problems = []
    if result.returncode != want_exit:
        problems.append(f"exit {result.returncode}, expected {want_exit}")
    if output != want_output:
        problems.append(f"stdout {output!r}")
    if "error" in expected and expected["error"] not in errors:
        problems.append(f"stderr {errors!r}")
    elif problems and errors:
        problems.append(f"stderr {errors!r}")
    print(f"{'FAIL' if problems else 'PASS'} {source.parent.name}/{source.name}",
          "; ".join(problems))
    if problems:
        failed.append(source.name)

print(f"\n{len(sources) - len(failed)} passed, {len(failed)} failed")
sys.exit(1 if failed else 0)
