# Runtime CPU Dispatch and Code Patching

Status: **normative**, frozen at M0, implemented in M8. This document derives from PLAN.md §4.5 and §11.5.

## 1. Purpose
A single binary carries code for several instruction-set levels (SSE2, AVX2, AVX-512, ...). At startup it patches itself to the best variant the CPU and OS support. After that, there is no per-call dispatch cost.

## 2. Feature detection
- `_start` executes `cpuid`, plus `xgetbv` for OS support of YMM/ZMM state, and fills `runtime.cpu_features` (a bit set).
- A feature counts as present only if both the CPU **and** the OS (XCR0) enable it.
- **Feature IDs** (`uint16`) are frozen in `std/cpu/features.axp`. Examples: `sse2`, `sse4_2`, `avx`, `avx2`, `fma`, `bmi2`, `avx512f`, `avx512bw`, `avx512vl`, `avx512vnni`, `avx512bf16`, `avx512fp16`, `amx_tile`, `amx_bf16`, `vaes`, `vpclmulqdq`, `gfni`, `sha`.

## 3. `.altinstructions` entries
```axp
struct AltEntry {
    $orig_off: int32;       // original code, relative to this field
    $repl_off: int32;       // replacement code, relative to this field
    $cpu_feature: uint16;   // feature ID that must be present
    $orig_len: uint8;
    $repl_len: uint8;
    $pad: uint8;
}
```
- **Order:** entries are sorted by `orig_off` target address, then by feature priority.
- **Selection:** for the same original site, the last entry whose feature is present wins.

## 4. Mechanism A: inline alternatives
- **Size:** `repl_len ≤ orig_len`. The remainder is filled with the canonical multi-byte NOP sequences.
- **No relative references:** a replacement must not contain `rel8`/`rel32` branches, calls or `[rip+disp]` operands, because copying would break them. The encoder rejects such replacements with an error.
- **Sources:** compiler-generated alternatives (for example `lzcnt` vs `bsr` sequences) and `asm` blocks (`asm.md`).

## 5. Mechanism B: `@cpu_dispatch`
```axp
@cpu_dispatch(avx512, avx2, sse2)
function dot($a: []float32, $b: []float32): float32 { ... }
```
- **Variants:** the compiler builds one variant per listed level (`dot`, `__axp_alt$dot$avx2`, `__axp_alt$dot$avx512`), each compiled with the matching `@target`. The default (first) function is compiled for the baseline.
- **Implied attributes:**
  - `@cpu_dispatch` implies `@noinline` for the default function and for every variant;
  - the default function is 16-byte aligned with a body of at least 5 bytes.
- **Patching:** at startup the first 5 bytes of the default function become `jmp rel32` to the best variant, with `rel32 = variant − (fn + 5)` computed at patch time.
- **`@multiversion`** generates the variants x86-64-v2, v3 and v4 automatically.

## 6. Startup sequence
1. Detect features (§2).
2. `mprotect` the pages of `.text` that contain patch sites to `PROT_READ|PROT_WRITE`.
3. Apply every selected entry, then every dispatch patch.
4. `mprotect` back to `PROT_READ|PROT_EXEC`.
5. Continue with constructors and `main`.

All of this runs before any thread is created, so x86 cross-modifying-code hazards do not apply.

## 7. Fallback when patching is refused
If `mprotect(RW)` fails (SELinux `execmod`, a hardened kernel), the runtime:
- keeps every inline alternative at its baseline version;
- routes `@cpu_dispatch` calls through a **dispatch table in `.data`**, filled with the best variant's address (the default function body is compiled as `jmp [table]`);
- prints nothing in release and logs a single line in debug.

The program stays correct; it pays one indirect branch per dispatched call.

## 8. arm64 (ARM-4)
On arm64, after writing patched code, the runtime must run `dc cvau` (per cache line), `dsb ish`, `ic ivau` (per line), `dsb ish` and `isb` before executing it. Feature detection uses `AT_HWCAP`/`AT_HWCAP2` from auxv.
