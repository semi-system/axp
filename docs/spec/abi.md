# AXP-ABI v1 (x86_64)

Status: **normative**, frozen at M0. This document derives from PLAN.md §3. The ABI version is recorded in the `.note.axp.abi` note (`elf.md` §5). The arm64 ABI is specified separately at ARM-0 (PLAN §13.2).

This ABI applies to functions marked `abi_frozen`: exported functions, functions whose address is taken, and functions called indirectly. Compiler-internal functions may use custom conventions from M10a (IPRA). Even then, they always respect the reserved registers (§1) and the error-union convention (§3).

## 1. Registers

| Role | Registers |
|---|---|
| Integer/pointer arguments | rdi, rsi, rdx, rcx, r8, r9, r10, r11 (in order) |
| Float/vector arguments | xmm0–xmm15 (ymm/zmm for 256/512-bit `vec`) |
| Integer return | rax, rdx, rcx, rsi |
| Float/vector return | xmm0–xmm3 |
| Caller-saved | rax, rcx, rdx, rsi, rdi, r8–r11, all xmm/ymm/zmm, k0–k7, status flags |
| Callee-saved | rbx, rbp, r12, r13, MXCSR control bits |
| **Reserved, global** | **r15 = `*Context`**, **r14 = temp cursor**. Never allocatable, and preserved by every function |
| Stack pointer | rsp, 16-byte aligned at every `call` |

- **No red zone.** Nothing may be stored below `rsp`, which makes asm and signal handling safe.
- **Frame pointer:** omitted in release. `--frame-pointers` (the default in debug) keeps `rbp` as a frame pointer for profilers.
- **`vzeroupper`** is executed before returning from, or calling out of, any function that used ymm/zmm registers.

## 2. Argument and return classification
- **Scalars:**
  - integers, pointers and `bool` take one integer register each;
  - floats take one xmm register;
  - `vec<T, N>` takes one xmm, ymm or zmm register according to its size.
- **Aggregates (struct, payload enum, slice, `?T`) of ≤ 32 bytes** are split into eightbytes in layout order:
  - an eightbyte holding only floats goes to the next xmm;
  - any other eightbyte goes to the next integer register;
  - if the whole aggregate does not fit in the remaining registers, it is passed by hidden pointer instead (a caller-owned stack copy, `noalias`).
- **Aggregates of > 32 bytes** are passed by hidden pointer.
- **Overflow arguments:** after the registers are exhausted, the remaining arguments go on the stack in left-to-right order, each 8-byte aligned (16 for `vec` ≥ 16 bytes), at `[rsp+8]` and up on entry.
- **Returns:** up to 32 bytes come back in rax/rdx/rcx/rsi and xmm0–3 using the same classification. Anything larger is written through a hidden `sret` pointer passed in `rdi`, which the callee also returns in `rax`.

## 3. Error unions, optionals and enums in registers
- **`T|E`** (and `?T` without a niche) **signals the arm in the Carry Flag:**
  - **success:** `CF = 0`, with `T` returned per §2;
  - **error:** `CF = 1`, with `E` in `rax` (`sizeof(E) ≤ 8`);
  - if `T` needs `sret`, the `sret` pointer is still passed in `rdi`, and on error `rax = E` instead of the `sret` pointer.
- **The caller tests** with `jc` immediately after `call`; no instruction may sit between them.
- **Epilogue rule:**
  - `clc`/`stc` is the last flag-writing instruction;
  - after it only `lea rsp, [rsp+N]`, `pop`, `mov`, `vzeroupper` and `ret` may appear;
  - the stack is restored with `lea`, never `add`.
- **`?*T`:** uses the null niche and returns in `rax`, with no flag.
- **Payload enums ≤ 32 bytes:** returned per §2, with the tag in the low bytes of `rax`.

## 4. Lowering `try` with cleanups
1. At the error label, copy `rax` into a vreg that survives calls.
2. Run the cleanups in LIFO order (`errdefer`, `defer`, scope exits restoring r14/r15).
3. Reload `rax` and apply the error coercion (`types.md` §7.3).
4. Jump to the shared error epilogue, which executes `stc` and returns.

Every function has at most one error epilogue and one success epilogue. The MIR verifier checks the epilogue rule and the `call`/`jc` adjacency.

## 5. `syscall`
- **Registers:** the syscall number goes in `rax`, the arguments in rdi, rsi, rdx, **r10**, r8, r9, and the result comes back in `rax`.
- **Clobbers:** `syscall` clobbers `rax`, `rcx` and `r11`. The MIR instruction declares these fixed operands.
- **The intrinsic `syscall6($nr, $a, $b, $c, $d, $e, $f): int`** moves the fourth argument from the AXP position (`rcx`) to `r10`.
- **Errors:** return values in `[-4095, -1]` are errors. The `std` wrappers convert them to `T|SysError`.

## 6. Stack frame
```
higher addresses
  [stack arguments]
  return address          <- rsp at entry + 0
  saved rbp (if frame pointers)
  callee-saved registers
  spill slots, locals (aligned)
  outgoing stack arguments
  <- rsp (16-byte aligned at each call)
lower addresses
```
- **Over-aligned locals:** functions with 32- or 64-byte-aligned locals realign with `and rsp, -A` after saving `rbp`; these functions always keep a frame pointer.
- **Large frames:** frames over 4 KiB probe each page in order (stack probes) to stay compatible with the guard page.

## 7. C FFI (implemented in M14)
- **Declaration:** `@extern("C") function name(...): R;`, with variadic `...` allowed only here.
- **AXP → C** uses System V AMD64:
  - integer arguments in rdi, rsi, rdx, rcx, r8, r9 and floats in xmm0–7, the rest on the stack;
  - structs classified per the SysV rules;
  - for variadic calls, `al` = the number of vector registers used.
  - r14/r15 are SysV callee-saved, so they survive the call.
- **C → AXP** (`@export_c`) goes through a generated trampoline that:
  1. saves the SysV callee-saved registers;
  2. loads `r15` from TLS (`fs:[CTX_TLS_OFF]`) and `r14 = r15.temp.cursor`;
  3. converts the arguments;
  4. calls the AXP function;
  5. stores `r14` back to `ctx.temp.cursor` and restores the registers.

## 8. Versioning
The ABI version is `1.0`. Any incompatible change bumps the major version and requires a decision-log entry (RULE.md §8). The version is written to `.note.axp.abi`, and the runtime checks it when loading `seed/axpc-seed`.
