# Prelude

Status: **normative**, frozen at M0, available from M1 (name resolution), with implementations arriving by milestone. This document derives from PLAN.md §12.11.

The prelude is imported implicitly into every module. Its names cannot be redefined at module level (`syntax.md` §3).

## 1. Types
`int8 int16 int32 int64 uint8 uint16 uint32 uint64 int uint float32 float64 float bool byte string zstring void never`, plus `vec<T, N>`, `mask<N>`, `atomic<T>`, `Ordering`, `Rounding`, `Allocator`, `Arena`, `Context`.

## 2. Constants
| Name | Type | Value |
|---|---|---|
| `KiB`, `MiB`, `GiB`, `TiB` | `uint` | 1024, 1024², 1024³, 1024⁴ |
| `PI`, `E` | untyped float | π, e |
| `INF`, `NAN` | untyped float | +∞, quiet NaN |

## 3. Functions
| Name | Signature (sketch) | Since |
|---|---|---|
| `print`, `println`, `eprint`, `eprintln` | `(args...)`: format each argument with its default format, write to the stdout/stderr buffer, no allocation | M6 (interpreter: M3) |
| `printf` | `(fmt: zstring, args...)`: format checked at compile time | M6 |
| `alloc` | `<T>(value: T): *T` from `ctx.alloc` | M6 |
| `alloc_slice` | `<T>(n: uint): []T` (SoA-aware) | M6 |
| `free` | `<T>(p: *T)` / `<T>(s: []T)` | M6 |
| `to_z` | `(s: string): zstring` in the temp arena | M6 |
| `sizeof`, `alignof` | `(T): uint`, compile time | M2 |
| `offsetof` | `(T.field): uint`, compile time | M2 |
| `bitcast` | `<U>(v: T): U`, `sizeof(T) == sizeof(U)` | M3 |
| `ptr_diff` | `<T>(a: *T, b: *T): int` | M3 |
| `panic` | `(msg: string): never` | M3 |
| `assert` | `(cond: bool, msg: string = "")`, checked in debug and release | M3 |
| `unreachable` | `(): never` | M3 |
| `assume` | `(cond: bool)` | M3 |
| `likely`, `unlikely` | `(c: bool): bool` | M3 |
| `select` | `<T>(c: bool, a: T, b: T): T`, branch-free | M5 |
| `min`, `max` | `<T>(a: T, b: T): T` | M3 |
| `abs` | `<T>(a: T): T` | M3 |
| `sqrt`, `floor`, `ceil` | float, hardware instructions | M3 |
| `is_nan` | `(x: float32 \| float64): bool` | M3 |
| `parse` | `<T>(s: string): T\|ParseError` | M6 |
| `syscall6` | `(nr: int, a..f: int): int` (runtime and `std` only) | M5 |
| `volatile_load`, `volatile_store` | `<T>(p: *T): T`, `<T>(p: *T, v: T)` | M5 |
| `global_asm` | `(code: string)`, module level | M5 |

Before M6, "M3" functions run in the IR interpreter and later natively. Printing in the interpreter is provided by its virtual OS.

## 4. Modules available by prefix (no `use` needed)
| Module | Content |
|---|---|
| `fmt` | `cat`, `format`, formatting traits |
| `mem` | `copy`, `set`, `eq`, `Arena`, `Heap`, `Pool`, `Tlsf`, `PageAllocator`, `temp` |
| `cpu` | intrinsics (`prefetch`, `popcnt`, `lzcnt`, `tzcnt`, `rdtsc`, `cpuid`, `nt_store`, `sfence`, `pause`, `clflushopt`, `clwb`, `get_mxcsr`, `set_mxcsr`, `set_rounding`, `set_ftz_daz`), `features` |
| `math` | transcendental functions, scalar and vector, accurate and `math.fast.*` tiers |

All other modules (`io`, `collections`, `simd`, `thread`, `gpu`, `mmio`, `bench`, ...) need `use`. `std.bench` provides `black_box<T>($v: T): T` (an optimisation barrier built on `asm`) and the timing harness for function benchmarks (`bench.md` §4).
