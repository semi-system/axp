#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
output=${1-}

if [ "$#" -ne 1 ] || [ -z "$output" ]; then
    echo "usage: sh tools/embed-stdlib.sh OUTPUT" >&2
    exit 2
fi

case "$output" in
    /*|[A-Za-z]:*) ;;
    *) output=$root/$output ;;
esac

temporary=$(mktemp)
cleanup() {
    if [ -n "$temporary" ]; then rm -f "$temporary"; fi
}
trap cleanup EXIT HUP INT TERM

{
    printf 'function embedded_stdlib(): array {\n    return [\n'
    while IFS= read -r name || [ -n "$name" ]; do
        case "$name" in
            ""|\#*) continue ;;
        esac
        source=$root/stdlib/lib/$name
        if [ ! -f "$source" ]; then
            echo "missing standard library source: $source" >&2
            exit 1
        fi
        encoded=$(base64 < "$source" | tr -d '\n')
        printf '        ["lib/%s", "%s"],\n' "$name" "$encoded"
    done < "$root/stdlib/lib/MANIFEST"
    printf '    ];\n}\n'

    printf 'function embedded_specs(): array {\n    return [\n'
    for name in abi_layout.inc isa.inc sys_ids.inc; do
        source=$root/spec/$name
        if [ ! -f "$source" ]; then
            echo "missing compiler spec: $source" >&2
            exit 1
        fi
        encoded=$(base64 < "$source" | tr -d '\n')
        printf '        ["%s", "%s"],\n' "$name" "$encoded"
    done
    printf '    ];\n}\n'
} >"$temporary"

if ! cmp -s "$temporary" "$output"; then
    mv "$temporary" "$output"
    temporary=
fi
