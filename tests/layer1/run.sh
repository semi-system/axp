#!/bin/sh
# All Layer 1 tests against a finished build. No Python.
# Usage: run.sh <build dir> <bytecode dir> <JIT bytecode file>
set -u
out=$(cd "$1" && pwd) || exit 1
bytecode=$(cd "$2" && pwd) || exit 1
jit=$3
root=$(cd "$(dirname "$0")/../.." && pwd)
exe=""
[ -x "$out/axp-runner.exe" ] && exe=.exe
runner=$out/axp-runner$exe
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
failures=0
report() {  # status name detail
    if [ "$1" -eq 0 ]; then echo "PASS $2"; else echo "FAIL $2 $3"; failures=$((failures + 1)); fi
}
expect() {  # image stdout
    got=$("$runner" "$bytecode/$1")
    status=$?
    [ "$status" -eq 0 ] && [ "$got" = "$2" ]
    report $? "$1" "(rc=$status, out=$got)"
}

expect hello.axbc "Hello from AXP!"
expect fib.axbc "fib(30) = 832040 OK"
expect fiber.axbc ""
expect "$jit" "JIT code cache OK"
"$out/native-fiber$exe"
report $? "native fiber" ""

{ printf 'XXXX'; cat "$bytecode/hello.axbc"; } >"$work/bad_magic.axbc"
head -c 40 "$bytecode/hello.axbc" >"$work/truncated.axbc"
for name in bad_magic truncated; do
    "$runner" "$work/$name.axbc" 2>/dev/null
    status=$?
    [ "$status" -eq 70 ]
    report $? "$name is rejected" "(rc=$status)"
done

# the suite is an AXP program: compile it with the seed, run it on the test host
(cd "$root" && "$runner" stdlib/seed/axpc.axbc --root stdlib build tests/layer1/test_vm.axp \
    -o "$work/test_vm.axbc")
report $? "compile test_vm.axp" ""
(cd "$work" && "$out/testhost$exe" test_vm.axbc "$bytecode" "${AXP_FIBER_MAX_MS:-40}")
status=$?
report $status "test_vm.axp" "(rc=$status)"

echo
echo "$failures failed groups"
[ "$failures" -eq 0 ]
