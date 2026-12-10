#!/usr/bin/env python3
"""Bootstrap the compiler written in AXP and compare it with the Python one.

Usage: selfhost.py [axp-runner]

stage0  the Python compiler compiles layer2/compiler/*.axp
stage1  stage0 compiles the same sources
stage2  stage1 compiles them again
All three must be byte for byte identical. stage1 must then give the same
bytes as the Python compiler for every test program, and reject the same ones.
"""
import pathlib
import re
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
LAYER2 = HERE.parent
sys.path.insert(0, str(LAYER2))

import axp  # noqa: E402
from axpc import CompileError, compile_source, spec  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
runner = pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else axp.default_runner()


def request(name, text):
    """What the AXP compiler reads on standard input."""
    parts = [f"//@const {key} {value}\n" for key, value in spec.CONSTANTS.items()]
    for path in sorted((LAYER2 / "stdlib").glob("*.axp")):
        parts.append(f"//@file stdlib/{path.name}\n{path.read_text(encoding='utf-8')}\n")
    parts.append(f"//@file {name}\n{text}")
    return "".join(parts).encode("utf-8")


def compile_with(image, name, text):
    return subprocess.run([str(runner), str(image)], input=request(name, text),
                          capture_output=True, timeout=300)


compiler_source = "\n".join(path.read_text(encoding="utf-8")
                            for path in sorted((LAYER2 / "compiler").glob("*.axp")))
failures = 0


def check(name, ok, detail=""):
    global failures
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'} {name} {detail}".rstrip(), flush=True)


with tempfile.TemporaryDirectory() as folder:
    folder = pathlib.Path(folder)
    stage = compile_source(compiler_source, "compiler")
    images = [stage]
    for number in (1, 2):
        path = folder / f"stage{number - 1}.axbc"
        path.write_bytes(images[-1])
        start = time.perf_counter()
        result = compile_with(path, "compiler", compiler_source)
        seconds = time.perf_counter() - start
        ok = result.returncode == 0 and result.stdout == stage
        check(f"stage{number} equals the Python compiler", ok,
              f"({len(result.stdout)} bytes, {seconds:.2f} s)" if ok else
              f"(rc={result.returncode}, {len(result.stdout)} of {len(stage)} bytes) "
              + result.stderr.decode("utf-8", "replace")[:400])
        if not ok:
            sys.exit(1)
        images.append(result.stdout)

    own = folder / "stage1.axbc"
    own.write_bytes(images[-1])
    sources = sorted((HERE / "cases").glob("*.axp")) + sorted((LAYER2 / "examples").glob("*.axp"))
    for source in sources:
        text = source.read_text(encoding="utf-8")
        try:
            expected, message = compile_source(text, source.name), None
        except CompileError as error:
            expected, message = None, str(error)
        result = compile_with(own, source.name, text)
        errors = result.stderr.decode("utf-8", "replace")
        if expected is not None:
            check(f"{source.name}: same bytes", result.returncode == 0 and result.stdout == expected,
                  "" if result.stdout == expected else f"rc={result.returncode} {errors[:300]}")
        else:
            # the same message, apart from the "error: " the runtime adds
            wanted = re.sub(r"^[^:]*(:\d+)?: ", "", message)
            check(f"{source.name}: rejected", result.returncode != 0 and wanted in errors,
                  "" if wanted in errors else f"expected {wanted!r}, got {errors[:300]!r}")

print(f"\n{failures} failures")
sys.exit(1 if failures else 0)
