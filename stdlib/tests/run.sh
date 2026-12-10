#!/bin/sh
# Standard library and compiler tests without Python: bootstrap check, then every test program.
# Usage: stdlib/tests/run.sh [axp-runner]
#
#   expected stdout:  name.out next to name.axp
#   first lines:      // exit: N        exit code
#                     // error: TEXT    compile or run-time error containing TEXT
#                     // manual: TEXT   compile only; do not launch a long-running example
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
        *) runner=build/windows-arm64/axp-runner.exe
           [ -x "$runner" ] || runner=build/windows-x86_64/axp-runner.exe ;;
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

sh tools/embed-stdlib.sh --check
report $? "embedded stdlib matches source modules" ""

compile_compiler() {  # image output
    "$runner" "$1" --root stdlib build stdlib/compiler/*.axp -o "$2"
}
compile_compiler stdlib/seed/axpc.axbc "$work/stage1.axbc"
report $? "the seed compiles the compiler" ""
compile_compiler "$work/stage1.axbc" "$work/stage2.axbc"
report $? "stage1 compiles the compiler" ""
cmp -s "$work/stage1.axbc" "$work/stage2.axbc"
report $? "stage1 and stage2 are identical" ""
cmp -s "$work/stage1.axbc" stdlib/seed/axpc.axbc
report $? "the committed seed is up to date" "(run: make seed)"
[ "$failures" -eq 0 ] || exit 1

for source in stdlib/tests/cases/*.axp stdlib/examples/*.axp; do
    expected=${source%.axp}.out
    want_error=$(head -n 2 "$source" | sed -n 's|^// error: ||p')
    want_exit=$(head -n 2 "$source" | sed -n 's|^// exit: ||p')
    manual=$(head -n 2 "$source" | sed -n 's|^// manual: ||p')
    if [ -n "$manual" ]; then
        (cd "$root" && "$runner" "$work/stage1.axbc" --root "$root/stdlib" build "$source" \
            -o "$work/example.axbc" >"$work/stdout" 2>"$work/stderr")
        status=$?
        detail=""
        [ "$status" -eq 0 ] || detail="compile failed: $(head -c 300 "$work/stderr")"
        report "$status" "$source (manual example: $manual)" "$detail"
        continue
    fi
    if [ -z "$want_exit" ]; then
        if [ -n "$want_error" ]; then want_exit=1; else want_exit=0; fi
    fi
    # a copy in a scratch directory: tests may write files, `run` writes an image
    rm -rf "$work/case" && mkdir "$work/case" && cp "$source" "$work/case/test.axp"
    (cd "$work/case" && "$runner" "$work/stage1.axbc" --root "$root/stdlib" run test.axp \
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

if [ "$(uname -s)" = Linux ]; then
    (cd "$root" && sh stdlib/axp build --single stdlib/examples/hello.axp -o "$work/hello-single" \
        >"$work/single-build.out" 2>"$work/single-build.err")
    status=$?
    detail=""
    if [ "$status" -eq 0 ]; then
        output=$("$work/hello-single" 2>"$work/single-run.err")
        status=$?
        [ "$status" -eq 0 ] || detail="executable exited $status;"
        [ "$output" = "Hello from AXP!" ] || detail="$detail unexpected stdout;"
    else
        detail="single-file build failed: $(head -c 300 "$work/single-build.err")"
    fi
    [ -z "$detail" ]
    report $? "single-file Linux executable" "$detail"

    printf '%s\n' '$args = args(); echo count($args), " ", $args[2], "\n"; exit(7);' >"$work/single-args.axp"
    (cd "$root" && sh stdlib/axp build --single "$work/single-args.axp" -o "$work/single-args" \
        >"$work/single-args-build.out" 2>"$work/single-args-build.err")
    status=$?
    detail=""
    if [ "$status" -eq 0 ]; then
        output=$("$work/single-args" forwarded 2>"$work/single-args.err")
        status=$?
        [ "$status" -eq 7 ] || detail="executable exited $status, expected 7;"
        [ "$output" = "3 forwarded" ] || detail="$detail unexpected stdout '$output';"
    else
        detail="single-file build failed: $(head -c 300 "$work/single-args-build.err")"
    fi
    [ -z "$detail" ]
    report $? "single-file executable arguments and exit status" "$detail"
fi

echo
echo "$failures failures"
[ "$failures" -eq 0 ]
