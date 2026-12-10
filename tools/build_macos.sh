#!/bin/sh
# Build Layer 1 on macOS. Usage: tools/build_macos.sh <arm64|x86_64>
#   arm64:  assembled directly with clang
#   x86_64: needs build/macos-x86_64/obj/*.o produced with fasm by `make macos-obj`
set -eu
cd "$(dirname "$0")/.."
arch=$1
out=build/macos-$arch
spec=$out/spec
mkdir -p "$spec"
for f in spec/*.inc; do
    sed -e '/^macro /,/^}/d' -e 's/;.*$//' "$f" > "$spec/$(basename "$f")"
done
CC="clang -arch $arch"
DYLIB="$CC -dynamiclib"

if [ "$arch" = arm64 ]; then
    $CC -c -I "$spec" -I runtime/arch/arm64 -o "$out/core.o" runtime/arch/arm64/core.S
    $CC -c -o "$out/ffitest.o" tests/layer1/arm64/ffitest.S
    $CC -c -o "$out/runner.o" tests/layer1/macos/runner_arm64.S
    $CC -c -o "$out/native_fiber.o" tests/layer1/arm64/native_fiber_pal.S
else
    for n in core ffitest runner native_fiber; do
        if [ "$n" = ffitest ]; then
            # System V as on Linux: shares the FASM source
            src=$out/obj/ffitest.o
        else
            src=$out/obj/$n.o
        fi
        python3 tools/elf2macho.py "$src" "$out/$n.s"
        $CC -c -o "$out/$n.o" "$out/$n.s"
    done
fi

$DYLIB -install_name @rpath/libaxp.dylib -o "$out/libaxp.dylib" "$out/core.o"
$DYLIB -install_name @rpath/libffitest.dylib -o "$out/libffitest.dylib" "$out/ffitest.o"
$CC -Wl,-rpath,@executable_path -o "$out/axp-runner" "$out/runner.o" "$out/libaxp.dylib"
$CC -Wl,-rpath,@executable_path -o "$out/native-fiber" "$out/native_fiber.o" "$out/libaxp.dylib"
