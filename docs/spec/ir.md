# AXP-IR

Status: **normative**, frozen at M0. This document derives from PLAN.md §4.1. AXP-IR is architecture-independent, and every backend consumes it.

## 1. Structure
- **Module:** globals, constants, functions and string literals. Every list in the module is kept in deterministic order (declaration order, then sorted mangled name).
- **Function:**
  - a mangled name, a signature, attributes (calling convention `abi_frozen` | `internal`, target features, hints);
  - a list of basic blocks, where the first block is the entry.
- **Basic block:**
  - **block parameters** take the place of phi nodes;
  - the block ends in exactly one terminator.
- **SSA:** every value is defined exactly once, and every use is dominated by its definition.

SSA is built directly from the AST with the algorithm of Braun et al. 2013 ("Simple and Efficient Construction of SSA Form"), so no mem2reg pass is needed.

## 2. Types
`i8 i16 i32 i64 f32 f64 ptr v128 v256 v512 m2 m4 m8 m16 m32 m64` (masks), and `void` for instructions without a result.

The signedness of integers is carried by the operations (`sdiv`/`udiv`, `sext`/`zext`, `slt`/`ult`), not by the types. Aggregates are lowered to scalars (SROA) or to memory accesses before IR optimisation, and the IR never holds a struct value in a register.

## 3. Instructions
| Group | Instructions |
|---|---|
| Integer | `add sub mul sdiv udiv srem urem and or xor shl lshr ashr neg not` with flags `nsw nuw exact` |
| Wrapping/saturating | `add.wrap sub.wrap mul.wrap add.sat.s add.sat.u sub.sat.s sub.sat.u` |
| Float | `fadd fsub fmul fdiv fneg fma fsqrt fmin fmax` with fast-math flags `reassoc contract nnan ninf nsz arcp` |
| Compare | `icmp.{eq,ne,slt,sle,sgt,sge,ult,ule,ugt,uge}`, `fcmp.{oeq,one,olt,ole,ogt,oge,ord,uno,...}` |
| Conversion | `trunc zext sext fptrunc fpext sitofp uitofp fptosi fptoui bitcast ptrtoint inttoptr` |
| Memory | `load store` with flags `align=N noalias nontemporal volatile`; `alloca` (entry block only); `memcpy memset` |
| Address | `gep base, index, scale, offset` (pure address arithmetic) |
| Atomic | `atomic.load atomic.store atomic.rmw.{add,sub,and,or,xor,xchg,min,max,umin,umax} atomic.cas fence`, each with an ordering |
| Vector | `splat extract insert shuffle reduce.{add,mul,min,max,and,or,xor} select.v gather scatter compress expand` |
| Control | `br target(args)`, `cbr cond, t(args), f(args)`, `switch`, `ret`, `ret.err`, `unreachable`, `musttail call` |
| Call | `call fn(args)`, `call.indirect`; the result may be `T` or `{T, err}`; `call.err` splits the success and error edges |
| Misc | `select cond, a, b`, `assume cond`, `syscall`, `asm` (opaque, `asm.md`), `scope_enter id kind`, `scope_exit id`, `cpu.*` intrinsics |

**Error unions in the IR:**
- **Calls:** a call to a function returning `T|E` is a terminator, `call.err f(args) ok(%v) err(%e)`, so the success and error paths are explicit CFG edges. The backend lowers it to `call; jc`.
- **Returns:** `ret.err %e` returns an error from the current function.

## 4. Metadata
- **Branch weights:** on `cbr`/`switch`, from `likely`/`unlikely` and from profiles.
- **Profile counts:** per block and per edge (`.axprof`, M11).
- **Loop metadata:** `unroll=N`, `vectorize=W`, `no_vectorize`, `align=B`, `prefetch=D`.
- **Debug locations:** `file:line:col`, kept through every pass (DWARF in M14).
- **Function attributes:** `abi_frozen`, `internal`, `target-features`, `hot`, `cold`, `noinline`, `always_inline`, `pure`, `const`, `malloc_like`, `noreturn`.
- **Parameter attributes:** `noalias` (the default for pointers and slices), `may_alias`, `nocapture`.

## 5. Text format
```
func @app__sum(%xs.ptr: ptr noalias, %xs.len: i64) -> i64 abi_frozen {
entry:
  br loop(0, 0)
loop(%i: i64, %acc: i64):
  %done = icmp.uge %i, %xs.len
  cbr %done, exit(%acc), body() !weights(1, 1000)
body():
  %p = gep %xs.ptr, %i, 8, 0
  %v = load i64, %p align=8
  %acc2 = add nsw %acc, %v
  %i2 = add nsw nuw %i, 1
  br loop(%i2, %acc2)
exit(%r: i64):
  ret %r
}
```
- **Round trip:** the text format parses back to an identical in-memory form (`textfmt.py`).
- **Naming:** values are `%name`, functions and globals `@name`, and blocks are bare labels.

## 6. Verifier
The verifier runs after construction and after every pass in debug and CI builds. It checks:
1. that every block ends in exactly one terminator, and that block-argument counts and types match every branch;
2. SSA dominance;
3. type correctness of every instruction;
4. that `alloca` appears only in the entry block;
5. that no pass removed, duplicated or reordered `volatile` accesses relative to each other or to `asm`;
6. **ScopeBalance:** on every path to `ret`, `ret.err`, `musttail` or `unreachable`, the scope stack is empty, and the cleanups between `scope_enter` and `scope_exit` follow LIFO order;
7. that `musttail` does not sit inside an open scope;
8. that a `call.err` has both successor edges.

## 7. Interpreter (the oracle)
- **Execution model:** `ir/interp.py` executes IR with byte-accurate memory (a sparse page map) and the exact integer, float and atomic semantics of `semantics.md`.
- **Its role:** it is the **reference implementation**. Every `tests/run/` program must produce identical stdout, stderr and exit status in the interpreter and as a native binary.
- **Debug traps:** in debug mode the interpreter traps on every condition marked "trap" in `semantics.md` §7.
- **Syscalls:** they go through a small virtual OS (file descriptors 0/1/2, an in-memory filesystem for tests, `mmap`/`munmap`/`mprotect` emulation, `exit_group`).

## 8. Pass pipeline
| Stage | Passes |
|---|---|
| Always (M3) | verify, simplify-CFG, const-fold, DCE |
| M7 | SROA, SCCP, GVN/GVN-PRE, InstCombine, reassociate, DSE, LICM, sinking, jump threading, inline, IPSCCP, loop-simplify, LCSSA, IV simplification, unswitch, peel, unroll, idiom recognition, BCE, range analysis |
| M8 | loop vectorizer, SLP vectorizer, math-call vectorization |
| M10–M11 | profile-guided inline, layout and specialisation |

Every pass must be deterministic. Iteration over hash containers follows insertion order or sorted keys (`determinism.md`).
