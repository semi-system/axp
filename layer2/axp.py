#!/usr/bin/env python3
"""Command line front end.

    python layer2/axp.py run   program.axp
    python layer2/axp.py build program.axp [-o program.axbc]
"""
import argparse
import pathlib
import platform
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from axpc import CompileError, compile_source  # noqa: E402


def default_runner():
    """The axp-runner built by Layer 1 for this machine."""
    machine = "arm64" if platform.machine().lower() in ("aarch64", "arm64") else "x86_64"
    build = HERE.parent / "build"
    if sys.platform == "win32":
        return build / f"windows-{machine}" / "axp-runner.exe"
    if sys.platform == "darwin":
        return build / f"macos-{machine}" / "axp-runner"
    return build / machine / "axp-runner"


def main():
    parser = argparse.ArgumentParser(prog="axp")
    parser.add_argument("command", choices=("run", "build"))
    parser.add_argument("source", type=pathlib.Path)
    parser.add_argument("-o", "--output", type=pathlib.Path)
    parser.add_argument("--runner", type=pathlib.Path, default=default_runner())
    args = parser.parse_args()

    try:
        image = compile_source(args.source.read_text(encoding="utf-8"), str(args.source))
    except (CompileError, OSError) as error:
        print(error, file=sys.stderr)
        return 1

    if args.command == "build":
        (args.output or args.source.with_suffix(".axbc")).write_bytes(image)
        return 0
    if not args.runner.exists():
        print(f"runner not found: {args.runner} (build Layer 1 first)", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory() as folder:
        path = pathlib.Path(folder) / "program.axbc"
        path.write_bytes(image)
        return subprocess.run([str(args.runner), str(path)]).returncode


if __name__ == "__main__":
    sys.exit(main())
