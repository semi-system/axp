#!/bin/sh
# Build Tầng 1 trên Windows ARM64 bằng clang + lld (chạy trong bash).
set -eu
cd "$(dirname "$0")/.."
out=build/windows-arm64
spec=$out/spec
mkdir -p "$spec"
for f in spec/*.inc; do
    sed -e '/^macro /,/^}/d' -e 's/;.*$//' "$f" > "$spec/$(basename "$f")"
done
CC="clang --target=aarch64-pc-windows-msvc"
LINK="$CC -nostdlib -fuse-ld=lld"

$CC -c -I "$spec" -I runtime/arch/arm64 -o "$out/core.obj" runtime/arch/arm64/core.S
$CC -c -o "$out/ffitest.obj" tests/layer1/arm64/ffitest.S
$CC -c -o "$out/runner.obj" tests/layer1/win64/runner_arm64.S
$CC -c -o "$out/native_fiber.obj" tests/layer1/arm64/native_fiber_pal.S

# -Xlinker thay cho -Wl,/... để bash không đổi "/..." thành đường dẫn
$LINK -shared -Xlinker -noentry -o "$out/libaxp.dll" "$out/core.obj" -lkernel32 -lws2_32
$LINK -shared -Xlinker -noentry -o "$out/ffitest.dll" "$out/ffitest.obj"
for exe in runner:axp-runner native_fiber:native-fiber; do
    $LINK -Xlinker -entry:main -Xlinker -subsystem:console \
        -o "$out/${exe#*:}.exe" "$out/${exe%:*}.obj" "$out/libaxp.lib" -lkernel32
done
ls "$out"
