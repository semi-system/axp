#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
target=$root/stdlib/compiler/embedded_stdlib.axp
mode=${1-}

if [ "$#" -gt 1 ] || { [ -n "$mode" ] && [ "$mode" != "--check" ]; }; then
    echo "usage: sh tools/embed-stdlib.sh [--check]" >&2
    exit 2
fi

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
} >"$temporary"

if [ "$mode" = "--check" ]; then
    if cmp -s "$temporary" "$target"; then
        echo "embedded standard library is up to date"
        exit 0
    fi
    echo "embedded standard library is stale; run: sh tools/embed-stdlib.sh" >&2
    exit 1
fi

if ! cmp -s "$temporary" "$target"; then
    mv "$temporary" "$target"
    temporary=
fi
