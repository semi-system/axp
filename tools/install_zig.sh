#!/bin/sh
# Install the pinned Zig toolchain used as a benchmark baseline (docs/spec/bench.md §2).
# Zig is pre-1.0, so the version and checksum are pinned and verified.
#
# Usage: sh tools/install_zig.sh [install-dir]   (default: $HOME/.local/zig)
# Prints the directory to add to PATH on stdout's last line.
set -eu

ZIG_VERSION="0.17.1"
ZIG_SHA256="3581863e3cbcfd0fce0efc682ce7e9e93da96668a977791d356a26d2a7e9b17a"
ZIG_URL="https://ziglang.org/download/${ZIG_VERSION}/zig-x86_64-linux-${ZIG_VERSION}.tar.xz"

case "$(uname -m)" in
    x86_64) ;;
    *) echo "install_zig.sh: only x86_64 is pinned so far (arm64 is added at ARM-0)" >&2; exit 1 ;;
esac

DEST="${1:-$HOME/.local/zig}"
BIN="$DEST/zig-x86_64-linux-${ZIG_VERSION}"

if [ -x "$BIN/zig" ] && [ "$("$BIN/zig" version)" = "$ZIG_VERSION" ]; then
    echo "zig ${ZIG_VERSION} already installed"
    echo "$BIN"
    exit 0
fi

mkdir -p "$DEST"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
curl -fsSL --retry 3 -o "$TMP/zig.tar.xz" "$ZIG_URL"
echo "${ZIG_SHA256}  $TMP/zig.tar.xz" | sha256sum -c - >&2
tar -xJf "$TMP/zig.tar.xz" -C "$DEST"
"$BIN/zig" version >&2
echo "$BIN"
