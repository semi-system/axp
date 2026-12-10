#!/usr/bin/env bash
set -euo pipefail

runner=$1
compiler=$2
root=$3
wrapper_root=$4
shift 4

output=
target_os=$(uname -s)
target_arch=$(uname -m)
sources=()
while (($#)); do
    case "$1" in
        --os)
            if (($# < 2)); then
                echo "missing value for --os" >&2
                exit 2
            fi
            target_os=$2
            shift 2
            ;;
        --arch)
            if (($# < 2)); then
                echo "missing value for --arch" >&2
                exit 2
            fi
            target_arch=$2
            shift 2
            ;;
        -o)
            if (($# < 2)) || [[ -n "$output" ]]; then
                echo "usage: axp build --single [--os linux] [--arch ARCH] FILE... -o OUTPUT" >&2
                exit 2
            fi
            output=$2
            shift 2
            ;;
        *)
            sources+=("$1")
            shift
            ;;
    esac
done

if [[ -z "$output" || ${#sources[@]} -eq 0 ]]; then
    echo "usage: axp build --single [--os linux] [--arch ARCH] FILE... -o OUTPUT" >&2
    exit 2
fi

case "$target_os" in
    linux|Linux) ;;
    *)
        echo "single-file executable target OS is not supported: $target_os (supported: linux)" >&2
        exit 2
        ;;
esac
case "$target_arch" in
    x86_64|amd64) target_arch=x86_64 ;;
    arm64|aarch64) target_arch=arm64 ;;
    *)
        echo "single-file executable target architecture is not supported: $target_arch" >&2
        exit 2
        ;;
esac

host_arch=$(uname -m)
case "$host_arch" in
    x86_64|amd64) host_arch=x86_64 ;;
    arm64|aarch64) host_arch=arm64 ;;
esac

if [[ "$target_arch" == "$host_arch" && -x "$wrapper_root/bin/axp-single-runner" ]]; then
    single_runner="$wrapper_root/bin/axp-single-runner"
else
    single_runner="$wrapper_root/../build/$target_arch/axp-single-runner"
fi
if [[ ! -x "$runner" || ! -f "$compiler" || ! -x "$single_runner" ]]; then
    echo "no Linux $target_arch standalone assembly runner is available" >&2
    exit 1
fi

for source in "${sources[@]}" "$runner" "$compiler" "$single_runner"; do
    if [[ -e "$output" && -e "$source" && "$output" -ef "$source" ]]; then
        echo "output must not overwrite an input file: $output" >&2
        exit 1
    fi
done

work=$(mktemp -d "${TMPDIR:-/tmp}/axp-build-single.XXXXXX")
temporary_output=
cleanup() {
    rm -rf "$work"
    if [[ -n "$temporary_output" ]]; then
        rm -f "$temporary_output"
    fi
}
trap cleanup EXIT

"$runner" "$compiler" --root "$root" build "${sources[@]}" -o "$work/program.axbc"
program_size=$(wc -c < "$work/program.axbc")
temporary_output=$(mktemp -- "${output}.tmp.XXXXXX")
cat "$single_runner" "$work/program.axbc" >"$temporary_output"
printf 'AXPEMB01' >>"$temporary_output"
for ((index = 0; index < 8; index++)); do
    byte=$(( (program_size >> (index * 8)) & 255 ))
    printf -v octal '\\%03o' "$byte"
    printf '%b' "$octal" >>"$temporary_output"
done
chmod 755 "$temporary_output"
mv -f -- "$temporary_output" "$output"
temporary_output=
echo "built Linux $target_arch executable: $output"
