# Attributes

Status: **normative**, frozen at M0. This document derives from PLAN.md §11.4.

**Syntax:** `@name` or `@name(args)`, placed before the item, parameter, statement or loop it applies to (`syntax.md` §4).
- **Errors:** an unknown attribute, an attribute in the wrong position, and repeating an attribute are all errors.
- **Arguments** are compile-time constants, written positionally or as `name: value`.

**Applies to:** F = function, S = struct, E = enum, Fi = field, P = parameter, G = static/const, B = block statement, L = loop, M = module (first item in a file).

## 1. Inlining and code placement
| Attribute | On | Meaning |
|---|---|---|
| `@inline` | F | Inlining hint |
| `@always_inline` | F | Must be inlined at every direct call; error if impossible (recursion, address taken, `@cpu_dispatch`) |
| `@noinline` | F | Never inlined |
| `@flatten` | F | Inline every callee recursively, where possible |
| `@hot` / `@cold` | F | Layout and inlining priority; `@cold` functions go to `.text.cold` |
| `@align(N)` | F | Function start alignment (power of two ≤ 4096) |
| `@section("name")` | F, G | Place in a custom section |
| `@optimize("size" \| "speed")` | F | Per-function optimisation goal |
| `@naked` | F | No prologue or epilogue; body is `asm` only |

## 2. Linking and lifetime
| Attribute | On | Meaning |
|---|---|---|
| `@used` | F, G | Never removed by DCE; always in `.symtab` |
| `@weak` | F, G | A strong definition with the same name wins; otherwise this one is used |
| `@alias("symbol")` | F, G | Emit an extra symbol name at the same address |
| `@constructor(prio)` / `@destructor(prio)` | F | Runs before `main` / at exit. Order is ascending `(prio, mangled name)` for constructors and reverse for destructors. Signature must be `function()` |
| `@extern("C")` | F | Declares a C function (M14). The body is `;` |
| `@export_c` | F | Callable from C through a trampoline (M14) |
| `@abi_frozen` | F | Force the frozen AXP-ABI. Implied for exported functions, functions whose address is taken, and indirect-call targets |
| `@thread_local` | G | Per-thread storage through `fs:` (after M6) |

## 3. Semantics and optimisation
| Attribute | On | Meaning |
|---|---|---|
| `@noreturn` | F | Never returns. Equivalent to return type `never` |
| `@pure` | F | No side effects; reads memory only through arguments (inferred; user assertion checked in debug where possible) |
| `@const` | F | No memory access at all (inferred) |
| `@malloc_like` | F | Returns a fresh allocation (`aliasing.md` §6) |
| `@nocapture` | P | Pointer is not captured (`aliasing.md` §5) |
| `@may_alias` | P, S | Lifts `noalias` (P) / TBAA (S) |
| `@overflow(trap)` | F, B | Keep integer-overflow checks in release |
| `@fast_math` / `@fast_math(flags...)` | F, B | `semantics.md` §3 |
| `@denormal(fast \| ieee)` | F, B | `semantics.md` §4 |
| `@unroll(N)` | L | Unroll by `N` (`@unroll(full)` for full unrolling) |
| `@vectorize(W)` / `@no_vectorize` | L | Vector width in lanes or bits (`@vectorize(512)`); disable vectorization |
| `@align_loop(B)` | L | Align the loop header to `B` bytes |
| `@prefetch(distance: D)` | L | Software prefetch `D` iterations ahead |

## 4. Layout
| Attribute | On | Meaning |
|---|---|---|
| `@packed` | S | Alignment 1 for every field (`layout.md` §2) |
| `@align(N)` | S, Fi, G | Minimum alignment |
| `@soa` / `@soa(align: A)` | S | Column layout for arrays and slices of this struct (`layout.md` §5) |

## 5. Target and architecture
| Attribute | On | Meaning |
|---|---|---|
| `@target("feat,...")` | F | Compile this function for the listed CPU features |
| `@cpu_dispatch(level, ...)` | F | Runtime-patched variants (`altinstr.md` §5); implies `@noinline` |
| `@multiversion` | F | `@cpu_dispatch(x86_64_v4, x86_64_v3, x86_64_v2)` |
| `@when(arch: "x86_64" \| "arm64")` | any item, B | Conditional compilation. Code that is architecture-specific must be under a matching `@when` |
| `@gpu` | F | SPIR-V compute kernel (M13) |

## 6. Testing
| Attribute | On | Meaning |
|---|---|---|
| `@test` | F | A test function (`function()` or `function(): void\|E`) collected by `axp test` |
| `@error_of(Enum)` | E | This error enum embeds into the wider error set `Enum` (`types.md` §7.3) |
