#!/usr/bin/env python3
"""Chạy toàn bộ test Tầng 1 với bản đã build (Windows, macOS; Linux dùng make).

Dùng: run_tests.py <thư mục build> <thư mục bytecode> <file bytecode JIT>
"""
import pathlib
import subprocess
import sys

out, bytecode, jit = pathlib.Path(sys.argv[1]).resolve(), pathlib.Path(sys.argv[2]).resolve(), sys.argv[3]
exe = ".exe" if sys.platform == "win32" else ""
failed = []
sys.stdout.reconfigure(encoding="utf-8")


def report(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'} {name}" + ("" if ok else f" {detail}"), flush=True)
    if not ok:
        failed.append(name)


def run(*args):
    return subprocess.run([str(a) for a in args], capture_output=True, timeout=60)


runner = out / f"axp-runner{exe}"
for name, text in [("hello.axbc", b"Hello from AXP!\n"), ("fib.axbc", b"fib(30) = 832040 OK\n"),
                   ("fiber.axbc", b""), (jit, b"JIT code cache OK\n")]:
    r = run(runner, bytecode / name)
    report(name, (r.returncode, r.stdout) == (0, text), f"(rc={r.returncode}, out={r.stdout!r})")

r = run(out / f"native-fiber{exe}")
report("native fiber", r.returncode == 0, f"(rc={r.returncode})")

hello = (bytecode / "hello.axbc").read_bytes()
for name, blob in [("bad magic", b"XXXX" + hello), ("truncated", hello[:40])]:
    path = out / "bad.axbc"
    path.write_bytes(blob)
    r = run(runner, path)
    report(name, r.returncode == 70, f"(rc={r.returncode})")

script = pathlib.Path(__file__).with_name("test_vm.py")
suite = subprocess.run([sys.executable, "-I", "-u", "-X", "faulthandler",
                        str(script), str(out), str(bytecode)], timeout=300)
report("test_vm.py", suite.returncode == 0, f"(rc={suite.returncode})")
sys.exit(1 if failed else 0)
