# AXP — Plan

AXP is a maximum-performance systems language with natural-language-like syntax and `$` variables, no garbage collector, and a self-written backend that emits machine code directly into static ELF64 executables.

This file is the **frozen plan**. Working rules live in [RULE.md](RULE.md); status lives in [PROGRESS.md](PROGRESS.md). The normative spec will be split out of this plan into `docs/spec/*` during M0. Any change to a frozen decision follows the change process in RULE.md.

---

## 0. Context

- **Goal: squeeze the maximum out of the hardware.** No heavy runtime, no GC, no libc. Machine code is emitted directly.
- **Syntax:**
  - PHP-inspired: `$` variables, `function`, `match`, enums with payloads, attributes.
  - Statically typed, and reads close to plain English (`and/or/not`, `for $x in`, `as`, `is`).
  - **Not PHP-compatible.** PHP code does not run on AXP.
- **Memory:** manual management + `defer` + virtual-memory arenas. A Context allocator lives in dedicated registers.
- **Backend:** self-written. Custom SSA IR → machine code → static ELF64. No LLVM, no C generation, no external linker.
- **Hardware features:** SIMD, non-temporal stores, and an `.altinstructions` section for patching machine code at runtime.
- **Bootstrap:** a Python compiler (`axpc0`) bootstraps a **self-hosted** compiler. Self-hosting is done when it reaches the fixpoint `axpc2 == axpc3` (byte-identical).

**Environment**
- **Repo:** https://github.com/semi-system/axp
- **Source of truth for tests and benchmarks: CI (GitHub Actions).**
  - Linux x86_64 runners (`ubuntu-24.04`) run every test.
  - arm64 runners (`ubuntu-24.04-arm`) are enabled with the arm64 track (§13).
- **Local runs are optional.** The dev machine is Windows; local runs use WSL2 Ubuntu 22.04 (50 GB virtual disk).
- `objdump`, `readelf` and `llvm-mc` are **test oracles only**, never part of the build pipeline.

**Target order**
- **x86_64 first**: everything in M0–M14.
- **arm64 (AArch64) is a separate track (§13)**, started only after x86_64 self-hosting (M9).
- Frontend, Sema and IR are architecture-independent from day one.

**One syntax everywhere.** Every example in this file uses the canonical syntax defined in §12. `axpc0` parses §12 syntax directly from M1.

---

## 1. Language (`docs/spec/syntax.md`, `types.md`)

### 1.1 Reference example
```axp
module app;
use std.mem.Arena;

static $frames: uint64 = 0;                            // .bss (zero-initialised)
static $magic: [4]byte = [0x7f, 0x45, 0x4c, 0x46];     // .data

@soa
struct Particle { $x: float32; $y: float32; $vx: float32; $vy: float32; }

enum Expr {                                            // tagged union with payloads
    Int($v: int),
    Bin($op: Op, $l: uint32, $r: uint32),
    Nil,
}

function eval($e: *Expr): int {
    return match *$e {                                 // match must be exhaustive
        Int($v)          => $v,
        Bin($op, $l, $r) => eval_bin($op, $l, $r),     // user-defined function
        Nil              => 0,
    };
}

function open($path: zstring): File|IoError { ... }    // literals pass straight through; runtime strings use to_z()

function main(): int32 {
    let $arena = Arena.reserve(64 * GiB);
    defer $arena.release();
    using $arena {
        let $ps = alloc_slice<Particle>(1_000_000);
        $ps[3].x = 1.0;                                // OK: column access
        // let $p = &$ps[3];                            // COMPILE ERROR: no address for an SoA element
        let $px = &$ps[3].x;                           // OK: pointer into column x
        let $f = try open("data.bin");
        var $alive = 0;
        for $i in 0 until $ps.len step 8 {
            if $ps[$i].x > 0.0 and not is_nan($ps[$i].y) { $alive += 1; }
        }
    }
    $frames += 1;
    return 0;
}
```

### 1.2 Declarations, types, globals
- **Locals:** see §12.2.
  - `let $x = 5;` declares an immutable binding.
  - `var $n = 0;` declares a reassignable one.
  - Add an explicit type with `let $x: int32 = 5;`.
  - Assigning to an undeclared name is a compile error.
- **Compile-time constants:** `const MAX = 16;`.
- **Globals:** `static $name: T = <const-expr>;` at module level. Globals are reassignable.
  - Placement: non-zero initialiser → `.data`; zero or no initialiser → `.bss`; `const` arrays and strings → `.rodata`.
  - `@thread_local` (accessed via `fs:`) is deferred until after M6.
  - Data races are the programmer's responsibility.
- **Types:** see §12.3.
  - `int` = `int64`, `uint` = `uint64` (pointer-sized), `float` = `float64`.
  - `byte` = `uint8`, `string` = `[]byte`.
- **String literals carry an implicit NUL** (`types.md` + `elf.md`):
  - Every literal in `.rodata` gets one hidden `0x00` byte after it. `.len` stays the real length (`"data.bin".len == 8`).
  - The literal type is **`zstring`**: same layout as `string`, a NUL guaranteed at `ptr[len]`, and it converts implicitly to `string`.
  - Syscall wrappers taking paths (`openat`, `execve`, ...) take `zstring`, so literals go to the kernel without copying.
  - Runtime strings use `to_z($s)`, which copies into the temp arena (`r14`) and appends a NUL.
  - Identical literals are deduplicated and placed in first-occurrence order (deterministic).
- **Compound types:**
  - `*T` (pointer), `*void` (untyped pointer);
  - `[N]T` (fixed array), `[]T` (slice);
  - `vec<float32, 8>` (SIMD vector);
  - `function(int, int): int` (function pointer), `never` (does not return).
- **Tagged unions:** `enum E { A($a: T, ...), B }`.
  - Layout: the tag comes first and is the smallest integer that fits (`uint8`/`uint16`/`uint32`). The payload is a union aligned to the largest variant alignment.
  - `enum Op: uint8 { Add = 1, Sub = 2 }` is a C-style integer enum.
  - Destructure with `match` patterns `A($a, ...)` or `if $e is A($a) { }`.

### 1.3 Casts and pointers
- **`$x as float32` converts the value** (trunc/zext/sext/int↔float).
  - Every narrowing must be explicit.
  - The only implicit conversion is a lossless widening with the same signedness. Literals adapt to the target type.
- **`bitcast<uint32>($f)` keeps the bits.** Both sides must have equal `sizeof`.
- **Pointer arithmetic:**
  - `$p + $n` with `$p: *T` scales by `sizeof(T)` (like C).
  - Use `*byte` for byte offsets.
  - `ptr_diff($a, $b)` returns an element count.
  - No arithmetic on `*void`.
  - `$p as uint` and `$n as *T` are explicit conversions.

### 1.4 `@soa` rules
- `&$soa[$i]` is a compile error: no contiguous struct exists in memory.
- Allowed:
  - `$soa[$i].f` reads or writes a column;
  - `&$soa[$i].f` gives a pointer into a column;
  - `let $v = $soa[$i];` gathers a copy;
  - `$soa[$i] = $v;` scatters.
- An SoA slice is laid out as `{ *F1, *F2, ..., len: uint }`.

### 1.5 Closures
- **AXP-core (M1–M9):** only **non-capturing** anonymous functions.
  - `function ($x: int) => $x + 1` lowers to a plain function pointer of type `function(int): int`.
  - Referring to an outer local is a compile error.
- **M14:** capturing closures `function ($x: int) use ($y) { ... }` as `{fnptr, env*}`.
  - The environment lives on the **stack**.
  - Sema enforces **non-escaping**: the closure is never returned or stored in a struct or global.

### 1.6 Compile-time intrinsics
- `sizeof(T)`, `alignof(T)`, `offsetof(T.field)` are always constant-folded, so they are usable in `const` and `static`.
- Length is the `.len` property on slices, arrays and strings.
- The `cpu.*` module provides `prefetch`, `popcnt`, `lzcnt`, `tzcnt`, `rdtsc`, `cpuid`, `nt_store`, `sfence`, `pause`, `clflushopt`, `clwb`.
- `unreachable()` and `assume()` live in the prelude (§12.11).
- **`std.math`** (§10.C) provides transcendental functions (`exp`, `exp2`, `log`, `log2`, `pow`, `sin`, `cos`, `tan`, `atan2`, `tanh`, `erf`, ...) for scalars and for every `vec<float32|float64, N>`.
  - **Two accuracy tiers** per function, SLEEF-style: `math.exp` is accurate (≤ 1.0 ULP); `math.fast.exp` is fast (≤ 3.5 ULP, with documented input ranges).
  - **Scalar and vector forms run the same algorithm**, so vectorizing a loop never changes its results.

### 1.7 Modules and multi-pass Sema
- **Modules ↔ directories:**
  - `std.mem` ↔ `<root>/std/mem/`. Every `.axp` file in a directory belongs to that module.
  - `use std.mem.Arena;` imports the symbol; `use ... as ...` renames it (§12.2).
  - Search roots: the project directory, `std/`, `runtime/`, plus any `--root`.
- **Whole-program:** the program is one compilation unit, so no linker is needed.
- **Sema passes:**
  1. **Collect:** every `struct/enum/interface/function/static/const` name in every module.
  2. **Resolve:** `use`, types in signatures and fields, `struct X: Interface`.
  3. **Layout:** size, alignment, offsets. A containment cycle by value is an error; cycles through pointers are fine.
  4. **Const-eval:** `const`, `static` initialisers, `sizeof/offsetof`.
  5. **Check bodies:**
     - body types, `match` exhaustiveness;
     - SoA rules, closure rules;
     - `let`/`var`, inferring which methods write `$self` (§12.2);
     - interface conformance.
  6. **Monomorphize:** instantiate generics on demand, cached by `(fn, [types])` with sorted keys.

### 1.8 Performance semantics (frozen at M0, `docs/spec/semantics.md`)
These decisions unlock optimisation and are expensive to change after M0.

**Integers**
- `+ - *` on signed and unsigned integers:
  - **debug** builds trap on overflow;
  - **release** builds assume no overflow (`nsw/nuw`).
- Explicit operators:
  - `+% -% *%` wrap (hashing, crypto);
  - `+| -|` saturate. On `vec<>` they map to `paddus*`/`vpadds*`.
- `@overflow(trap)` keeps the overflow check in release.
- **Shifts:** a shift count ≥ the type width traps in debug and masks like x86 hardware in release.
- **Division:** division by zero and `MIN / -1` always trap (`#DE` → panic).

**Floating point**
- Strict IEEE by default, so results are deterministic.
- `@fast_math` or `@fast_math(reassoc, contract, nnan, ninf, nsz, arcp)` applies per function or per block. It allows:
  - reordering reductions so they vectorize;
  - FMA contraction;
  - `rcpps`/`rsqrtps` plus one Newton step.
- **Denormals are a separate switch from `@fast_math`.**
  - `@denormal(fast)` on a function or block sets **FTZ + DAZ** in MXCSR on entry and restores the previous MXCSR on exit.
  - Because `ldmxcsr` is expensive, the compiler hoists the switch to the outermost function or block that carries the attribute. It is never placed inside a loop.
  - `@denormal(ieee)` forces the default back inside a fast region.
- **MXCSR intrinsics:** `cpu.get_mxcsr(): uint32`, `cpu.set_mxcsr($v: uint32)`, plus the named helpers `cpu.set_rounding(Rounding.Nearest|Down|Up|Zero)` and `cpu.set_ftz_daz($on: bool)`.
- **Defaults:**
  - `_start` and every new thread set MXCSR to `0x1F80`: round-to-nearest, all exceptions masked, FTZ/DAZ off (strict IEEE);
  - the arm64 equivalent is FPCR with FZ = 0.
- **ABI rule:** the MXCSR control bits are **preserved across calls** (§3). A function that changes them restores them before returning; `@denormal` does this automatically.

**Memory model**
- C11-style. `atomic<T>` provides:
  - `load/store/swap/cas/cas_weak`;
  - `fetch_add/sub/and/or/xor/min/max`;
  - with `Ordering.Relaxed`, `.Acquire`, `.Release`, `.AcqRel`, `.SeqCst` and `fence($o)`.
- A data race on a non-atomic location is UB. An optional race detector arrives in M12.
- **x86 lowering (TSO):**
  - plain load/store → `mov`;
  - SeqCst store → `xchg`;
  - RMW → `lock xadd/cmpxchg`;
  - `fence(SeqCst)` → `mfence` (or `lock or [rsp], 0`).
- `cache_padded<T>` aligns to 64 bytes, or 128 when adjacent-line prefetch is on.

**Control flow**
- **Guaranteed tail calls:** `return become f(...);` lowers to `jmp`. When that is impossible (mismatched sret, stack arguments) it is a compile error.
- **Optimisation hints:**
  - `likely($c)`, `unlikely($c)`, `@hot`, `@cold`;
  - `assume($c)`, `unreachable()`;
  - `select($c, $a, $b)` must compile to branch-free code.
- **Loop attributes:** `@unroll(4)`, `@vectorize(8)`, `@no_vectorize`, `@align_loop(64)`, `@prefetch(distance: 8)`.
- **Target selection:**
  - `@target("avx512f,avx512bw")` per function;
  - `--target-cpu=native|znver4|sapphirerapids|x86-64-v3...` for the whole program;
  - `@multiversion` auto-generates v2/v3/v4 variants.

---

## 2. Memory (`docs/spec/memory.md`)

- No GC and no hidden refcounting. Memory is managed with explicit `alloc`/`free`, `defer` and `errdefer`.

### Context and the temp cursor
- The **Context** struct:
  ```axp
  struct Context {
      $alloc: *Allocator;
      $temp: *Arena;
      $thread_id: uint32;
      $panic: function(string): never;
      // ...
  }
  ```
- Dedicated registers:
  - `r15` = `*Context`;
  - `r14` = the temp-arena bump pointer (the "hot" copy of `ctx.temp.cursor`).
- **`r14` is always 16-byte aligned.**
  - Sizes are rounded up to a multiple of 16. The rounding is folded when the size is known at compile time.
  - Types aligned to more than 16 (32/64-byte `vec<>`) add `add r14, A-1; and r14, -A`.

### Lazy commit
**The temp arena commits lazily through a cold branch, never through SIGSEGV.** `r14` changes only after the check passes:
```
mov  rax, r14                          ; result (reg-reg mov is renamed, zero latency)
lea  rdx, [r14 + SIZE]                 ; new cursor in a scratch register
cmp  rdx, [r15 + CTX_TEMP_COMMIT_END]
ja   .cold_commit                      ; r14 is still untouched here
.resume:
mov  r14, rdx
```
- **`.cold_commit`** is a preserve-all stub (every register except flags survives). It:
  1. calls `arena_grow(rdx)`, which **rounds up to the next 2 MiB boundary** and `mprotect`s the whole missing range in **one call**;
  2. updates `commit_end`;
  3. jumps back to `.resume`.
- Going past `reserve_end` calls `ctx.panic` (OOM).
- The registers shown above are illustrative; ISel assigns virtual registers.
- Returned memory is **always committed**, so it can go straight to `syscall`/DMA without `-EFAULT`.
- Ordinary arenas use the same scheme, with the cursor stored in the struct instead of `r14`.

### Scopes: `using` and `temp`
**`using $a { }`**
- **On entry:**
  1. save `r14` to `old_ctx.temp.cursor`;
  2. build a new Context on the stack (a copy of the old one with `alloc` replaced);
  3. load `r15`;
  4. load `r14` from `new_ctx.temp.cursor`.
- **On exit**, including exits through `try` or `return`, restore in reverse.

**Two forms of `temp`** (a contextual keyword):
- `temp { ... }` saves `r14` on entry and restores it on exit. Everything allocated from the temp arena inside the block is freed at once. It does **not** change arenas.
- `using temp $arena { ... }` replaces `ctx.temp` with `$arena`. It saves and restores `r14` like `using`; `ctx.alloc` is unchanged.

### Virtual-memory arenas and other allocators
- `reserve` = `mmap(PROT_NONE, MAP_PRIVATE|MAP_ANONYMOUS|MAP_NORESERVE)`.
- `grow` = `mprotect(RW)` in 2 MiB steps, plus `madvise(MADV_HUGEPAGE)`.
- `reset` resets the cursor, and adds `madvise(MADV_DONTNEED)` for large regions.
- **General-purpose heap (`std.mem.Heap`):** the default `ctx.alloc` once threads exist. It follows the mimalloc/tcmalloc design.
  - **Size classes:** ~48 classes up to 32 KiB, served from per-class pages. Larger blocks go straight to the page allocator.
  - **Per-thread heaps:** each thread's Context points to its own heap, so the fast path takes **no lock and no atomic** (pop from a thread-local free list).
  - **Cross-thread free:** a block freed by another thread is pushed with one CAS onto the owning page's *remote-free list*. The owner drains that list lazily during its own allocations.
  - **Transfer cache** between thread heaps and a global pool, so producer/consumer patterns do not hoard memory. An empty page returns to the page allocator after a delay (`madvise(MADV_DONTNEED)`).
  - **Milestones:**
    - **M6** ships the single-thread version (no atomics);
    - **M12** adds per-thread heaps, remote free and the transfer cache, gated by the allocator-contention benchmark (§10.H).
- **Other std allocators:** a pool allocator (fixed size), a TLSF heap (O(1) worst case, for real-time use) and a page allocator.

### Aliasing and layout
- **`noalias` by default** for pointer and slice parameters; `@may_alias` opts out.
- Debug builds insert an overlap check (→ trap) at call sites that pass ≥ 2 pointers of the same type.
- **Deterministic layout:**
  - fields stay in declaration order with natural alignment, unless `@packed` or `@align(N)` says otherwise;
  - `@soa` switches to a column layout;
  - all rules live in a frontend-independent `layout` module with golden tests.

### Memory-safety scope (a deliberate decision, not an omission)
- **Release:** no use-after-free, double-free, bounds or overlap checks. Zero cost.
- **Debug:**
  - bounds checks on slices and arrays;
  - noalias overlap checks;
  - integer overflow checks;
  - a debug allocator that fills freed memory with `0xDD`, keeps generation counters to catch double-free and use-after-free on the heap, and puts guard pages at arena ends;
  - scope checks (§11.9).
- **No borrow checker in M0–M14.** Lifetimes are the programmer's responsibility. Arenas and `temp { }` are the primary tools for avoiding lifetime bugs.

---

## 3. AXP-ABI v1, x86_64 (`docs/spec/abi.md`, version recorded in `.note.axp.abi`)

| Role | Registers |
|---|---|
| Integer/pointer args | rdi, rsi, rdx, rcx, r8, r9, r10, r11 |
| Float/vector args | xmm0–xmm15 (ymm/zmm for `vec`) |
| Return | rax, rdx, rcx, rsi (up to 32 bytes); xmm0–xmm3 |
| Caller-saved | rax, rcx, rdx, rsi, rdi, r8–r11, all xmm/ymm/zmm, k0–k7 |
| Callee-saved | rbx, rbp, r12, r13 |
| **Globally reserved** | **r15 = \*Context**, **r14 = temp cursor** (never allocatable) |
| Stack | 16-byte aligned at `call`. **No red zone**: nothing lives below `rsp` |
| MXCSR control bits | **Preserved across calls**: a callee that changes rounding or FTZ/DAZ restores them (§1.8). Status flags are volatile |

### 3.1 Returning error unions, optionals, enums
- **In types, `|` only forms a two-armed error union `T|E`**, with **`sizeof(E) ≤ 8`**. `E` is usually an integer enum or a pointer.
  - `A|B|C`, or an `E` wider than 8 bytes, is a compile error that suggests an `enum`.
- **Error union `T|E`** (also `?T` without a niche): **the tag lives in the Carry Flag.**
  - **Success:** `CF=0`, payload `T` in rax/rdx/rcx/rsi (up to 32 bytes).
  - **Error:** `CF=1`, `E` in `rax`.
  - The caller tests with `call f; jc .err` immediately after the call, with nothing in between.
  - **Epilogue rule:**
    - no flag-changing instruction may follow `clc`/`stc`;
    - restore `rsp` with `lea rsp, [rsp+N]`;
    - `pop` and `ret` do not touch flags, so they are allowed.
  - If `T` is larger than 32 bytes, it goes through a hidden `sret` pointer in `rdi` (noalias). CF and `rax = E` stay as above.
- **`?*T`** uses the `null` niche and needs no flag.
- **Tagged enums:**
  - ≤ 32 bytes return in rax/rdx/rcx/rsi following the in-memory layout, with the tag in the low byte of `rax`;
  - larger enums use `sret`.
- **Structs:**
  - ≤ 32 bytes are passed in registers, one eightbyte at a time;
  - larger structs are passed by hidden pointer.

### 3.1b Lowering `try` with `defer` / `using` (M5/M6)
Cleanup code clobbers CF and the caller-saved registers, so the error path of a `try` lowers as follows:
1. At `.err_N`, save `rax` into a **call-surviving vreg** (a callee-saved register or a stack slot).
2. Run cleanups in **LIFO** order: `errdefer` → `defer` → leave `using`/`temp` (restoring `r14`/`r15`).
3. Reload `rax`.
4. If the current function also returns an error union, convert `E` with the error-coercion rules. Otherwise this block is a `catch`.
5. **`stc` is the last flag-writing instruction.** Only `lea rsp, [rsp+N]`, `pop`, `mov`, `vzeroupper` and `ret` may follow it.

The success path does the same with `clc`. The MIR verifier enforces the flag-preserving instruction list. Every exit shares **one error epilogue** and **one success epilogue**.

### 3.2 `syscall`
- Kernel arguments: `rax` = number; `rdi, rsi, rdx, r10, r8, r9`.
- **`syscall` clobbers `rax, rcx, r11`.** The MIR `SYSCALL` instruction declares these fixed registers and its clobber set.
- The intrinsic is `syscall6(nr, a..f)`. Lowering moves the 4th argument from `rcx` (AXP-ABI) to `r10` (kernel).

### 3.3 C FFI (`@extern("C")`, `@export_c`)
- **Declaring a C function:** `@extern("C") function printf($fmt: zstring, ...): int32;`. Variadic `...` is allowed **only** in `@extern` declarations.
- **AXP → C** uses the SysV convention:
  - integer arguments go in rdi..r9, floats in xmm0–7, the rest on the stack;
  - structs are classified per SysV;
  - for variadic calls, `al` = the number of xmm registers used;
  - r14/r15 are callee-saved in SysV, so they survive the call.
- **C → AXP** goes through a trampoline that:
  1. saves the SysV callee-saved registers;
  2. loads `r15` from TLS (`fs:[CTX_TLS_OFF]`) and sets `r14 = r15.temp.cursor`;
  3. moves the arguments into AXP-ABI registers.
- Specified now; implemented in M14.

---

## 4. Compiler architecture

```
.axp → Lexer → Parser → AST → Sema (6 passes, §1.7) → HIR
     → AXP-IR (Braun SSA, block params) → verify → [interp = oracle] → passes
     → [target/<arch>] ISel (maximal munch, MIR vregs) → two-address & fixed-reg lowering
     → linear-scan RegAlloc (SSA, Wimmer–Franz) → frame/prologue/epilogue (ABI)
     → encoder → branch relaxation → final address assignment
     → internal relocation (rel32, RIP-relative, altinstr) → ELF64 writer
```

### 4.1 AXP-IR (`docs/spec/ir.md`)
- **SSA form:** block arguments instead of phi nodes, built with Braun et al. 2013 (no mem2reg).
- **IR types** are internal short names, not user syntax: `i8 i16 i32 i64 f32 f64 ptr v128 v256 v512`.
- **Load/store flags:** `noalias`, `nontemporal`, `align`, `volatile`.
- **Tooling:** a textual form that can be parsed and printed, a verifier, and an **interpreter that serves as the oracle**.
- **Pass pipeline:** simplify-CFG → const-fold → DCE → SCCP → GVN → inline → LICM → strength-reduce → BCE → unroll. The full list is in §10.
- **Hooks present from M3:**
  - instruction flags: `nsw/nuw/exact`, fast-math;
  - instructions: `atomic_*` with orderings, `fence`, `musttail`, `assume`, `select`;
  - metadata: branch weights, profile counts, loop metadata;
  - mask types `m8/m16/m32/m64`;
  - per-function target features and calling convention (`abi_frozen` / `internal`);
  - `scope_enter`/`scope_exit` markers (§11.9).

### 4.2 Two-address & fixed-register lowering (between ISel and RegAlloc, M5)
- **Two-address form:** `d = op a, b` becomes `d = copy a; d = op d, b` (a tied operand) with a coalescing hint `d↔a`. The copy disappears when `a` dies at that instruction.
- **Commutative operations** swap their operands when `a` is still live but `b` dies.
- **Fixed registers** are expressed as precoloured copies:
  - `div/idiv` use `rdx:rax`;
  - shifts use `cl`;
  - `syscall` follows §3.2;
  - `call` follows the ABI;
  - `rep movsb` uses `rdi/rsi/rcx`;
  - `asm` operands follow §11.1.
- A `call` that returns CF must be followed **immediately** by its `jc`; nothing may be scheduled in between.

### 4.3 Encoder
- **M4:**
  - base x86-64 (REX, ModRM, SIB, displacement, immediate);
  - SSE/SSE2;
  - VEX (AVX, AVX2, FMA, BMI1/2);
  - `movnti`, `prefetchnta`, `sfence`.
- **M8:**
  - EVEX (AVX-512, opmasks `k0–k7`, compressed `disp8*N`, broadcast, zeroing/merging);
  - zmm `vmovntdq`.
- The instruction table is data-driven (`opcodes.py`). Inline `asm` shares the same table.

### 4.4 Relaxation, final addresses, internal relocation
1. **Relaxation:** every jump starts as `rel8`. Out-of-range jumps grow to `rel32`, repeated until a fixpoint. Sizes only grow, so the loop terminates.
2. **Final addresses:**
   - `.text` starts at `0x401000`;
   - then `.rodata`, `.data`, `.bss`, each 4 KiB aligned;
   - `.altinstr_replacement` sits in an R-X segment.
3. **Relocations** (only after step 2):
   - `call/jmp rel32`;
   - `[rip+disp32]` with `disp = target − end_of_instruction`;
   - absolute `imm64`;
   - altinstr `orig_off/repl_off`.

   Applying them never changes instruction sizes.
4. **ELF writer:** header, PT_LOAD segments, `.symtab/.strtab`, `.note.axp.abi`.

### 4.4b Deterministic name mangling (`elf.md`)
- **Joining:** module, type and method names are joined with `__`, e.g. `app__main`, `std__mem__Arena__reserve`.
- **Type aliases are normalised before mangling:** `int` → `int64`, `float` → `float64`, `byte` → `uint8`, `uint` → `uint64`.
- **Generics:** add `$` followed by each type argument.
  - Examples: `std__math__max$int64`, `pair$int64$float32`.
  - Compound types use a canonical parenthesised form: `ptr(uint8)`, `slice(uint8)`, `arr(4,float32)`, `vec(float32,8)`, `fn(int64,int64:int64)`, `std__collections__Vec(int64)`.
- **`use ... as` names never reach the symbol table.**
- **Special symbols:** `_start`, `__axp_cold_commit`, `__axp_alt$<fn>$<feature>`, `__axp_str$<n>`.
- **Collisions:** the symbol table is checked for duplicates before the ELF is written. User identifiers may not contain `__` (a lexer error).
- **`.symtab` order:** locals before globals; within each group, sorted by address, then by name.

### 4.5 `.altinstructions` & `@cpu_dispatch` (M8)
- **Entry layout:**
  ```axp
  struct AltEntry {
      $orig_off: int32; $repl_off: int32; $cpu_feature: uint16;
      $orig_len: uint8; $repl_len: uint8; $pad: uint8;
  }
  ```
- **Mechanism A (inline):**
  - requires `repl_len ≤ orig_len`; the rest is padded with multi-byte NOPs;
  - the replacement must not contain `rel32` or `[rip+disp]` (the encoder asserts this).
- **Mechanism B (`@cpu_dispatch(avx512, avx2, sse2)`):**
  - **implies `@noinline`** on the default function and on every variant;
  - the default function is 16-byte aligned with a body of at least 5 bytes;
  - at startup its first 5 bytes are patched to `jmp rel32`, with `rel32 = variant − (fn + 5)` computed at patch time.
- **Startup sequence in `_start`:**
  1. `cpuid` + `xgetbv`;
  2. `mprotect(.text, RW)`;
  3. apply the entries;
  4. `mprotect(RX)`.

  All of this runs before any thread starts. If `mprotect` is refused, see §11.5.

### 4.6 Runtime (no libc)
- **`_start` (`@naked`):**
  1. read argc/argv/envp/auxv;
  2. build the root Context and the root temp arena;
  3. load r15/r14 and set MXCSR to `0x1F80` (§1.8);
  4. patch altinstr;
  5. run the `@constructor` functions;
  6. call `main`;
  7. run the `@destructor` functions;
  8. `exit_group`.
- Syscall wrappers; panic prints the faulting address resolved through `.symtab`.

---

## 5. Bootstrap → self-host, determinism

| Stage | Component | Result |
|---|---|---|
| 0 | `bootstrap/axpc0` (Python 3.12, stdlib only) | Implements AXP-core; parses §12 syntax |
| 1 | axpc0 builds `compiler/` | `axpc1` |
| 2 | axpc1 builds `compiler/` | `axpc2` |
| 3 | axpc2 builds `compiler/` | `axpc3`, **byte-identical** to `axpc2` |

**AXP-core: what `axpc0` must support**
- `let/var/const/static`;
- `struct` + methods, `interface` (static dispatch);
- tagged `enum` + `match`/`is`;
- `T|E` + `try`/`catch`, `?T`/`??`/`?.`;
- `*T`, `&`, slices, arrays;
- `for/while/loop`, labelled `break`;
- basic generics, `defer`/`errdefer`;
- `using`/`temp`, arenas, `alloc/free`;
- `sizeof/alignof/offsetof`;
- non-capturing anonymous functions;
- `module`/`use ... as`;
- `@inline/@noinline/@cold/@used/@constructor`.

**Directory restrictions**
- **`runtime/`** may additionally use:
  - an `asm` subset: `syscall`, `cpuid`, `xgetbv`, `rdtsc`, `mov`, `jmp`;
  - `@naked`;
  - `syscall6`.

  axpc0 supports all of these.
- **`compiler/` (self-hosted source) must NOT use:**
  - `asm`, `@naked`;
  - `volatile`, `atomic<T>`, `vec<>`;
  - `@soa`/`@packed`;
  - `@cpu_dispatch`/`@multiversion`/`@target`, `@fast_math`;
  - capturing closures;
  - `@extern` FFI;
  - `become` (may be relaxed after M9).

  CI enforces this with `axp check --core`.

**Determinism rules** (axpc0 and the self-hosted compiler)
- **Never iterate a `set`/`frozenset`** where it can affect output. Use `dict` or `sorted(...)` with explicit keys.
- Never sort or hash by `id()` or by address.
- No timestamps in output. Always use `sorted(os.listdir(...))`.
- Store float constants as bit patterns (`struct.pack`).
- **`repro` check from M4:** build twice, with `PYTHONHASHSEED=1` and `PYTHONHASHSEED=2`. The outputs must be identical.
- After self-hosting, commit `seed/axpc-seed`. The Python path stays as the reference bootstrap.

---

## 6. Repository layout
```
axp/
  PLAN.md  RULE.md  PROGRESS.md  README.md
  docs/spec/      syntax.md types.md semantics.md memory.md layout.md abi.md ir.md elf.md altinstr.md
                  determinism.md asm.md aliasing.md attributes.md mitigations.md bench.md
                  machine-model.md prelude.md
  bootstrap/axpc0/
    lexer.py parser.py ast.py diag.py fmt.py
    sema/{collect,resolve,layout,consteval,check,mono}.py   hir.py
    ir/{ir,builder,verify,interp,textfmt}.py   ir/passes/*.py
    target/target.py
    target/x86_64/{isel,mir,twoaddr,regalloc,frame,opcodes,encode,relax,asm,abi}.py
    target/x86_64/machine/{schema,skylake,icelake,sapphirerapids,zen3,zen4,zen5}.json
    target/arm64/      (empty until the arm64 track, §13)
    elf/{layout,reloc,writer,altinstr}.py   driver.py
  runtime/x86_64/ start.axp syscall.axp altinstr.axp
  runtime/        ctx.axp arena.axp panic.axp
  std/            prelude/ mem/ math/ fmt/ io/ collections/ cpu/ simd/ thread/
  compiler/       self-hosted compiler (.axp, AXP-core only)
  tests/          parse/ diag/ sema/ layout/ ir/ encode/ abi/ run/ repro/
  bench/          nbody spectral-norm mandelbrot memcpy-nt json-parse ... (+ C baselines)
  tools/          run_tests.py bench.py check_commits.py
  .github/workflows/ci.yml
```

**Machine model at M0** (`machine-model.md` + `target/x86_64/machine/*.json`): every target has a fully structured file with empty data. The data is imported from uops.info in M10.
- **Per target:** `decode_width`, `rob_size`, `ports[]`, `l1d/l2/l3 {size, latency, line}`, `uop_cache_size`, `branch_mispredict_penalty`, `avx512_downclock`.
- **Per instruction form:** `{mnemonic, operands, uops, ports, latency, recip_throughput, macro_fusible, zero_idiom, false_dep}`.

---

## 7. Milestones (x86_64)

| M | Scope | Done when |
|---|---|---|
| **M0** | Spec in `docs/spec/*` split out of this plan; machine-model schema + skeleton JSON; `prelude.md`; repo skeleton; CI on GitHub Actions | All spec files exist; every code block is a parse test from M1 (except the intentionally-wrong tables in §12.7/§12.10); CI green |
| M1 | Lexer and parser for **§12 syntax** (precedence §12.5b, generic rule §12.4); AST; diagnostics with fix-its (§12.7); `axp fmt` | Every spec example parses; AST and diag golden tests; `axp fmt` is idempotent |
| M2 | 6-pass Sema, layout engine, const-eval, `let/var`, interfaces | Layout golden tests (packed/align/soa/enum); errors for SoA `&`, non-exhaustive match, closure capture, assigning to `let`, missing interface method |
| M3 | AXP-IR, Braun SSA, verifier, interpreter | `tests/run/*` pass on the interpreter |
| M4 | Encoder **base x86-64 + SSE2 + VEX**, relaxation, relocation, ELF writer (no EVEX) | Hello world runs natively on the x86_64 CI runner; encodings match `objdump`; `repro` passes |
| M5 | ISel, two-address/fixed-reg, linear scan, frame, AXP-ABI (CF error union, syscall), atomics, `become`, `select`, runtime `asm` subset | Every `tests/run` matches the interpreter natively; atomics litmus tests pass |
| M6 | Runtime + core std (Context, r14 cold path, VM arena, `using`, `temp`, defer, panic, static, constructors), vDSO, hugepage/prefault, debug allocator, single-thread `Heap`, scalar `std.math`, MXCSR default + `@denormal` | 10⁸ allocations; 16 MiB costs exactly one `mprotect` (`strace`); `openat` takes a literal without copying; `try` through `defer` + `using` is correct; `clock_gettime` makes no syscall; debug catches double-free |
| M7 | Core optimizer (§10.B) | Scalar benches ≤ 1.3× `gcc -O3`; function benches ≤ 1.3× the fastest of C, Rust and Zig |
| M8 | Full SIMD (§10.C), EVEX, `.altinstructions`, `@cpu_dispatch`, vector `std.math` | saxpy/dot/stencil ≥ 90% of FMA peak; memcpy-nt ≥ 90% of STREAM; softmax ≥ 70% of FMA peak with `math.fast.exp`; vector and scalar `std.math` bit-identical; all % numbers measured on `bench-x86_64` |
| M9 | Self-host | `axpc2 == axpc3`; seed committed; `axp check --core` passes |
| M10a | Calling conventions + IPRA, RegAlloc upgrade (splitting, rematerialisation, graph colouring for hot functions) | Scalar benches ≤ 1.15× `gcc -O3 -march=native` |
| M10b | Machine-model data, scheduling, x86 peepholes, alignment/JCC, code layout; calibration loop: predicted vs measured cycles on 20 kernels within ±15% | Scalar benches ≤ 1.0× `gcc -O3 -march=native`; function benches ≤ 1.0× the fastest of C, Rust and Zig (median, none > 1.5×) |
| M11 | PGO (§10.E) | PGO gains ≥ 10% on the self-hosted compiler |
| M12 | Multicore + I/O (§10.F), per-thread `Heap` with remote free and transfer cache | Parallel scaling ≥ 90%; allocator-contention bench scales ≥ 90% and is within 10% of mimalloc; io_uring reaches NVMe bandwidth |
| M13 | Accelerators (§10.G) | GEMM ≥ 80% of CPU peak; a `@gpu` kernel runs on Vulkan |
| M14 | DWARF, C FFI, stack-capturing closures, LSP, range types `int(a to b)` | gdb steps by line; C variadic calls work; layout golden tests for range types |

**Actual execution order: M9 runs right after M6, ahead of M7/M8** (decided 2026-12-17, after M5's
RegAlloc round). The numbering above is kept as-is (every existing reference to "M5"/"M6"/etc. in
`PROGRESS.md`, commit messages and code comments stays valid), but the table's top-to-bottom order is
not the build order from here on:
- Self-hosting (`axpc2 == axpc3`) only needs a *correct* M5 (RegAlloc + ABI) and M6 (runtime, Arena,
  `defer`/`using`/`temp`, basic file I/O) -- it needs none of M7's optimizer or M8's SIMD/EVEX to pass.
  `axpc1`'s codegen can be unoptimized (2-3x slower than `-O3`) and still compile `compiler/` far faster
  than `axpc0` (Python) does, simply by being native code with no GC.
- M7 (core optimizer) and M8 (SIMD/EVEX/`.altinstructions`) are the largest, hardest pieces in the whole
  plan. Writing them once in Python inside `axpc0` and then porting all of it into `compiler/` after M9
  would be double the work for no benefit, since `compiler/`'s own AXP-core restriction
  (`axp check --core`, §5) never needed Python to implement any of M7/M8's features in the first place.
- Once `axpc2 == axpc3` and `seed/axpc-seed` is committed, **`bootstrap/axpc0` is frozen**: no M7-M14
  feature (`vec<>`, EVEX, `@cpu_dispatch`, PGO, `io_uring`, arm64, ...) is ever added to it. It keeps
  three permanent roles after that point -- an auditable from-source bootstrap (rebuild `axpc1` from
  readable Python instead of trusting only a committed binary seed), the `ir/interp.py` oracle used
  while writing every later optimizer/codegen pass, and nothing else. `tools/run_tests.py`, `bench.py`
  and other CI scripts stay Python regardless, since they are tooling, not the compiler.
- Practically: finish M5 -> M6 on `axpc0` (correctness and determinism only, no deep optimization
  attempted in Python), self-host immediately (M9), freeze `axpc0`, then write M7 through M14 directly
  in AXP inside `compiler/`, in their existing numbered order.

**First execution batch: M0 → M4.**

---

## 8. Risks and mitigations
- **Wrong encodings:** compare against `llvm-mc`/`objdump` on the CI runner, plus operand fuzzing.
- **Wrong backend output:** differential testing, native vs IR interpreter, for every test.
- **CF clobbered before `jc`:** the MIR verifier checks the epilogue rule and "`jc` right after `call`".
- **Self-host bloat:** `compiler/` uses AXP-core only (§5), checked by `axp check --core`.
- **Silent bugs from default noalias:** debug overlap checks, plus `@may_alias`.
- **Lost determinism:** `repro` runs from M4, and CI greps for set iteration.
- **Huge M7–M13 scope:**
  - work incrementally, driven by benchmarks (SROA → alias → vectorize → IPRA → PGO);
  - heavy passes are written in AXP after M9.
- **Test hardware:** AVX-512/AMX/GPU need real machines. Intel SDE is used for correctness only.
- **Noisy benchmarks on shared CI runners:**
  - the regression gate is > 2% **and** reproducible (median of 5 runs);
  - absolute %-of-peak numbers come only from the self-hosted runner `bench-x86_64` (below).
- **No paid cloud runners.**
  - The free GitHub-hosted runners give relative numbers. Their CPU model varies and often lacks AVX-512.
  - **`bench-x86_64` is the maintainer's own machine registered as a self-hosted runner.** That machine is an Intel Core i5-11400H (Tiger Lake-H) with AVX-512 and no AMX, running under WSL2.
  - It must be registered **before M8**.
  - Its limits (laptop thermals, little or no PMU in WSL2, no core isolation) are recorded in every report.
  - **AMX gates (M13)** stay SKIPPED until an AMX machine exists.
  - Details are in `docs/spec/bench.md` §6.
- **Benchmarks run in Docker:** one pinned image (gcc 14, clang 18, Rust 1.100.1, Zig 0.17.1) with identical limits for every language: fixed cpuset, memory cap without swap, no network (`docker/bench.Dockerfile`, `tools/bench_docker.sh`, `bench.md` §10).
- **CPU feature detection:** `tools/cpu_probe.py` runs in every CI job. Gates needing a feature the runner lacks are SKIPPED, never failed or faked.
- **Correctness of AVX-512/AMX code** on runners without those features is checked through Intel SDE emulation.
- **Spec drift:** every ```` ```axp ```` block in `docs/spec/`, PLAN.md and README.md is extracted at test time into `build/spec_examples/` and parsed in CI from M1. Blocks without `module` are parsed in snippet mode (`syntax.md` §10).

---

## 9. Verification
All commands run on the CI Linux runner (or locally in WSL Ubuntu 22.04):
- `python3 -m bootstrap.axpc0.driver build tests/run/hello.axp -o build/hello`, then `./build/hello` prints `hello` and exits 0.
- `python3 tools/run_tests.py` runs parse → diag → sema → layout → ir-interp → encode → native → repro. On Windows without Linux, the native stage is skipped with a warning.
- `readelf -a build/hello` shows PT_LOAD, `.symtab`, `.note.axp.abi` (plus `.altinstructions` from M8).
- `objdump -d build/hello` shows `lea rsp`/`clc`/`stc` in epilogues and correct rel32 and RIP-relative targets.
- `python3 tools/check_commits.py` confirms that no commit message carries AI names or attribution lines.
- Self-host check: `sha256(axpc2) == sha256(axpc3)`.
- Benchmarks (§10.H): `python3 tools/bench.py --vs gcc-O3,clang-O3,rustc-O3,zig-ReleaseFast --summary`, measured with `perf stat --topdown` where the PMU is available, reported as % of the ceiling (§11.6) and as ratios against C, Rust and Zig; the Markdown report renders on the Actions run summary (`bench.md` §9).

---

## 10. Using the whole machine

**Principle.** Every hardware resource (execution units, SIMD, registers, caches/TLB, DRAM bandwidth, cores, I/O, accelerators) needs all three of:
1. syntax for explicit control;
2. automatic optimisation;
3. a benchmark that measures % of the theoretical peak.

"100%" means **reaching the theoretical peak on measured kernels**. Wherever the optimizer falls short, `asm`, `vec<>` and intrinsics remain the escape hatch.

### 10.A Semantics (M0)
See §1.8.

### 10.B Core optimizer (M7)
- **SROA:** structs, tagged enums and error unions become SSA values.
- **Alias analysis:** noalias, TBAA, distinct allocations, escape analysis (§11.3). Results feed LICM, GVN, DSE and the vectorizer.
- **Scalar passes:** InstCombine, reassociate, GVN-PRE, DSE, sinking, jump threading, and a CFG simplifier that knows what `cmov` costs.
- **Loops:**
  - loop-simplify, LCSSA, IV simplification;
  - unswitch, peel, unroll, fusion, interchange, L1/L2 tiling;
  - idiom recognition for memcpy, memset and popcount.
- **Interprocedural:**
  - cost-model inlining, IPSCCP, constant specialisation;
  - dead-function and dead-argument elimination;
  - pointer-to-value argument promotion;
  - `nocapture`/`pure` inference.
- **Range analysis:** removes bounds checks and redundant extensions, and narrows `int` local arithmetic (§12.3).

### 10.C SIMD (M8)
- **Loop vectorizer:**
  - cost-model choice of VF/UF;
  - AVX-512 masked epilogues or scalar remainders;
  - runtime alias checks when needed.
- **SLP vectorizer:** especially effective on `@soa` data.
- **Special instructions:** gather/scatter, compress/expand, `vpermb/vpshufb/vpermt2*`, `vpternlog`, conflict detection.
- **Masks** are a first-class type, `mask<16>`.
- **Vector width:** 256-bit by default; 512-bit with `@vectorize(512)` or on CPUs that do not downclock.
- **Vector math library (`std.math`, M8):**
  - Every transcendental has `vec<float32, 4|8|16>` and `vec<float64, 2|4|8>` forms in both accuracy tiers (§1.6), written in AXP with `@cpu_dispatch(avx512, avx2, sse2)`.
  - The loop vectorizer maps scalar `math.*` calls in a loop to the vector forms, so `exp` inside softmax never falls back to a scalar call.
  - **Accuracy is tested** against a high-precision reference (exhaustive for float32 unary functions, randomised for float64). ULP bounds are CI gates.

### 10.D Microarchitecture-aware codegen (M10)
- **Calling conventions:** `internal` functions get custom conventions plus IPRA. The frozen ABI applies only at `abi_frozen` boundaries.
- **RegAlloc:**
  - linear scan with splitting, rematerialisation and spills outside loops;
  - later, graph colouring or PBQP for hot functions.
- **Machine model:** `target/x86_64/machine/*.json` (§6).
- **Scheduling:** list scheduling before and after RegAlloc; modulo scheduling for FP loops.
- **Peepholes:** keep `cmp/test`+`jcc` fusible, zero idioms, false-dependency breaking, avoid partial-register and partial-flag stalls, three-operand `lea`, multi-byte NOPs.
- **Alignment:**
  - functions at 16/32 bytes;
  - hot loops at 32/64 bytes;
  - JCC-erratum padding.
- **Branch-free code:** `cmov/setcc/blend` for unpredictable branches.
- **SIMD hygiene:** `vzeroupper` at boundaries; never mix SSE and VEX.
- **Layout:** a `.text.cold` section, hot block chains, C3 function ordering.

### 10.E PGO (M11)
- **`--profile-instrument`:** spanning-tree edge counters written to `.axprof`.
- **`--profile-sample`:** `perf_event_open` + LBR sampling (AutoFDO-style).
- **Profile consumers:** inlining, code layout, hot/cold splitting, `cmov`, unroll, vectorize, RegAlloc.
- `.axprof` has a deterministic format.

### 10.F Memory, cores, I/O (M6, M12)
- **Cache and TLB:**
  - `MAP_HUGETLB` or THP;
  - optional prefaulting;
  - `@prefetch(distance: N)` plus automatic stride prefetching;
  - non-temporal stores above the L3 size (read from `cpuid` leaf 4).
- **Threads:**
  - raw `clone`, with a per-thread Context (r15) and temp arena (r14) in `fs:` TLS;
  - futex;
  - per-thread `Heap` (§2), with no lock on the fast path;
  - Chase-Lev work stealing;
  - `parallel for $i, $v in $a { }` (`parallel` is contextual) for block-partitioned loops;
  - `sched_setaffinity`, with the topology read from `cpuid` and `/sys`.
- **NUMA:** `mbind`/`set_mempolicy`, one arena per node, first-touch placement.
- **I/O:** io_uring (SQPOLL, registered buffers and files, `O_DIRECT`), `splice`/`sendfile`.
- **Cheap syscalls:** vDSO (found through `AT_SYSINFO_EHDR`), `rdtscp`.

### 10.G Accelerators (M13)
- **CPU extensions:**
  - AMX (permission via `arch_prctl`), AVX512-VNNI/BF16/FP16, AVX-VNNI;
  - AES-NI, VAES, SHA-NI, PCLMUL/VPCLMUL, GFNI;
  - BMI2 `pext/pdep`, `rdrand/rdseed`.

  All are exposed both as intrinsics (`cpu.*`) and as std kernels.
- **GPU:** a self-written **SPIR-V compute** emitter.
  - Kernels are declared `@gpu function k(...)`, launched with `gpu.dispatch(k, $grid, ...)`, and use `gpu.Buffer<T>`.
  - Loading `libvulkan.so` needs minimal dynamic ELF support (`PT_INTERP`, `DT_NEEDED`, PLT/GOT), used only when `@gpu` is present.
  - **Risks:** Vulkan support in WSL2 is limited, so GPU testing needs native Linux. There is no direct SASS path for NVIDIA; PTX is the fallback.

### 10.H Benchmarks
| Class | Benchmarks | Baseline |
|---|---|---|
| Scalar | nbody, spectral-norm, fannkuch, binary-trees (arena), self-hosted compiler | gcc/clang `-O3 -march=native` |
| SIMD | saxpy, dot, 2D stencil, mandelbrot, softmax (uses `math.fast.exp`), spectral-norm | % of FMA peak |
| Vector math | throughput of `exp/log/pow/sin/tanh` over 1M floats, both tiers; ULP error | SLEEF, glibc libmvec |
| Memory | STREAM copy/triad, memcpy-nt, GUPS | % of STREAM; TLB misses |
| Multicore | parallel sort, parallel stencil, histogram | Scaling efficiency |
| Allocator contention | N threads × alloc/free mixes (16 B – 4 KiB), producer/consumer cross-thread free, larson-style | mimalloc, jemalloc; scaling efficiency |
| Accelerators | GEMM fp32/bf16, AES-GCM, SHA-256 | OpenBLAS/oneDNN, OpenSSL |
| I/O | Sequential/random reads via io_uring | fio |
| Real code | json-parse, regex (compile-time DFA), interpreter loop (threaded via `become`), swiss hashmap, sort | simdjson, RE2/Hyperscan, Lua 5.4 / LuaJIT `-joff`, abseil, pdqsort/vqsort |
| **Function level** | ~17 single functions (sum, dot, saxpy, memchr, utf8-validate, parse-u64, fnv1a, crc32c, binary search, small sort, 4×4 matmul, fib, tail dispatch, error path, arena alloc) implemented identically in AXP, C, Rust and Zig, measured in ns and cycles per call, with matching checksums (`bench.md` §4) | `gcc -O3`, `clang -O3`, `rustc -C opt-level=3 -C target-cpu=native` (safe and unchecked), `zig -O ReleaseFast/ReleaseSafe` (0.17.1, pinned) |

Each benchmark reports time, IPC, top-down metrics and % of its ceiling (§11.6). CI blocks commits that regress more than 2%.

---

## 11. M0 foundation decisions

### 11.1 Inline `asm` (`asm.md`; parser/Sema M1–M2, IR M3, lowering M5)
- **Syntax:** Intel syntax, assembled by the compiler itself from `opcodes.py` (§4.3).
  ```axp
  var $hi: uint32 = 0;
  let $lo = asm("rdtscp", out("eax") uint32, out("edx") $hi, clobber("ecx"), options(nomem, nostack));
  asm("lock xadd [{p}], {v}", p: in(reg) $ptr, v: inout(reg) $delta);
  asm("vpdpbusd {acc}, {a}, {b}", acc: inout(zmm) $acc, a: in(zmm) $x, b: in(zmm) $y,
      options(pure, nomem, preserves_flags));
  ```
- **Operands:**
  - `in(reg|xmm|ymm|zmm|kreg|"rax"...)`, `out`, `lateout`, `inout`, `inlateout`;
  - `const N`, and `sym fn_or_static` (relocated through §4.4);
  - local labels `1:` with `jmp 1b` / `1f`;
  - `out`/`inout` operands must be `var`.
- **Options:** `pure`, `nomem`, `readonly`, `preserves_flags`, `nostack`, `noreturn`, `clobbers_ctx`.
- **Defaults** (no options): the asm is volatile, reads and writes all memory, and clobbers flags.
- **RegAlloc interaction:**
  - operands are precoloured (§4.2);
  - no live range crosses a clobbered register;
  - **r14/r15 are forbidden** unless `options(clobbers_ctx)` is given (the compiler then saves and restores them);
  - without `nostack`, `rsp` is 16-byte aligned.
- **Forbidden placements and contents:**
  - asm between a `call` and its `jc`;
  - rel32/RIP-relative references inside altinstr replacements.
- `@naked function` bodies contain only asm. `global_asm("...")` provides module-level asm.

### 11.2 `volatile` (`types.md` + `semantics.md`; IR M3)
- `*volatile T` makes every access through the pointer volatile. One-off accesses use `volatile_load<T>($p)` / `volatile_store($p, $v)`.
- **Semantics:**
  - each access is exactly one instruction of exactly the declared width;
  - order is kept relative to other volatile accesses and asm;
  - never merged, split, widened, removed, hoisted or vectorized;
  - aligned accesses of ≤ 8 bytes are single-copy atomic.
- **Not a synchronisation tool** (use `atomic<T>`), and not a replacement for non-temporal stores.
- **MMIO/DMA:** `cpu.clflush/clflushopt/clwb` and `fence`. std `mmio.Reg<T>` wraps `*volatile T`.
- **IR:** a `volatile` flag. Tests prove that no pass touches volatile accesses.

### 11.3 Aliasing (`aliasing.md`; used from M7)
- **"Based on":** q is based on p when q derives from p by pointer arithmetic, field access, slicing, a pointer cast, or `&$p.f`.
- **The `noalias` contract:**
  - During a call, if a byte is accessed through parameter p **and** written by any means, every access to that byte must be based on p.
  - Two read-only parameters may overlap.
  - A violation is **UB in release** and a **trap in debug** (overlap check).
  - `@may_alias` lifts the contract.
- **TBAA:** accesses of different types do not alias, **unless**:
  1. one side is `byte`/`int8`;
  2. the types differ only in signedness;
  3. one type contains the other;
  4. `@may_alias` is present.

  Type punning goes only through `bitcast`, `mem.copy` or `byte` access. `--no-strict-aliasing` disables TBAA.
- **Escape.** An address escapes when it is:
  - stored into escaped memory;
  - passed to a non-`nocapture` parameter (`nocapture` is inferred by a whole-program fixpoint or asserted with `@nocapture`);
  - returned;
  - cast to an integer (`$p as uint`);
  - given to asm without `nomem`;
  - used atomically.

  A non-escaping object cannot be modified by any call. **Exposed provenance:** `$n as *T` may alias any allocation that was ever cast to an integer.
- **`@malloc_like`** (`alloc`, `arena_alloc`, the `r14` hot path) returns memory that aliases nothing live.

### 11.4 Function attributes (`attributes.md`)
| Attribute | Meaning |
|---|---|
| `@inline` / `@always_inline` / `@noinline` / `@flatten` | Hint / mandatory (error if impossible) / forbid / inline every callee |
| `@noreturn` (or return type `never`) | Code after the call is `unreachable` |
| `@cold` / `@hot` | Code layout and inlining |
| `@naked` | No prologue/epilogue; asm only |
| `@section("name")` | Place a function or static in a custom section |
| `@constructor(prio)` / `@destructor(prio)` | Recorded in `.axp_init` / `.axp_fini`. `_start` runs them in ascending `(prio, mangled name)` before `main`; fini runs in reverse at exit |
| `@weak` | Strong definition wins, otherwise weak (resolved whole-program) |
| `@alias("sym")` | Another symbol at the same address |
| `@used` | Never removed by DCE; always in `.symtab` |
| `@extern("C")` / `@export_c` / `@abi_frozen` | FFI/ABI boundaries; disables IPRA |
| `@target(...)` / `@cpu_dispatch(...)` / `@multiversion` | §1.8, §4.5 |
| `@align(N)` | Function start alignment (on a struct: type alignment) |
| `@pure` / `@const` / `@malloc_like` / `@nocapture` / `@may_alias` | Inferred by the compiler; user assertions are checked in debug where possible |
| `@optimize("size" \| "speed")` | Per-function optimisation level |
| `@soa` / `@packed` / `@align(N)` (struct) | Layout (§2, §11.10) |
| `@overflow(trap)`, `@fast_math(...)`, `@denormal(fast\|ieee)`, `@unroll(N)`, `@vectorize(W)`, `@prefetch(...)` | §1.8 |
| `@when(arch: "x86_64")` | Conditional compilation per architecture (§13) |

### 11.5 CET and retpoline (`mitigations.md`)
- **How Linux enforces CET:** only when the ELF **opts in** through `.note.gnu.property`. Shadow stacks are opt-in since kernel 6.6; userspace IBT is not in mainline. A static ELF without the note is **not** forced into CET.
- **v1 (M0–M9): no CET support.** No `endbr64`, no note. The README says so.
- **`--cet` (M10):**
  - `endbr64` at every indirect-branch target (jump tables use `endbr64` or `notrack`);
  - an `IBT|SHSTK` note;
  - context switching in M12 handles shadow-stack tokens.
- **Retpoline:** off by default. Options: `--retpoline` (thunks `__axp_retpoline_<reg>`) and `--lfence-indirect`.
- **W^X:** if `mprotect(RW)` on `.text` is refused, fall back to a **dispatch table in `.data`**. The program stays correct, at the cost of one indirect branch.

### 11.6 Performance ceilings per workload class (`bench.md`)
| Class | Ceiling | Met when |
|---|---|---|
| Compute-bound (vector) | `cores × GHz × FMA ports × lanes × 2` | ≥ 90% (1 core), ≥ 85% (all cores) |
| Compute-bound (scalar) | Best hand-written C on `gcc/clang -O3 -march=native` | ≤ 1.0× |
| Memory bandwidth | STREAM triad on that machine | ≥ 90% |
| Memory latency | `accesses × DRAM latency / MLP` of the hand-written version | Matches C; MLP ≥ reference |
| Branch-bound | Bad speculation of the best branch-free version | < 5% |
| Frontend-bound | uop-cache/DSB hit rate | Frontend bound < 10% |
| I/O-bound | `fio` | ≥ 95% |
| Multicore | Linear scaling up to physical cores | ≥ 90% |
| Real code | Best library (simdjson, RE2, LuaJIT `-joff`, ...) | Within 5% |
| Function | The fastest of the C, Rust and Zig versions of the same function | ≤ 1.0× per call (M10b); ≤ 1.3× (M7) |

**Stop rule:** once a kernel meets its threshold, stop optimising it and move to the benchmark furthest from its ceiling.

### 11.7 Real-world benchmarks
See §10.H: json-parse, regex, interpreter loop, hashmap, sort.

### 11.8 Nested `try`
- Each `try` site has its own error vreg `err_N`, written **before** any cleanup runs.
- Cleanups run from the innermost scope outwards, with the error carried as a block argument.
- **`try` is forbidden inside `defer`/`errdefer`.** Errors raised there must be handled locally with `catch`.

### 11.9 Scope-exit checking
- The IR has `scope_enter(id, kind)` / `scope_exit(id)` for `using`, `temp` and `defer`.
- **ScopeBalance** (a dataflow check): on every path to `ret`/`become`/`unreachable`, the scope stack is empty and the cleanups ran in LIFO order.
- At MIR level, every `ret` sees `r14`/`r15` equal to their values at function entry.
- `become` inside `using`/`defer`/`temp` is a compile error.
- `panic` is `noreturn` and **never unwinds**.

### 11.10 `alloc_slice<T>` for `@soa`
- One 64-byte-aligned block, columns in field order.
- Column i starts at `align_up(end_{i-1}, max(alignof(F_i), 64))` and spans `round_up(len × sizeof(F_i), 64)`. The padding allows full-vector tail loads.
- `@soa(align: 4096)` overrides the 64.
- The header is `{*F1, ..., *Fk, len: uint}`; free through `*F1`. Golden tests live in `tests/layout/`.

### 11.11 `match` on enums with payloads
- A scrutinee that is a **place** expression (`$v`, `*$p`, `$a[$i]`, `$s.f`) is **not copied as a whole**.
- **Bindings:**
  - `A($x)` copies the field (usually free thanks to SROA);
  - `A(&$x)` gives `$x: *T` pointing into the payload, and is allowed only on places;
  - example: `match *$p { Bin(&$op, $l, $r) => ... }`.
- Temporaries (call results) allow copy bindings only.
- `&` bindings are forbidden for enums stored in SoA columns.
- Bound names behave like `let`. Use `&` bindings to mutate the payload.

---

## 12. Canonical syntax (`syntax.md`)

**Frozen user decisions**
- **Keep `$` for variables.** It need not look like PHP, but it must **read close to plain English**.
- **Blocks** use `{ }`, and **`;` is mandatory**.
- **`let` is immutable, `var` is mutable.**
- **Numeric ranges** are written with **`until` / `to` + `step`**.
- **Errors** use `T|E` + `try`.
- **`struct` only**, with explicit pointers.
- **No runtime string concatenation or interpolation.**
- **Fixed-width types** are named `int32/uint8/float32`.
- **Guiding rule:** little syntax, much expressive power.

### 12.1 Principles
1. **Code reads as sentences:**
   - `for $p in $particles`, `if $x > 0 and not $done`, `$x as float32`;
   - `if $e is Int($v)`, `for $i in 0 until $n step 4`;
   - `using $arena { }`, `defer close($f);`.
2. **Words for logic, symbols for maths:**
   - logic: `and or not is in as`;
   - arithmetic and bits: `+ - * / % & | ^ ~ << >>`.
3. **`$` removes ambiguity:**
   - `$` marks variables, parameters and field names at declaration;
   - no `$` marks types, functions, modules and constants;
   - access always uses `.`, and **no `$` follows the dot**: declare `$name: string;`, use `$user.name`.
4. **One way to write each thing.**
5. **Complexity unlocks by level** (§12.6), and **every error comes with a fix** (§12.7).

### 12.2 Files, comments, declarations, variables
- **File header:** `module app;`, then imports such as `use std.mem.Arena;` and `use std.io.{open, read};`.
- **`use ... as`:** `use std.mem.Arena as Arn;`, `use std.collections as col;`, `use std.io.{open as io_open, read};`.
  - An alias is visible only in its file. The symbol table always uses the original name.
  - Importing the same name twice is an error that suggests `as`.
  - Lint expects `PascalCase` for types and `snake_case` for modules.
- **Comments and attributes:** `//`, `/* */`, `///` (doc). Attributes are written `@name` or `@name(args)`.
- **Statements:**
  - `;` and `{}` are mandatory.
  - Conditions take no parentheses. Parentheses are tolerated, and `axp fmt` removes them.
  - **Assignment is a statement, not an expression:** `if $x = 5` is an error that suggests `==`.
- **Declarations put the name first and the type second:**
  ```axp
  let $name = "AXP";              // immutable
  var $count = 0;                 // reassignable
  $count += 1;                    // OK
  $name = "X";                    // ERROR: $name is let. Fix: declare it with var
  let $ratio: float32 = 0.5;      // explicit type
  const MAX = 16;                 // compile-time constant
  static $frames: uint64 = 0;     // global, reassignable
  ```
- **`let` rules:**
  - **`let` freezes the whole value**, struct fields included: `let $v = Vec3(1.0, 2.0); $v.x = 3.0;` is an error.
  - **It does not freeze pointees:** `let $p = alloc(Vec3(...)); $p.x = 3.0;` is fine, because only `$p` itself is immutable.
  - Assigning to an undeclared name is an error. The fix-it suggests `let`/`var`, or "did you mean `$y`?".
  - `for` loop variables and `match` bindings are always `let`.
- **Mutating methods:** the compiler **infers** which methods write `$self` (whole-program, so no extra syntax). Calling one on a `let` binding is an error that suggests `var`.
- **Why `let`/`var` is mandatory:**
  - it catches misspelled variable names;
  - it shows read-only bindings at a glance;
  - it costs nothing at runtime (SSA does not care).

### 12.3 Types
| Default types (learn first) | Fixed-width types (when the width is observable) |
|---|---|
| `int` (= int64), `uint` (= uint64, pointer-sized), `float` (= float64) | `int8 int16 int32 int64`, `uint8 uint16 uint32 uint64` |
| `bool`, `byte` (= uint8), `string` (= `[]byte`), `zstring` (literal, NUL-terminated) | `float32 float64` |
| `?int` + `null`, `$a ?? $b`, `$p?.x` | `?*T` (null niche, no extra bytes) |
| `[]int`, `[4]int`, literal `[1, 2, 3]` | `vec<float32, 8>`, `mask<16>`, `@soa`, `@packed` |
| `struct` + methods + `$self` | `*T`, `*volatile T`, `&$x`, `*$p`, `atomic<T>` |
| `function(int): int` (function pointer), `never` | `T\|E` (error union) |

- **Which to use:**
  - use `int`/`float` everywhere by default;
  - fixed-width types are **required** when the width is observable: large or hot data fields, arrays, `@soa`/`@packed`, binary I/O, syscalls/MMIO/FFI, `vec<>`, width-exact wrapping.
- **The compiler may narrow arithmetic on local `int` variables** when range analysis proves the values fit. It **never** changes memory layout and **never** turns `float` into `float32`.
- **Literals are untyped until used.**
  - Without context they default to `int`/`float`.
  - A literal that does not fit its target is an error.
- **Character literals:** `'a'` is a `byte` literal (ASCII). Unicode goes in strings: `"\u{1F600}"`.
- **Type modifiers come first and read left to right:** `[]*Particle` is "slice of pointers to Particle"; `?*Node` is "optional pointer to Node".
- **`.` auto-dereferences** through any number of pointer levels.

### 12.4 Structs, enums, interfaces, functions, generics, casts
```axp
interface Shape {
    function area(): float;
}

struct Circle: Shape {                       // declares conformance
    $r: float;
    function area(): float { return PI * $self.r * $self.r; }
}

struct Vec3 {
    $x: float;
    $y: float;
    $z: float = 0.0;                         // default value
    function len(): float { return sqrt($self.x * $self.x + $self.y * $self.y + $self.z * $self.z); }
    function scale($k: float) { $self.x *= $k; $self.y *= $k; $self.z *= $k; }   // writes $self (inferred)
    static function zero(): Vec3 { return Vec3(0.0, 0.0); }
}

enum Expr { Int($v: int), Bin($op: Op, $l: uint32, $r: uint32), Nil }
enum Op: uint8 { Add = 1, Sub = 2 }

function total<T: Shape>($items: []T): float {
    var $sum = 0.0;
    for $s in $items { $sum += $s.area(); }
    return $sum;
}

let $a = Vec3(x: 1.0, y: 2.0);               // named arguments, value on the stack
var $b = Vec3.zero();
$b.scale(2.0);                               // OK because $b is var
let $p = alloc(Vec3(1.0, 2.0, 3.0));         // *Vec3, explicit allocation
defer free($p);
let $m = max<int64>($i, $j);                 // direct generic call, no turbofish
let $cb: function(int): int = function ($x: int) => $x * 2;
let $n = $a.len() as int;
```
- **Structs:**
  - Built with `Type(...)`, using positional or named arguments. Fields with defaults may be omitted.
  - There is no `new` and no hidden constructor. Write a `static function` for complex construction.
- **Interfaces:**
  - Declared with `interface Name { function ...; }`.
  - A struct conforms with `struct X: A, B { }`. A missing method is reported with the full list.
  - Dispatch is static only, through generics `<T: Shape>`; there is no hidden vtable. For dynamic dispatch, write an explicit table of `function(...)` values.
- **Enums:**
  - Variants are separated by commas.
  - Inside `match`, or wherever the expected type is known, `Circle($r)` is short for `Shape.Circle($r)`.
- **Functions:**
  - Named arguments and default parameters are resolved at compile time.
  - Omit `: type` for functions that return nothing.
  - Anonymous functions reuse the `function` keyword. The function-pointer type is `function(A, B): R`.
- **Generic calls are written `name<T>(...)`, with no turbofish:**
  - Because variables always start with `$`, `max<int64>($a, $b)` cannot be confused with `$a < $b`.
  - Parser rule: when an identifier without `$` is followed by `<`, try to parse a type list. If that succeeds **and** the next token after the closing `>` is `(`, `.` or `{`, it is a generic; otherwise it is a comparison. So `MAX < N` between two constants is still a comparison.
  - **Adjacency means the next token**, so whitespace is insignificant: `max<int64> ($a)` is still a generic call.
  - **No valid program changes meaning under this rule.** The comparison reading `A < B > (x)` would be a chained comparison, which is already an error (§12.5b).
  - `axp fmt` writes generic arguments without spaces (`max<int64>(`) and comparisons with spaces (`$a < $b`).
  - In type position (after `:`), `<...>` is always generic.
- **Casts:** only `$x as T`. `bitcast<T>($x)` is a separate function.
- **Type intrinsics:** `sizeof(T)`, `alignof(T)`, `offsetof(T.field)`.
- **Visibility:** public program-wide by default; `private` restricts to the module.

### 12.5 Control flow and strings
```axp
if $x > 0 and not $done { ... } else if $x == 0 { ... } else { ... }

while $running { update(); }
loop { if $ok { break; } }                   // infinite loop

for $item in $items { ... }                  // values
for $i, $item in $items { ... }              // index and value
for $i in 0 until $n { ... }                 // 0 .. n-1 (end excluded)
for $i in 1 to 10 { ... }                    // 1 .. 10 (end included)
for $i in 0 until $n step 8 { ... }
for $i in $n to 0 step -1 { ... }            // counting down

outer: for $y in 0 until $h {
    for $x in 0 until $w { if $hit { break outer; } }
}

let $kind = match $code {
    0      => "ok",
    1 | 2  => "retry",
    3 to 9 => "client",
    else   => "unknown",
};
if $s is Circle($r) { ... }
if $c in 'a' to 'z' { ... }
```
- **Ranges:**
  - Exactly two forms: `a until b` (end excluded) and `a to b` (end included).
  - `step` is optional and defaults to `1`. It must be non-zero (checked in debug when not constant), and its sign gives the direction.
  - Range loops always lower to counted loops with no allocation.
- **`match`** must be exhaustive; `else =>` is the default arm.
- **Strings:**
  - literals are `"..."` with the escapes `\n \t \x41 \u{1F600}`;
  - no interpolation;
  - adjacent literals are concatenated at compile time;
  - at runtime use `fmt.cat(...)` (explicit allocation) or `print/println/printf` (formats checked at compile time, written straight to the buffer).
- **String methods allocate nothing implicitly:**
  - `$s.len`, `$s.contains("x")`, `$s.starts_with("x")`, `$s.find("x")`;
  - `$s.slice(1, 4)` and `$s.trim()` return sub-slices without copying;
  - `$s.split(",")` returns an iterator;
  - `parse<int>($s)` returns `int|ParseError`.

### 12.5b Operator precedence (high → low)
| Level | Operators | Notes |
|---|---|---|
| 1 | `.f`, `.m()`, `f()`, `[i]`, `?.`, `name<T>` | Postfix, left-associative |
| 2 | `-x`, `~x`, `&$x`, `*$p`, **`try`** | Prefix. **`try` binds looser than the postfix chain**: `try $dir.open("a")` is `try ($dir.open("a"))`; `try f().g()` is `try (f().g())`. If `f()` returns `T\|E`, that is an error suggesting `(try f()).g()` |
| 3 | `as` | `$a + $b as int` is `$a + ($b as int)` |
| 4 | `* / % *%` | |
| 5 | `+ - +% -% +\| -\|` | |
| 6 | `<< >>` | |
| 7 | `&` | |
| 8 | `^` | |
| 9 | `\|` | Bitwise or in expressions; in type position `\|` is the error union |
| 10 | `to`, `until` (+ `step`) | Only in `for ... in`, `match` and `in` |
| 11 | `== != < <= > >= is in` | Non-associative: `$a < $b < $c` is an error |
| 12 | `not` | `not $a == $b` is `not ($a == $b)` |
| 13 | `and` | |
| 14 | `or` | |
| 15 | `??` | Right-associative |
| 16 | `catch` | `f() catch $e { ... }` binds loosest |

Assignment (`= += -= *= ...`) is a **statement** and does not appear in this table.

### 12.6 Learning levels
| Level | Learn | Can write |
|---|---|---|
| 1 | `let/var`, `int/float/bool/string`, `function`, `if/while/for in/match`, `struct` + methods, `print`, `[]int` | Algorithms, simple CLIs; no pointers or allocators yet |
| 2 | `T\|E` + `try`/`catch`, `?T`, `??`, `defer`, payload enums, `is`, generics, `interface`, `module`/`use` | Real programs with error handling and files |
| 3 | `*T`, `&$x`, `alloc/free`, `using $arena`, `temp`, fixed-width types | High-performance memory management |
| 4 | `@soa`, `@packed`, `vec<>`, `atomic<T>`, `@fast_math`, `parallel for`, hints | Hot code, SIMD, threads |
| 5 | `asm`, `volatile`, `@naked`, `@cpu_dispatch`, `@section`, `@when` | Runtimes, drivers, hand-written kernels |

`main` comes with a Context and a global arena. Level-1 programs perform no allocation calls at all.

### 12.7 Diagnostics with fix-its (`diag.py`, M1–M2)
Diagnostics use the format `file:line:col`, underline the span, and always carry a **fix-it**. They recognise habits from C, JS, PHP and Python:

| Habit | Diagnostic |
|---|---|
| `$x = 1;` without a declaration | Suggest `let $x = 1;` / `var $x = 1;`, plus "did you mean `$y`?" |
| Assigning to a `let` | Suggest declaring it with `var` |
| `&&`, `\|\|`, `!` | Suggest `and`, `or`, `not` |
| `->`, `::`, `\` | Suggest `.` |
| `$user.$name` | No `$` after `.`; suggest `$user.name` |
| `elseif`, `foreach ($a as $v)`, `for (;;)`, `0..10` | Suggest `else if`, `for $v in $a`, `loop`, `0 until 10` |
| `#[inline]`, `(int)$x` | Suggest `@inline`, `$x as int` |
| `i32`, `u8`, `f32`, `usize` | Suggest `int32`, `uint8`, `float32`, `uint` |
| `"Hi $name"`, `$a . $b` | Suggest `print("Hi ", $name)` or `fmt.cat(...)` |
| `new User()`, `class Foo` | Suggest `User(...)` / `alloc(User(...))`, `struct Foo` |
| `int\|string` | Suggest a payload `enum` |
| `throw`, `try { } catch` | Suggest `return IoError.NotFound;`, `try f()`, `f() catch $e { }` |
| `if $x = 5` | Suggest `==` |
| `try f().g()` where `f` returns `T\|E` | Suggest `(try f()).g()` |
| Type mismatch | Show expected vs actual type and point at the declaration |

### 12.8 Keywords
**35 reserved words**, all common English:
`module use function return let var const static struct enum interface private if else while loop for in break continue match is as and or not defer errdefer using try catch null true false asm`

**Contextual keywords** (usable as names elsewhere):
- `to`, `until`, `step` in ranges;
- `temp` in `temp { }` and `using temp`;
- `become` after `return`;
- `volatile` in pointer types;
- `parallel` before `for`.

`self` is not a keyword: `$self` is an implicitly declared method variable.

### 12.9 Tools
- **`axp fmt`** (from M1): one style, no options. It normalises spacing around `<`/`>` (generic arguments tight, comparisons spaced; §12.4).
- **`axp explain E0123`:** explains an error code with examples.
- **`axp check --core`:** enforces the AXP-core subset in `compiler/` (§5).
- **Golden tests** for every row of §12.7 live in `tests/diag/`.

### 12.10 Quick reference for PHP users (drives §12.7 fix-its)
| PHP | AXP |
|---|---|
| `namespace a\b;` / `use a\b\C as D;` | `module a.b;` / `use a.b.C as D;` |
| `$x = 5;` | `let $x = 5;` or `var $x = 5;` |
| `function f(int $a): int` | `function f($a: int): int` |
| `class C { public int $f; }` | `struct C { $f: int; }` |
| `$o->f`, `C::m()`, `E::A` | `$o.f`, `C.m()`, `E.A` |
| `#[Attr]` | `@attr` |
| `match ($x) { default => }` | `match $x { else => }` |
| `foreach ($a as $i => $v)` | `for $i, $v in $a` |
| `&&` `\|\|` `!` | `and` `or` `not` |
| `$this` | `$self` |
| `(int)$x` | `$x as int` |
| `fn($x) => $x * 2` | `function ($x: int) => $x * 2` |

### 12.11 Prelude (`prelude.md`, auto-imported, available from M1)
- **Types:** everything in §12.3, plus `Ordering`, `Allocator`, `Arena`.
- **Constants:** `KiB`, `MiB`, `GiB` (type `uint`), `PI`, `E`, `INF`, `NAN`.
- **Output:** `print`, `println`, `printf`, `eprint`, `eprintln`.
- **Memory:** `alloc`, `alloc_slice`, `free`, `to_z`.
- **Types and bits:** `sizeof`, `alignof`, `offsetof`, `bitcast`, `ptr_diff`.
- **Errors and hints:** `panic`, `assert`, `unreachable`, `assume`, `likely`, `unlikely`, `select`.
- **Maths:** `min`, `max`, `abs`, `sqrt`, `floor`, `ceil`, `is_nan`.
- **Parsing:** `parse<T>`.
- **Modules available by prefix** without `use`: `fmt`, `mem`, `cpu`, `math`.

Other modules (`io`, `collections`, `simd`, `thread`, `gpu`, `mmio`) need an explicit `use`.

---

## 13. Multiple architectures: x86_64 first, arm64 later

### 13.1 Separation rules
- **Architecture-independent from M0:** frontend, Sema, layout, AXP-IR, IR optimisation passes, the interpreter, and the shared ELF writer (only `e_machine` and the relocation kinds differ).
- **Architecture-specific**, under `target/<arch>/`:
  - ISel, MIR, two-address lowering, RegAlloc register classes and constraints;
  - frame and ABI, encoder, relaxation;
  - the inline-asm assembler, the machine model;
  - the runtime (`runtime/<arch>/start.axp`, syscalls, altinstr).
- **Target interface** (`target/target.py`, later `compiler/target/`):
  - `reg_classes`;
  - `abi` (arguments, returns, callee-saved and reserved registers);
  - `isel(ir_fn)`, `lower_constraints`, `encode(mir)`;
  - `elf_machine`, `relocs`, `cpu_features`.
- **User code is identical on both architectures.** Only `asm`, `cpu.*`, `@target(...)` and `@cpu_dispatch(...)` are architecture-specific.
  - They must sit under `@when(arch: "x86_64")` / `@when(arch: "arm64")`.
  - Arch-only constructs outside a `@when` branch are a compile error.
- **axpc0 (Python) only has an x86_64 backend.** The arm64 backend is written in AXP in `compiler/` after M9, and works as a cross-compiler from x86_64 hosts.

### 13.2 Draft arm64 AXP-ABI (frozen at ARM-0, not at M0)
| Role | x86_64 | arm64 (draft) |
|---|---|---|
| Context | r15 | **x28** (callee-saved in AAPCS64) |
| Temp cursor | r14 | **x27** (callee-saved in AAPCS64) |
| Integer args | rdi, rsi, rdx, rcx, r8–r11 | x0–x7 |
| Float/vector args | xmm0–15 | v0–v7 |
| Return | rax, rdx, rcx, rsi | x0–x3 |
| Error-union tag | CF, `jc` | **C flag (NZCV)**, `b.cs`. `ldp` and `ret` do not touch flags, so the same epilogue rule applies |
| Red zone | none | none |
| SIMD | SSE/AVX/AVX-512 | NEON, SVE/SVE2 (scalable vectors) |
| Runtime code patching | `mprotect` + write | `mprotect` + write + `dc cvau; ic ivau; dsb ish; isb` (I-cache sync required) |
| FP control | MXCSR (FTZ/DAZ, rounding), preserved across calls | FPCR (FZ, RMode), preserved across calls; `@denormal(fast)` sets FPCR.FZ |
| ELF | `EM_X86_64` | `EM_AARCH64` |

### 13.3 arm64 track milestones (after M9)
| M | Scope | Done when |
|---|---|---|
| ARM-0 | Freeze `abi-arm64.md`; revisit §13.2 | Spec approved |
| ARM-1 | A64 encoder + `EM_AARCH64` ELF + runtime `_start` | Hello world runs on the `ubuntu-24.04-arm` runner |
| ARM-2 | ISel, RegAlloc, frame, C-flag error unions | Every `tests/run` matches the interpreter on arm64 |
| ARM-3 | Self-host targeting arm64 | The arm64 `axpc` rebuilds itself byte-identically |
| ARM-4 | NEON, SVE2, arm64 `cpu_dispatch`, machine models (Neoverse V2, Apple M-series if available) | SIMD benches ≥ 85% of peak on the arm64 runner |
| ARM-5 | Microarchitecture tuning and PGO on arm64 | Scalar benches ≤ 1.0× `gcc -O3 -mcpu=native` |

Until ARM-0, the arm64 CI job stays disabled (`if: false`). No arm64 code is written before x86_64 reaches M9.
