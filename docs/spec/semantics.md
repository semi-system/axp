# AXP Runtime Semantics

Status: **normative**, frozen at M0. This document derives from PLAN.md §1.8. It defines what programs mean and where the optimizer is allowed to assume things.

Two build modes exist. **debug** checks everything that is listed as "trap in debug". **release** assumes the checked conditions never happen.

## 1. Evaluation order
- **Left to right:**
  - binary operands, call arguments (positional, then named, in source order), array literal elements, and struct constructor arguments;
  - in an assignment `place op= expr`, the place's sub-expressions (indices, pointers) are evaluated **before** `expr`.
- **Short-circuit:** `and`, `or`, `??` and `catch` evaluate their right operand only when needed.
- **Unspecified order would be a bug.** The interpreter is the oracle: the native code must match it exactly.

## 2. Integers
| Operation | debug | release |
|---|---|---|
| `+ - *` overflow (signed or unsigned) | trap | assumed not to happen (`nsw`/`nuw`); behaviour is undefined if it does |
| `+% -% *%` | wraps (two's complement) | wraps |
| `+\| -\|` | saturates | saturates |
| `/ %` by zero | trap | trap (`#DE` → panic) |
| `MIN / -1`, `MIN % -1` | trap | trap |
| `<< >>` with count ≥ bit width | trap | count is masked to `width - 1` bits (hardware behaviour) |
| `>>` on signed | arithmetic shift | arithmetic shift |
| `>>` on unsigned | logical shift | logical shift |

- **Results:** `/` truncates toward zero, and `%` has the sign of the dividend.
- `@overflow(trap)` on a function or block keeps the debug behaviour in release.

## 3. Floating point
- **Strict IEEE 754 by default:**
  - no reassociation, no contraction into FMA, no assumption of non-NaN;
  - `-0.0` and `+0.0` are distinct, with `==` treating them as equal.
- **`@fast_math(flags)`**, with all flags when no list is given:
  | Flag | Allows |
  |---|---|
  | `reassoc` | reassociation, so reductions vectorize |
  | `contract` | FMA contraction |
  | `nnan`, `ninf` | assuming no NaN / no Inf |
  | `nsz` | ignoring the sign of zero |
  | `arcp` | reciprocal approximations (`rcpps`/`rsqrtps` + one Newton step) |
- **`@fast_math` never changes denormal handling** (§4).
- **Comparisons:** a NaN compares unequal to everything, itself included. `is_nan($x)` is the portable test.
- **`std.math`:**
  - accurate functions are ≤ 1.0 ULP; `math.fast.*` functions are ≤ 3.5 ULP within their documented input ranges;
  - scalar and vector forms of the same function return **bit-identical** results.

## 4. Denormals, rounding and MXCSR
- **`@denormal(fast)`** on a function or block sets FTZ + DAZ (arm64: FPCR.FZ) on entry and restores the previous state on exit.
  - The compiler places the switch at the outermost attributed function or block, never inside a loop.
  - `@denormal(ieee)` restores IEEE handling inside a fast region.
- **Intrinsics:** `cpu.get_mxcsr()`, `cpu.set_mxcsr($v)`, `cpu.set_rounding($mode)`, `cpu.set_ftz_daz($on)`.
- **Default state:** MXCSR `0x1F80` (round-to-nearest, all exceptions masked, FTZ/DAZ off). It is set by `_start` and by every new thread.
- **ABI:** the MXCSR control bits are preserved across calls (`abi.md` §1). Status flags are not.

## 5. Memory model
- **C11-style model.** `atomic<T>` operations take an `Ordering`: `Relaxed`, `Acquire`, `Release`, `AcqRel` or `SeqCst`. `fence($o)` is a standalone fence.
- **Operations:**
  - `load`, `store`, `swap`;
  - `cas` (strong) and `cas_weak`, both returning `T|T` (failure carries the observed value);
  - `fetch_add`, `fetch_sub`, `fetch_and`, `fetch_or`, `fetch_xor`, `fetch_min`, `fetch_max`.
- **A data race is UB:** two accesses to the same location from different threads, at least one a write, at least one non-atomic, not ordered by happens-before. Debug builds may run the race detector (M12).
- **x86_64 lowering (TSO):**
  | Operation | Instruction |
  |---|---|
  | load (any order) | `mov` |
  | store `Relaxed`/`Release` | `mov` |
  | store `SeqCst` | `xchg` |
  | RMW | `lock xadd` / `lock cmpxchg` / `lock or|and|xor` |
  | `fence(SeqCst)` | `mfence` or `lock or [rsp], 0` |
  | other fences | compiler barrier only |
- **arm64 lowering:** `ldar`/`stlr`/LSE atomics, `dmb ish`. Specified at ARM-0.

## 6. Volatile
- **Each access is emitted once.** Every access through `*volatile T`, or via `volatile_load`/`volatile_store`, is emitted exactly once, as a single instruction of exactly `sizeof(T)`.
- **Program order is kept** relative to other volatile accesses and to `asm` blocks without `pure`.
- **The optimizer may not** merge, split, widen, remove, hoist, sink or vectorize volatile accesses.
- **Atomicity:** aligned accesses of ≤ 8 bytes are single-copy atomic.
- **Volatile is not synchronisation.** Use `atomic<T>` for that.

## 7. Undefined behaviour in release and checks in debug
The optimizer may assume the following never happen in release. Debug builds check every row marked "trap".

| Condition | debug | Reference |
|---|---|---|
| Integer overflow on `+ - *` | trap | §2 |
| Shift count ≥ width | trap | §2 |
| Out-of-bounds index or slice | trap | — |
| Null `*T` dereference | trap (the access faults) | `types.md` §2 |
| Use-after-free, double-free | trap (debug allocator) | `memory.md` §8 |
| Violating the `noalias` contract | trap (overlap check) | `aliasing.md` §3 |
| Violating TBAA | not checked | `aliasing.md` §4 |
| Data race | race detector (optional) | §5 |
| Invalid enum tag or invalid `bool` byte | trap | `types.md` §7.2 |
| `unreachable()` reached | trap | §8 |
| `assume($c)` with `$c` false | trap | §8 |
| Misaligned `*T` access (outside `@packed` fields) | trap | `layout.md` |
| Writing through a `let` binding via `asm` or a casted pointer | not checked | `syntax.md` §6.1 |

Float-to-int overflow and out-of-range float64→float32 are **not** UB (`types.md` §7.2).

## 8. Control flow and hints
- **`return become f(...);`** is a guaranteed tail call lowered to `jmp`.
  - It is an error when the call cannot be a tail call: mismatched `sret`, arguments that need the stack, or use inside a `using`/`temp`/`defer` scope.
- **Hints:** `likely($c)` and `unlikely($c)` return `$c` and set branch weights. `@hot`/`@cold` mark functions.
- **`assume($c)`:** the optimizer may treat `$c` as true. Debug checks it.
- **`unreachable()`:** has type `never`. Debug traps; release treats the location as unreachable.
- **`select($c, $a, $b)`:** evaluates both `$a` and `$b`, then picks one **without a branch** (`cmov`/`blend`).
- **Loop attributes:** `@unroll(N)`, `@vectorize(W)`, `@no_vectorize`, `@align_loop(B)`, `@prefetch(distance: D)`. They are binding unless impossible, in which case the compiler emits a warning.
- **Target attributes:** `@target("feat,...")`, `@multiversion`, `@cpu_dispatch(...)` (`altinstr.md`).

## 9. Panic
- `panic($msg)` has type `never`. It prints the message and a symbolised return address to stderr, then calls `exit_group(134)`.
- **There is no unwinding.** Scopes are not cleaned up. `ctx.panic` may be replaced (for example by a test harness), but it must not return.
