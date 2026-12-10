#!/bin/sh
# Layer 2 tests without Python: bootstrap check, then every test program.
# Usage: layer2/tests/run.sh [axp-runner]
#
#   expected stdout:  name.out next to name.axp
#   first lines:      // exit: N        exit code
#                     // error: TEXT    compile or run-time error containing TEXT
set -u
cd "$(dirname "$0")/../.." || exit 1
root=$(pwd)

runner=${1:-}
if [ -z "$runner" ]; then
    case "$(uname -s)-$(uname -m)" in
        Linux-x86_64) runner=build/x86_64/axp-runner ;;
        Linux-aarch64) runner=build/arm64/axp-runner ;;
        Darwin-x86_64) runner=build/macos-x86_64/axp-runner ;;
        Darwin-arm64) runner=build/macos-arm64/axp-runner ;;
        *) if [ "${PROCESSOR_ARCHITECTURE:-}" = ARM64 ]; then
               runner=build/windows-arm64/axp-runner.exe
           else
               runner=build/windows-x86_64/axp-runner.exe
           fi ;;
    esac
fi
case "$runner" in /* | ?:*) ;; *) runner=$root/$runner ;; esac
[ -x "$runner" ] || { echo "runner not found: $runner (build Layer 1 first)"; exit 1; }

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
failures=0
report() {  # status name detail
    if [ "$1" -eq 0 ]; then echo "PASS $2"; else echo "FAIL $2 $3"; failures=$((failures + 1)); fi
}

compile_compiler() {  # image output
    "$runner" "$1" --root layer2 build layer2/compiler/*.axp -o "$2"
}
compile_compiler layer2/seed/axpc.axbc "$work/stage1.axbc"
report $? "the seed compiles the compiler" ""
compile_compiler "$work/stage1.axbc" "$work/stage2.axbc"
report $? "stage1 compiles the compiler" ""
cmp -s "$work/stage1.axbc" "$work/stage2.axbc"
report $? "stage1 and stage2 are identical" ""
cmp -s "$work/stage1.axbc" layer2/seed/axpc.axbc
report $? "the committed seed is up to date" "(run: make seed)"
[ "$failures" -eq 0 ] || exit 1

for source in layer2/tests/cases/*.axp layer2/examples/*.axp; do
    expected=${source%.axp}.out
    want_error=$(head -n 2 "$source" | sed -n 's|^// error: ||p')
    want_exit=$(head -n 2 "$source" | sed -n 's|^// exit: ||p')
    if [ -z "$want_exit" ]; then
        if [ -n "$want_error" ]; then want_exit=1; else want_exit=0; fi
    fi
    # a copy in a scratch directory: tests may write files, `run` writes an image
    rm -rf "$work/case" && mkdir "$work/case" && cp "$source" "$work/case/test.axp"
    (cd "$work/case" && "$runner" "$work/stage1.axbc" --root "$root/layer2" run test.axp \
        >stdout 2>stderr)
    status=$?
    detail=""
    [ "$status" -eq "$want_exit" ] || detail="exit $status, expected $want_exit;"
    if [ -f "$expected" ]; then
        cmp -s "$work/case/stdout" "$expected" || detail="$detail unexpected stdout;"
    else
        [ -s "$work/case/stdout" ] && detail="$detail unexpected stdout;"
    fi
    if [ -n "$want_error" ]; then
        grep -qF "$want_error" "$work/case/stderr" || detail="$detail missing error '$want_error';"
    fi
    [ -z "$detail" ] || detail="$detail $(head -c 300 "$work/case/stderr")"
    [ -z "$detail" ]
    report $? "$source" "$detail"
done

echo
echo "$failures failures"
[ "$failures" -eq 0 ]
