# AXP — Progress

Last updated: 2026-12-19 (self-host pivot, M6 checkpoint 30: optional pointers merged, CI green on main)

## Current status
- **Pivot (2026-12-19):** the path to M9 self-host (`axpc2 == axpc3`) only needs a correct M5 and "M6's
  runtime, Arena, `defer`/`using`/`temp`, basic file I/O" (PLAN §7) -- it needs none of the transcendental
  `std.math` functions, vDSO `clock_gettime`, `@denormal`, or the formal benchmark. Those stay carried
  forward, unstarted, in favor of the much larger gap blocking self-host: AXP-core frontend features the
  self-hosted `compiler/` source will use heavily and `axpc0` does not lower at all yet -- struct methods,
  enum + `match`, interfaces (dispatch), generics (codegen), closures, arrays/slices -- plus `using`/
  `errdefer`. Decided with the project owner; see the decision log below.
- **Active milestone:** M6 — runtime + core std (Context, `r14` cold path, VM arena, `using`/`temp`/
  `defer`, panic, `static`, constructors, debug allocator). M0 through M5 are done and merged. Thirty M6
  checkpoints are done -- the first 16 are M6's own original checklist; checkpoints 17-30 are the self-
  host pivot (struct methods through optional pointers) -- see the checkpoint sections below for each
  one's own detail, hand-verification (`strace`/`objdump` throughout) and carry-forwards:
  1. `static` module-level globals (a real third ELF `PT_LOAD`/`.data`/`.bss` segment)
  2. Context (`r15`)/`r14`'s lazy-commit bump allocator/VM arena (real `mmap`+`mprotect`)
  3. `temp { }` blocks
  4. the scope-stack cleanup machinery (`defer`, `temp { }` with an early exit)
  5. `panic` (a real native function reached via an ordinary `call`)
  6. debug-mode `0xDD` poisoning of a `temp { }` block's own range on exit (memory.md §8)
  7. `alloc`/`free` over a page allocator with a double-free/invalid-free trap (a Done-criterion)
  8. `@constructor(prio)`/`@destructor(prio)` (`_start`'s own steps 5 and 7)
  9. MXCSR default (`0x1F80`) set in `_start` (`_start`'s own step 3)
  10. a real size-classed free-list front end for `alloc`/`free` (no syscall on the fast path)
  11. string literals as ordinary pointer-valued expressions (the "`openat` takes a literal without
      copying" Done-criterion)
  12. the real ~44-class size table (PLAN §2's own "~48 classes up to 32 KiB"), replacing checkpoint
      10's 3-class proof-of-mechanism
  13. `madvise(MADV_HUGEPAGE)` after every arena `mprotect` (memory.md §5's own "hugepage/prefault")
  14. scalar `f32`/`f64` arithmetic, comparisons and conversions in the native backend -- previously a
      total gap (no `f32`/`f64` parameter passing, return, or codegen at all); the real prerequisite
      `std.math` itself needed before any function in it could be written
  15. `std.math`'s first real functions -- `sqrt`/`abs`/`floor`/`ceil`/`min`/`max`, each one
      correctly-rounded x86 instruction, exposed as bare prelude-style builtins
  16. `@denormal(fast|ieee)` (a whole-function entry/exit MXCSR save-modify-restore, spliced into the
      real SSA tier's own epilogue mechanism) and the `get_mxcsr`/`set_mxcsr` intrinsics
  17. struct methods (static and instance, with an implicit `$self: *Struct` receiver) -- the self-host
      pivot's first step
  18. `errdefer` (an error-only-exit cleanup frame) -- plus a real pre-existing bug fix found along the
      way: `try`'s own error-propagation path never ran any cleanup at all, not just `errdefer`
  19. integer enums (fieldless, explicit `repr_type`) + `match`/`is` over them -- payload (tagged-union)
      enums stay carried forward, a much larger piece of their own
  20. generics in codegen -- real monomorphization of generic free functions, on demand from
      `GenericCallExpr` call sites. This also *is* interface-bound dispatch in full: syntax.md's own
      "dispatch is static only, no implicit vtable" means there was never a separate mechanism to build
  21. fixed-size arrays (`[N]T`) and runtime indexing -- completing `gep`'s own documented-but-never-
      implemented dynamic-offset form along the way (ir.md §5). Slices (`[]T`) stay carried forward
  22. slices (`[]T`) -- `alloc_slice<T>($n)`, `.len`, and indexing, reusing checkpoint 21's address-
      backed-local and dynamic-`gep` machinery almost unchanged
  23. payload (tagged-union) enums -- construction and `match` field-binding, plus a real native-codegen
      bug fix along the way (float `load`/`store` through an arbitrary address, never exercised before)
  24. `sizeof`/`alignof`/`offsetof` -- always a compile-time constant, read straight from `layout.py`.
      Generic structs and closures both confirmed to need real new infrastructure beyond `lower.py`
      (`sema.py` surgery for the former, function values + indirect calls for the latter), not guessed at
  25. generic structs (the project owner's pick between the two) -- the first self-host checkpoint since
      16 that needed `sema.py` itself, not just `lower.py`: its own type resolver ignored a generic
      struct's type arguments entirely until now
  26. generic struct methods -- checkpoint 25's own carry-forward, picked up right away: a method's
      params/return substituted in both `sema.py` (type-checking) and `lower.py` (lowering), the method
      body itself needing none at all
  27. closures -- function values (`lea_rip` against a function's own label) and indirect calls
      (`call.indirect`, `call rax`), the project owner's explicit go-ahead. Found and fixed a real
      register-allocator bug along the way (a value left live in a caller-saved register across an
      indirect call, since the allocator did not yet know that op clobbers them)
  28. a missing integer-enum value is now a clear diagnostic, not a silent gap -- re-examined against
      the spec first: no document anywhere actually specifies an auto-increment rule, so this checkpoint
      diagnoses it instead of guessing at unwritten behavior
  29. `try` inside a `defer`/`errdefer` body is now a clear diagnostic -- syntax.md §6.7 already says
      this is an error, unambiguously, so this one was simply unimplemented, not a spec question
  30. Re-examined checkpoint 26's own "static generic method, explicit instantiation" carry-forward
      before implementing it -- `Box<int32>.make(5)` is not valid syntax at all (no grammar position for
      type arguments between path segments); the real need is type-argument inference, a separate,
      larger feature, not a small fix. Corrected, not implemented
  31. optional pointers (`?*T`) -- the null-niche case abi.md already specs as needing none of `?T`'s
      general tag+payload machinery; `null` and `??` both reuse existing machinery (a plain zero "ptr"
      constant, the existing `select` op) rather than anything new
  32. integer-enum auto-increment, decided with the project owner -- the real answer to checkpoint 28's
      own open question (C/Rust-style: first omitted is 0, continues +1, an explicit `= N` resets it)
  See the M6 checklist below for what's next. The transcendental `std.math`
  functions, vDSO and the formal benchmark are carried forward, deprioritized by the pivot above.
- **Target:** x86_64. The arm64 track is not started; it waits for x86_64 M9.
- **Branch:** `main` (`m5/isel-regalloc` merged `--no-ff`, CI green); this round is on `m6/runtime`.
- **Build order change (2026-12-17):** M9 (self-host) now runs right after M6, ahead of M7/M8 -- see
  PLAN §7's "Actual execution order" note and the milestone table below. `bootstrap/axpc0` freezes once
  `axpc2 == axpc3`; M7-M14 are then written directly in AXP inside `compiler/`, never ported into
  Python first.

## x86_64 milestones
Build order, not numeric order, from M9 onward (see PLAN §7's "Actual execution order" note): M9 now
runs right after M6, and `bootstrap/axpc0` freezes there -- M7/M8 and everything after are written
directly in AXP inside `compiler/`, never implemented in Python first.

| M | Scope (see PLAN §7) | Status |
|---|---|---|
| M0 | Spec split into `docs/spec/*`, machine-model schema, prelude, repo skeleton, CI | Done |
| M1 | Lexer, parser (§12 syntax), AST, diagnostics with fix-its, `axp fmt` | Done |
| M2 | Sema (6 passes), layout, const-eval, `let/var`, interfaces | Done |
| M3 | AXP-IR, Braun SSA, verifier, interpreter | Done |
| M4 | x86_64 encoder (base + SSE2 + VEX), relocation, ELF writer | Done |
| M5 | ISel, two-address, linear scan, frame, AXP-ABI, atomics | Done (error unions, `select`, atomics, `become`, `syscall6`, struct-by-value params, and a real SSA linear-scan register allocator; merged, CI green on `main`) |
| M6 | Runtime + core std, vDSO, debug allocator | In progress -- checkpoints 1-30 done (see "Current status" above), including all of the self-host pivot's own AXP-core work (methods, errdefer, enums, generics, arrays/slices, closures, optional pointers); `using { }`, the transcendental `std.math` functions and vDSO stay carried forward, not needed for M9 self-host (PLAN §7) |
| M9 | Self-host (`axpc2 == axpc3`); `bootstrap/axpc0` frozen afterward | Not started -- moved up, right after M6 |
| M7 | Core optimizer | Not started -- written in AXP inside `compiler/`, after M9 |
| M8 | SIMD, EVEX, `.altinstructions`, `@cpu_dispatch` | Not started -- written in AXP inside `compiler/`, after M9 |
| M10a | Calling conventions + IPRA, RegAlloc upgrade | Not started |
| M10b | Machine-model data, scheduling, peepholes, layout, calibration | Not started |
| M11 | PGO | Not started |
| M12 | Multicore + I/O | Not started |
| M13 | Accelerators | Not started |
| M14 | DWARF, C FFI, capturing closures, LSP, range types | Not started |

## arm64 track (PLAN §13)
| M | Scope | Status |
|---|---|---|
| ARM-0 … ARM-5 | arm64 ABI, encoder, backend, self-host, SIMD, tuning | Blocked until x86_64 M9 |

## M0 checklist (done)
- [x] PLAN.md, RULE.md, PROGRESS.md committed
- [x] CI workflow: x86_64 test job, repro job, commit-message check, benchmark job (placeholder), arm64 job disabled
- [x] `tools/run_tests.py`, `tools/bench.py`, `tools/check_commits.py` skeletons
- [x] `docs/spec/syntax.md` (lexical grammar, EBNF, precedence, patterns, diagnostics)
- [x] The rest of `docs/spec/`: types, semantics, memory, layout, abi, ir, elf, altinstr, determinism, asm, aliasing, attributes, mitigations, bench, machine-model, prelude
- [x] `bootstrap/axpc0/target/x86_64/machine/schema.json` + skeleton files for skylake, icelake, sapphirerapids, zen3, zen4, zen5 (validated by the `machine-model` stage)
- [x] Spec-example extraction into `build/spec_examples/` at test time (`spec-examples` stage)
- [x] User review of `docs/spec/` and explicit go-ahead to start coding (2026-12-17)

## M1 checklist
- [x] `bootstrap/axpc0/lexer.py`: full tokenizer for docs/spec/syntax.md §2, including the forbidden-token
      habits (`-> :: \ && || ! .. #[`), each recovering into a valid token with one diagnostic
- [x] `bootstrap/axpc0/diag.py`: `Diagnostic`/`Span`/`Diagnostics`, sorted rendering
- [x] `bootstrap/axpc0/ast.py`: node classes for §3-§7, plus a span-free `dump()` for golden tests
- [x] `bootstrap/axpc0/parser.py`: recursive-descent items/statements + a 16-level Pratt expression
      parser (§7.1), the `try`-binds-looser-than-postfix rule, the generic-call-vs-comparison
      lookahead (§7.2), range as a real precedence-10 expression (not three special cases), snippet
      mode (§10), and ~20 of the §9/§12.7 "common habit" diagnostics with fix-its
- [x] `bootstrap/axpc0/fmt.py`: canonical printer; indentation is tracked on the `Printer` itself
      (`p.indent`), not threaded as a parameter, after that was the cause of a real mis-indentation bug
- [x] `bootstrap/axpc0/driver.py`: `parse` / `ast` / `diag` / `fmt` subcommands; `build` reports
      "not implemented yet" (M4) rather than crashing (RULE §5.1)
- [x] `tests/parse/*.axp` + `.expected` (7 fixtures), `tests/diag/*.axp` + `.expected` (2 fixtures,
      ~20 habits), `tests/fmt/*.axp` (4 fixtures)
- [x] `tools/run_tests.py` stages `parse`, `parse-examples`, `fmt`, `diag` implemented and wired into CI
      as separate steps (so a failure is visible per stage without opening the job log)
- [x] Every `axp` code block extracted from the committed spec actually parses (the spec-drift check
      promised by syntax.md §10 is now real, not just a TODO) -- this caught two real spec/parser
      mismatches, listed in the decision log below
- [x] Verified locally end to end via WSL2 Ubuntu 22.04 (Python 3.10; CI uses 3.12) -- CI alone is still
      the authoritative source of truth (RULE §1), this was just much faster iteration
- [ ] `axp check --core` (not needed until M9; `compiler/` does not exist yet)
- [ ] CI green on `main` for `m1/lexer`
- [ ] Line-width-aware wrapping / short-body collapsing in `fmt.py` (left for later; current output is
      always fully expanded, which is correct but not maximally compact)

## M2 checklist
- [x] `bootstrap/axpc0/types.py`: resolved type system (`Primitive`, `Pointer`, `Array`, `FunctionPtr`,
      `Optional`, `ErrorUnion`, `Vec`, `Mask`, `Atomic`, `TypeVar`, `ErrorType`, `Field`, `Method`,
      `Struct`, `EnumVariant`, `Enum`, `Interface`); nominal types (`Struct`/`Enum`/`Interface`) compare
      by `qualified_name` only, never structurally, to avoid infinite recursion on self-referential types
- [x] `bootstrap/axpc0/layout.py`: pure, memoized layout functions per `docs/spec/layout.md` --
      `align_up`, struct/enum layout (tag + union payload per variant), optional layout, error-union
      layout, `offset_of`, `@soa` column layout with 64-byte column boundaries; cycle detection flags
      only value-cycles (`E0300`), pointer cycles are fine since pointers never recurse into layout
- [x] `bootstrap/axpc0/sema.py`: `Scope`/`FnContext`/`Program`/`Sema` implementing all 6 passes
      (Collect, Resolve, Layout, Const-eval, Check bodies, Monomorphize-as-bound-checking); error codes
      E0300 (layout cycle) and E0400-E0440 (Sema)
- [x] `driver.py` subcommands `sema` (runs all six passes, exits 0 iff no errors) and `layout` (prints a
      deterministic struct/enum layout report); `format_layout_report()` factored out so the `layout`
      test stage reuses the exact same formatting as the CLI, so they can never drift apart
- [x] Literals are untyped until used (types.md §6): `_check_expr` takes an `expected` type and adapts
      integer/float literals to it instead of always defaulting to `int64`/`float64`, which was
      previously a false-positive type mismatch on virtually every `return 0;` in an `int32` function
- [x] Mutability enforcement: `let`-bound value mutation, assignment-to-`let`, `&` on a SoA element,
      and calling a method that is inferred to write `$self` through a `let` receiver are all real
      diagnostics now, not just inferred and silently unchecked
- [x] Interface conformance checking (missing-method diagnostic with the full list of what's missing),
      `match` exhaustiveness over enum payloads, and generic bound dispatch (`$self.method()` on a
      `T: Shape` type parameter falls back to the bound interface's methods)
- [x] Prelude constants pre-populated (`KiB/MiB/GiB/TiB`, `PI`, `E`) so they're usable without a `use`
- [x] `tests/sema/*.axp` + `.expected` (4 fixtures: a clean comprehensive positive program, mutability
      habits, interface/generic errors, and general type errors), `tests/layout/basic.axp` + `.expected`
      (struct, `@packed`, `@align(16)`, `@soa` with a golden 4-element column layout, integer enum,
      payload enum)
- [x] `tools/run_tests.py` stages `sema` and `layout` implemented and wired into CI as separate steps,
      folded into the same "every M1+M2 stage must pass" gate as the M1 stages
- [x] Verified locally end to end via WSL2 Ubuntu 22.04 (Python 3.10; CI uses 3.12), including re-running
      the closure-capture fixture under `PYTHONHASHSEED=1,2,3` to confirm the determinism fix below
- [ ] `axp check --core` (still not needed until M9)
- [x] CI green on `main` for `m2/sema` (merged `--no-ff`, run 49889767779, 2026-12-16)
- [ ] Monomorphize pass is bound-checking only for now; actual code generation of generic instances
      waits for M4+ (there is no backend yet to generate code for)

## M3 checklist
- [x] `bootstrap/axpc0/ir/ir.py`: the IR data model -- `Instr` doubles as its own SSA value (no separate
      `Value` wrapper), `BlockParam` (ir.md §1's stand-in for phi nodes), `Const`, `Global`, `BasicBlock`,
      `Function`, `Module`, plus `compute_preds`/`successors`/`all_operands`/`replace_all_uses` shared by
      the verifier, the passes and the interpreter. Scalar IR types only (`i8..i64, f32, f64, ptr, void`)
      -- `v128/v256/v512`/mask types wait for SIMD (M8), atomics for M5
- [x] `bootstrap/axpc0/ir/builder.py`: Braun et al. 2013 SSA construction (incomplete block params while
      a block is unsealed, retroactive `add_phi_operands` on seal, simplified trivial-phi removal)
- [x] `bootstrap/axpc0/ir/lower.py`: AST+`sema.Program` -> `ir.Module`, direct from the AST per ir.md §1
      (no mem2reg pass). A deliberate M3 subset -- free functions only (no methods/generics/interfaces),
      scalars + local/pointed-to structs (no struct-by-value params/returns/copies), control flow
      (`if/while/loop/for`-range/`break`/`continue` with labels), direct calls, and `print`/`println`
      with string-literal arguments only; every unsupported construct raises a clear `LowerError`
      (RULE §5.1), never crashes
- [x] `bootstrap/axpc0/ir/verify.py`: ir.md §6 checks 1-4, 6 and 8 (block/terminator shape, branch-arg
      arity and types, SSA dominance via a standard iterative dominator computation, `alloca`-in-entry,
      ScopeBalance, `call.err` edge completeness). Checks 5 (volatile-ordering) and 7 (`musttail`) have
      nothing to verify yet -- noted in the module docstring for when that lands
- [x] `bootstrap/axpc0/ir/textfmt.py`: the text-format **printer** (ir.md §5); the **parser** is
      deliberately deferred (see its own docstring) -- every M3 test drives the pipeline through
      `lower.py`, not through re-parsed text, so a parser would not yet pull its own weight. The
      `ir-interp` stage instead checks printing the same module twice is byte-identical
- [x] `bootstrap/axpc0/ir/interp.py`: the interpreter oracle (ir.md §7) -- byte-accurate memory as
      independently allocated segments (`Addr(segment, offset)` pairs instead of raw 64-bit addresses;
      realistic addresses are a backend/M4 concern), one fresh set of segments per call (so recursion is
      safe), canonical-unsigned integer storage with signed ops reinterpreting on demand (so `icmp.u*`
      and `icmp.s*` can disagree about the same stored bits, which they must)
- [x] `bootstrap/axpc0/ir/passes/{simplify_cfg,const_fold,dce}.py`: the three "Always (M3)" passes
      (ir.md §8) -- unreachable-block removal + single-pred/single-succ block merging; constant folding
      that reuses the interpreter's own `_execute` rather than a second copy of the arithmetic, and skips
      (never approximates) whenever evaluating would trap; dead-code elimination for both instructions
      and now-unused block parameters, run to a fixed point
- [x] `axp ir`/`axp run` driver subcommands, and a shared `_lower_file()` helper (parse -> check -> lower
      -> verify -> {simplify-cfg, const-fold, dce}, each followed by re-verification) reused by the
      `ir-interp` test stage so the CLI and the tests can never drift apart (same pattern as M2's
      `format_layout_report`)
- [x] `tests/run/*.axp` + `.expected` (5 fixtures: hello-world/`print`, arithmetic + `and`/`not`
      short-circuit, `while`/`break`/`continue`/labeled-range-`for`, recursion (`fib`), and a struct
      local mutated through a pointer parameter + `&`/`*`); `.expected` is stdout followed by `exit: N`
- [x] `tools/run_tests.py` stage `ir-interp` implemented and wired into CI as its own step, folded into
      the same "every stage must pass" gate as M1/M2's stages
- [x] Verified locally end to end via WSL2 Ubuntu 22.04, including re-running under
      `PYTHONHASHSEED=1,2,3` to confirm no hash-order leakage in the builder's phi resolution or the
      passes
- [ ] Error unions (`T|E`, `try`/`catch`, `call.err`/`ret.err`), enums/`match`, interfaces/generics
      (beyond M2's bound-checking), closures, `defer`/`using`/`temp`, `@soa`, atomics, vectors and `asm`
      are not lowered by `lower.py` yet -- each raises `LowerError` rather than silently miscompiling;
      `call.err`/`ret.err` exist in the IR/verifier/interpreter already (ready the day a lowering path
      produces them) but nothing emits them yet
- [ ] `axp check --core` (still not needed until M9)
- [x] CI green on `main` for `m3/ir` (merged `--no-ff`, run 49982029248, 2026-12-17)

## M4 checklist
- [x] `bootstrap/axpc0/target/x86_64/regs.py`: GP register encodings (abi.md §1); `r14`/`r15` marked
      reserved and never handed out by `codegen.py`'s register use
- [x] `bootstrap/axpc0/target/x86_64/encode.py`: the base x86-64 encoder (REX/ModRM/SIB, mov/alu/shift/
      div/setcc/jcc/call/push/pop/syscall) plus one representative SSE2 instruction (`movsd`/`addsd`) and
      one VEX instruction (`vaddsd`, 3-byte VEX prefix) -- M4's "SSE2 + VEX" requirement is about the
      *encoder* supporting those forms, proven byte-for-byte against `objdump`; real float/vector
      *codegen* (selecting them for AXP's `float32`/`float64`/`vec<>`) is M5/M8, so nothing in
      `lower.py`/`codegen.py` emits them yet
- [x] `bootstrap/axpc0/target/x86_64/codegen.py`: a deliberately naive tier ("every SSA value and every
      `alloca` lives on the stack", no register allocation) that lowers M3's exact IR subset to real
      machine code -- just enough to make M4's own gate ("hello world runs native") real, not a preview
      of M5's actual ISel/RegAlloc/ABI lowering
- [x] `bootstrap/axpc0/target/x86_64/link.py`: whole-program linking -- concatenates every function's
      encoded bytes plus `_start` (hand-written ops calling `main`, exit-ing with its return value),
      resolves `call`/RIP-relative-data fixups once every function's address (and, once `.text`'s size is
      known, `.rodata`'s own base address) is fixed (elf.md §3)
- [x] `bootstrap/axpc0/elf/writer.py`: a real, from-scratch ELF64 `ET_EXEC` writer -- two `PT_LOAD`
      segments (`.text` R-X, `.rodata`+`.note.axp.abi` R) plus a `PT_NOTE`, a minimal but correct section
      header table, and a `.symtab`/`.strtab` following elf.md §7's local-before-global,
      sorted-by-address-then-name ordering. The third (`.data`/`.bss`, R-W) `PT_LOAD` segment elf.md §2
      lists is not written: nothing is in it yet, since no `static` global is lowered before M6's runtime
      exists
- [x] `bootstrap/axpc0/elf/mangle.py`: name mangling (elf.md §6) -- only the part M4 needs, joining
      `module a.b;`'s path and a free function's name with `__`; generic-instance suffixes and alias
      normalisation have nothing to mangle yet (no generic/method lowering until M5+)
- [x] Branch relaxation (ir.md/PLAN §4.4's rel8-then-widen-to-rel32 algorithm) is **not** implemented:
      every `jmp`/`jcc` this tier emits is unconditionally `rel32`, always correct, just not space-optimal
      -- a real, explicitly deferred optimisation (alongside the rest of code quality, M7/M10), not a
      correctness gap
- [x] `axp build FILE -o OUT` now writes a real, executable ELF64 file instead of the M1-M3 "not
      implemented yet" stub
- [x] `tests/encode/instructions.py` + `.expected` (50 cases): encoder output checked byte-for-byte
      against bytes verified once, by hand, against a real `objdump -D -b binary -m i386:x86-64 -M intel`
      disassembly during development -- the committed stage itself needs no `objdump`/Linux dependency
      (`needs_linux = False`), only Python, since it diffs against that already-verified golden text
- [x] `tools/run_tests.py` stages `encode` (portable byte-diff), `native` (every `tests/run/*.axp` built
      to a real ELF64 binary and *executed*, differentially checked against the exact same `.expected`
      files the `ir-interp` stage already uses -- PLAN §8's "differential test native <-> IR interpreter
      cho moi test"), and `repro` (two in-process builds of the same program must be byte-identical)
      implemented and wired into CI, folded into the same "every stage must pass" gate as M1-M3's stages;
      a new CI step also builds and runs `tests/run/hello.axp` directly and dumps it with `readelf -a`
      (PLAN §9's own verification command)
- [x] Verified locally end to end via WSL2 Ubuntu 22.04: all 5 `tests/run/*.axp` programs build to real
      ELF64 executables and produce the exact same stdout/exit code as the M3 interpreter oracle (0,
      100, 41, 55, 36); the produced bytes are also verified byte-identical across
      `PYTHONHASHSEED=1,2,3` (both via the `repro` stage's own in-process double-build *and* a one-off
      cross-process, cross-seed SHA-256 comparison, since same-seed-twice alone cannot catch a hash-order
      bug that is merely *consistent within* one seed)
- [ ] EVEX (AVX-512) -- explicitly out of scope until M8, per PLAN's own milestone table
- [x] Error unions via the Carry Flag, atomics, `become`/tail calls, `syscall6`, and struct-by-value
      parameters (eightbyte ABI, <=32 bytes) -- all real, native, and tested (see the M5 checklist).
      Real instruction selection / register allocation and struct-by-value *returns* are still carried
      forward, now explicitly to "whenever M7/M10's performance work or M14's FFI actually need it"
      rather than a blanket "M5"
- [ ] `axp check --core` (still not needed until M9)
- [x] CI green on `main` for `m4/encoder` (merged `--no-ff`, run 49987447239, 2026-12-17)

## M5 checklist
- [x] Error unions end to end: function signatures returning `T|E` (`ir.Function.attrs["err_type"]`,
      already reserved for this by M3), `try` (propagates the error arm outward via `ret.err`), `catch`
      (both the `=> value` and `{ block }` forms), and the real AXP-ABI Carry-Flag convention in native
      codegen (abi.md §3: `clc`/`stc` as the last flag-writing instruction before `leave`/`ret`; the
      caller's `jc`/`jb` immediately after `call`, nothing allowed between them)
- [x] `ir/verify.py`, `ir/interp.py`, `ir/builder.py`: `call.err`'s own result (T on the ok edge, E on the
      err edge) is delivered through each target's `params[0]`, set up directly by `lower.py` rather than
      through the edge's ordinary phi/`args` mechanism (ir.md §3's own carve-out, M3 left unfinished);
      `dce.py`'s block-parameter pruning now knows never to remove that specific param in isolation, which
      would silently shift every *other* param at that target down by one
  - `select` wired end to end (IR instruction already existed since M3, nothing emitted it)
  - Atomics as prelude-style **builtin functions** over a `*T` pointer (`atomic_load`, `atomic_store`,
      `atomic_fetch_add`, `atomic_fetch_sub`, `atomic_cas`, `atomic_fence`), not yet PLAN's own
      `$x.fetch_add()` method syntax -- general struct/atomic method dispatch doesn't exist in `lower.py`
      yet, and building it just for this isn't worth it before M9's self-host push needs it anyway.
      Every op is unconditionally SeqCst (`Ordering` isn't a usable value to plumb through yet). New IR
      instructions `atomic.load/store/rmw.{add,sub}/cas` and `fence`, added to `sema.py`'s checked
      builtins, `lower.py`, both DCE/const-fold passes (as side-effecting / never-foldable), `interp.py`
      (single-threaded value semantics -- correct load-modify-store ordering, not real arbitration), and
      `codegen.py` with *real* `lock xadd`/`lock cmpxchg`/`xchg`/`mfence` encodings (byte-verified against
      `objdump`, same as every M4 encoder addition)
- [x] `bootstrap/axpc0/target/x86_64/encode.py`: `clc`/`stc`/`mfence`/`xchg`/`lock_xadd`/`lock_cmpxchg`
      added, each checked against `objdump` and folded into `tests/encode/instructions.{py,expected}`
      (57 cases now, up from 50)
- [x] `tests/run/error_union.axp` and `atomics.axp`: two new fixtures exercising all of the above,
      verified identical between the interpreter and a real native binary (exit 17 and 253)
- [x] CI green on `main` for `m5/isel` (merged `--no-ff`, run 49993259841, 2026-12-17)

### M5, continued: `become`, `syscall6`, struct-by-value parameters
- [x] `musttail` added to the IR itself (ir.md: "`musttail call`") -- a new terminator with no successor
      edges of its own (`ir.py`, `builder.py`, `verify.py`'s ScopeBalance, `interp.py`: whatever the
      callee returns, plain value or `ErrVal`, becomes *this* function's own return value directly).
      `lower.py`'s `_lower_become` requires the callee's return type (both arms, if any) to match the
      caller's exactly, and `codegen.py` does a *real* tail call: restore the frame (`leave`) first, then
      `jmp` the callee instead of `call`-ing it, so no new return address is ever pushed -- verified by
      disassembly, not just by the result being right (`tests/run/become.axp`, a tail-recursive sum,
      exit 55)
- [x] `syscall6($nr, $a..$f): int` (abi.md §5): a new IR `syscall` instruction. Native codegen puts the
      4th argument in `r10` (not the usual AXP-ABI `rcx`), exactly as abi.md requires, byte-verified by
      disassembly. The interpreter simulates only the two syscall numbers `tests/run/syscall6.axp`
      exercises (`write` on fd 1/2, `close` always returning `-EBADF` since nothing is ever really open)
      -- a real virtual OS (ir.md §7) is far more than M5 needs; anything else is a clear `InterpError`.
      `tests/run/syscall6.axp` calls the real `close(999)` both natively (the actual kernel) and through
      the simulation, and both agree (exit 9, i.e. `-(-EBADF)`)
- [x] Struct-by-value **parameters** (abi.md §2's eightbyte classification, integer eightbytes only --
      no float-eightbyte/xmm classification exists since M5 lowers no floats at all): a struct parameter
      of <=32 bytes whose size is a multiple of 8 is split into `size/8` eightbyte registers on the
      caller side and reassembled into the callee's own local storage on entry -- which, once
      reassembled, is just an ordinary struct local as far as the rest of `lower.py` is concerned, so
      field access needed no new code at all. Verified by disassembly (`tests/run/struct_param.axp`,
      exit 90) that the registers really do land at the right field offsets
- [ ] Struct-by-value **returns**: still not implemented -- needs `ret` to carry more than one value
      (packed into rax/rdx/rcx/rsi) or a hidden `sret` pointer, neither of which exists in the IR yet.
      Narrower than it sounds: only the >32-byte-or-not-multiple-of-8 case needs `sret`; returns are the
      one side of this still left undone
- [x] Real ISel/RegAlloc replacing M4's naive "everything on the stack" tier: **done**, see the
      dedicated subsection below
- [ ] Inline `asm` in `runtime/`: no `runtime/` files exist yet (that's M6), so there is nothing to lower
      yet either; deferred until M6 actually writes some
- [ ] The `$x.fetch_add()` atomic *method* syntax and the full `abi_frozen`/`@extern` FFI boundary: still
      not exercised by anything
- [x] CI green on `main` for this round (merge commit `b51ee92`, run 50050277004, 2026-12-17)

### M5, continued: real SSA linear-scan register allocation
Accepted the full-risk option over a scoped-down or classical (block-linearization) allocator, on the
user's explicit call, after a detailed hazard review (parallel-copy cycles, early-clobber/fixed-register
collisions, the Wimmer-Franz "loop hole" bug, width/alignment mismatches) -- see the decision log for
each hazard's actual resolution.
- [x] `bootstrap/axpc0/target/x86_64/liveness.py`: `split_critical_edges` (an edge is critical when its
      source has >1 successor *and* its target has >1 predecessor; inserts a fresh pass-through block
      rather than risk corrupting the other edge sharing either end), and `build_intervals` -- a true
      CFG-based backward fixpoint over `ir.py`'s own blocks/edges (not a linearized scan), extended at
      every block boundary where a value is in `live_in`/`live_out`. This is what avoids the "loop hole
      bug" (a value live only *across* a loop, with no use inside some iteration, must not get a
      register reused for something else mid-loop): since the fixpoint already computes real liveness
      independent of how rarely a branch is taken, and this allocator deliberately gives every value one
      contiguous hole-free interval rather than splitting around uses, there is no "hole" for anything to
      fall into in the first place -- conservative (slightly more register pressure than a hole-splitting
      allocator), never unsafe
- [x] `bootstrap/axpc0/target/x86_64/regalloc.py`: linear-scan allocation (Poletto & Sarkar spill
      heuristic) over two logically distinct register pools -- `GENERAL_POOL` (8 registers, for values
      that never live across a `call`/`call.err`/`syscall`/`musttail`) and `CALLEE_SAVED_POOL` (`rbx`,
      `r12`, `r13`, for values that do, since those instructions clobber every caller-saved register).
      `rax`/`rcx`/`rdx`/`r10` stay permanently outside both pools (reserved as the instruction-local
      scratch `div`/shift/`cmpxchg`/`syscall` already need), which by construction rules out the
      early-clobber hazard class entirely: no ordinary value can ever collide with a hardware-fixed
      register, because no ordinary value is ever allocated one
- [x] `bootstrap/axpc0/target/x86_64/parallel_copy.py`: Rideau-Serpette-Leroy sequentialization for
      resolving a set of "simultaneous" moves (block arguments, call-argument marshalling, incoming
      parameter placement) into a safe order -- emit whatever is currently safe (its destination isn't
      needed as anyone else's source) until nothing more is, then break each remaining cycle by saving
      the first link to a temporary and sourcing the last link's move from that temporary instead of the
      (by then overwritten) original
- [x] `bootstrap/axpc0/target/x86_64/codegen_ssa.py`: `SSAFuncCodegen` subclasses M4's `FuncCodegen`
      rather than duplicating it, overriding only `load_into`/`store_from` (value-to-location
      resolution: register vs. spill slot, the sole hook every per-instruction translation method
      already goes through) and the edge-copy/call-argument-marshalling methods (real parallel-copy
      resolution instead of M4's always-safe-because-every-value-has-its-own-slot one-at-a-time loop).
      Every ALU/call/atomic/etc. translation method is inherited completely unchanged -- this tier's own
      job is only "where does each value live", not "what instructions does each IR op need"
- [x] `tools/run_tests.py`'s new `regalloc-stress` stage rebuilds every `tests/run/*.axp` fixture with
      `--regalloc-limit` forcing the register pools down to 1-4 entries each, specifically because
      ordinary fixtures rarely have more than 5-6 values live at once and would otherwise exercise
      spilling, cycle-breaks and fixed-register contention almost never. Wired into CI as its own step,
      folded into the same "every stage must pass" gate
- [x] `tests/run/regalloc_torture.axp` (exit 173): deliberately targets exactly the hazard classes
      above rather than anything an ordinary program would hit -- a loop-carried block-argument SWAP
      (`swap_cycle`, a genuine 2-cycle in SSA form even though the source uses a `$tmp`, hand-verified
      via disassembly to produce the expected `temp := old_a; a := old_b; b := temp` sequence), operands
      that must survive a fixed-register instruction and are read again afterward (`div_rem_sum`'s
      `idiv`, `shift_keep`'s dynamic `cl`-shift), and a value defined outside a loop but read only on the
      rare last inner-loop iteration across multiple outer iterations (`nested_rare`, the "loop hole"
      shape) -- all four pass at every `--regalloc-limit` from 1 through the real machine's full pools
- [x] Full regression: all 11 `tests/run/*.axp` fixtures pass under `ir-interp`, `native` (the new tier,
      full register pools), `repro` (byte-identical rebuilds, i.e. no stray hash-order leakage in the new
      code), and `regalloc-stress` (all four limits) -- `--naive-regalloc` keeps M4's old tier reachable
      as the repro/differential-fuzzing reference path, since both tiers implement the exact same
      `compile_function` contract
- [ ] A dedicated differential fuzzer generating random CFGs (diamonds, nested loops, many
      cross-swapping block arguments) and comparing `ir/interp.py` against native under several
      `--regalloc-limit` values: not written. The deterministic torture fixture plus the 4-limit stress
      sweep already caught both real bugs below without it; a fuzzer stays a nice-to-have, not something
      this round is blocked on
- [ ] A standalone post-allocation MIR physical-register verifier (re-deriving liveness directly on
      physical registers/stack slots and asserting no two overlapping intervals share one): not written
      as a separate pass. `regalloc.py`'s own allocation loop enforces the same invariant inline (an
      interval can only take a register nothing *active* already holds), which is what the stress sweep
      above was actually relying on to catch the pool-overlap bug -- a separate verifier would be
      genuine defense in depth, not a gap this round shipped without checking

## M6 checklist
M6's scope (PLAN §2, §4.6, §6): Context (`r15`), `r14`'s cold-path bump allocator, VM arena,
`using`/`temp`/`defer`, panic, `static` globals, constructors, vDSO, hugepage/prefault, debug allocator,
single-thread `Heap`, scalar `std.math`, MXCSR default + `@denormal`. This is the largest milestone
attempted directly in `axpc0` so far; it is being built as a sequence of checkpoints, each merged once
green, rather than attempted as one round.

### M6, checkpoint 1: `static` module-level globals end to end
- [x] `bootstrap/axpc0/ir/ir.py`'s `Global_Decl`/`Module.globals` (reserved since M3, unused until now)
      are populated by `lower.py`'s `_lower_static`, scoped to scalar types only (same scoping style as
      everywhere else in this file): an array/struct/SoA static needs this file's own layout-aware byte
      packing extended to match, not just a bigger dispatch table, and nothing in `tests/run/*.axp` needs
      it yet. A static with an all-zero initializer (explicit `= 0` or no initializer at all) is placed in
      `.bss`; any other constant initializer is packed to its exact byte width (`_pack_scalar_const`, the
      same little-endian pack-format/mask convention `ir/interp.py`'s own `_FMT`/`_MASK` already use) and
      placed in `.data` (memory.md §1.2's own rule, not a new one)
- [x] Reading/writing a `static $name` goes through a new IR instruction `global_addr` (`ptr`, no
      operands, `attrs["name"]` = the bare static name) -- hooked into `_resolve_base`/`_lower_varref`'s
      existing address-backed-name fallback (`FnLower._global_base`) so a static behaves exactly like any
      other address-backed name, and into `_lower_assign`'s dispatch (a static must not be mistaken for an
      ordinary SSA-register local, which has no address to read `_var_types` from)
- [x] `ir/interp.py`: `Machine.__init__` allocates one persistent segment per global (not per-call like
      `alloca`'s locals), initialized from its packed bytes or left zero; `global_addr`'s execution looks
      up that segment
- [x] `target/x86_64/codegen.py`: `global_addr` reuses the exact same `lea_rip`/`"rip"`-fixup machinery
      `.rodata` string literals already use (`codegen.global_label` names the symbol); inherited unchanged
      by `codegen_ssa.py`'s subclass, consistent with that tier's whole design (only value-location and
      copy resolution are overridden, never per-instruction translation)
- [x] `elf/writer.py`: the third `PT_LOAD` (R-W) segment elf.md §2 always specified, covering `.data`
      (real file bytes) followed by `.bss` (`SHT_NOBITS`, reserved address space only, `memsz > filesz`)
      in one segment as elf.md §2 requires -- omitted entirely (not written empty) for any program with no
      `static` globals, verified byte-for-byte identical to the pre-M6 output for all 11 existing fixtures
- [x] `target/x86_64/link.py`: computes `.data`/`.bss` layout and each global's final absolute address
      before resolving fixups (RIP-relative patches must land in `text` bytes *before* `writer.build_elf`
      runs); every entry padded to a multiple of 8 bytes so alignment up to 8 is satisfied without
      `writer.py` needing per-global alignment awareness at all
- [x] `tests/run/static_globals.axp` (exit 103): one `.bss` global mutated across 3 calls, one always-zero
      `.bss` global, one non-zero `.data` global -- interpreter and native agree, and the `.data`/`.bss`
      section sizes/offsets/bytes were hand-verified once against `readelf -lS`/`xxd` during development
      (the `.data` bytes are exactly `64 00 00 00 00 00 00 00`, i.e. `100i32` padded to 8 bytes)
- [x] Full regression: all 12 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four `--regalloc-limit` values) -- no regression in any pre-existing fixture
- [x] CI green on `main` for this checkpoint (merge commit `b404407`)

### M6, checkpoint 2: Context (`r15`), `r14`'s bump allocator, VM arena
memory.md §1.2's single hardest, most specific piece of M6: the lazy-commit temp arena, driven entirely
by a cold branch rather than `SIGSEGV`. Scoped to a fixed-size reservation and constant-size allocations
only (see the carry-forwards below) -- the mechanism itself (real `mmap`/`mprotect`, real 2 MiB
incremental commits, correctly interacting with the real register allocator) is genuine, not a stub.
- [x] A new user-facing builtin, `temp_alloc($size): *byte` (`sema.py`), scoped to a **compile-time
      constant** size that is already a multiple of 16 (memory.md §1.2's own invariant -- lowered as a
      restriction in `lower.py`, not a type error, the same scoping style used everywhere else in this
      file) -- lowers to a new IR instruction `temp_bump` (`ptr`, one `Const` operand), added to
      `const_fold.py`'s `_NOT_FOLDABLE`, `dce.py`'s `_SIDE_EFFECTS` (it mutates the arena cursor even when
      its own result is unused, unlike `alloca`), and `liveness.py`'s `_CALL_LIKE` (its native cold path
      makes a real internal call, so any value live across it needs exactly the same callee-saved-or-spill
      treatment a real `call` already gets)
- [x] `ir/interp.py`: `Machine` grows one never-shrinking segment per `temp_bump` call (the same
      "correct values, not real OS mechanics" simulation `alloca` already uses -- no commit/mmap
      simulation needed since a Python `bytearray` has no capacity to run out of)
- [x] `target/x86_64/codegen.py`'s `_emit_temp_bump`: the fast path is 5 register-only instructions
      mirroring memory.md's own asm sketch (`mov rax,r14; mov rdx,rax; add rdx,n; cmp rdx,[r15+commit_end];
      jbe resume`); the cold path stashes the old cursor on the stack (`sub rsp,16`, not a lone `push`,
      to keep 16-byte alignment at the nested `call`), calls `__axp_arena_grow`, and recomputes the new
      cursor afterward. `rax`/`rcx`/`rdx`/`rdi` need no save/restore of their own precisely *because*
      `temp_bump` is in `_CALL_LIKE` -- the allocator never lets a general-pool value's live range cross
      it at all, the same reasoning that already makes a real `call` safe to clobber caller-saved
      registers around
- [x] `target/x86_64/link.py`: `__axp_arena_grow` (`rdi` = the cursor value that must become committed)
      is a small, hand-written, non-AXP function placed in `.text` exactly like `_start` is -- rounds up
      to the next 2 MiB boundary, `mprotect`s only the newly-needed range in one call, then updates the
      hidden Context block's `COMMIT_END` field. `r8`/`r10` hold the two values that must survive the
      `mprotect` syscall (never clobbered by `syscall` itself, unlike `rax`/`rcx`/`r11`, abi.md §5)
- [x] `_start` now reserves the arena (`mmap(PROT_NONE, MAP_PRIVATE|ANONYMOUS|NORESERVE)`, memory.md
      §1.2's `reserve`) before calling `main`, seeds `r14` at the arena's base and `r15` at a hidden,
      16-byte, always-zero-initialized Context block placed at the very start of `.bss` (ahead of any user
      `static` global, invisible to `global_addr` -- AXP source can never reference it). The block's
      address is not known until the whole `.data`/`.bss` layout is computed, which itself needs `_start`'s
      own byte length first; resolved by assembling `_start` as prefix/placeholder/suffix pieces (any
      64-bit immediate encodes to the same 10 bytes) and patching the placeholder's bytes once the real
      address is known -- the same "layout first, patch the bytes after" shape every other fixup already
      uses, just an absolute 8-byte patch done locally here instead of through the general fixup list
- [x] `tests/run/temp_arena.axp` (exit 34): two 3 MiB allocations force two separate `mprotect` growths
      (4 MiB then 6 MiB committed), with a third value (`$marker`) that must survive both `temp_bump`
      calls -- exercised under all four `regalloc-stress` limits, including `--regalloc-limit=1`, to
      prove the `_CALL_LIKE` treatment actually protects it under real pressure, not just by assertion.
      Verified three ways beyond the exit code matching the interpreter: a value is actually written
      through the returned pointer and read back correctly (proving the memory is genuinely committed,
      not just that the pointer arithmetic happens to look right), and `strace -e trace=mmap,mprotect`
      shows exactly `mmap(..., 1073741824, PROT_NONE, ...)` followed by `mprotect(base, 4194304, RW)` and
      `mprotect(base+4MiB, 2097152, RW)` -- one minimal, incremental `mprotect` per growth, matching
      PLAN's own M6 acceptance criterion style ("16 MiB costs exactly one mprotect")
- [x] Full regression: all 13 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four limits) -- no regression in any pre-existing fixture
- [ ] **Carry-forwards:** the OOM/reservation-exceeded panic path (silently undefined if a program
      allocates past the 1 GiB reservation -- `RESERVE_END` is reserved as a Context field but never
      checked yet); `temp_alloc` with a non-constant or dynamically-computed size; `madvise(MADV_HUGEPAGE)`
      on each newly committed range (a real optimisation memory.md mentions, not a correctness
      requirement); `using $arena { }`/`temp { }` (saving/restoring `r14` at a scope boundary, and
      swapping `ctx.alloc`) -- needs this checkpoint's arena as a prerequisite, which is exactly why it
      came first; `defer`/`errdefer`; a real `Context` struct with `$alloc`/`$panic` fields usable from
      AXP source itself (right now the Context block is entirely compiler-internal, invisible to and
      unnamed by any AXP program)
- [x] CI green on `main` for this checkpoint (merge commit `80c22b0`)

### M6, checkpoint 3: `temp { }` blocks
- [x] `temp { ... }` (memory.md §1.2): saves `r14` on entry (`lower.py`'s `_lower_temp`, a new
      `temp_cursor_get` IR instruction), lowers the body normally, restores it on exit (`temp_cursor_set`)
      -- freeing everything the body allocated via `temp_alloc` in one step, however much that was.
      `codegen.py`'s own case for both is two ordinary register moves (`mov rax,r14`/`mov r14,rax`) through
      the usual `load_into`/`store_from` hooks; neither needs `liveness.py`'s `_CALL_LIKE` at all, since
      neither makes an internal call the way `temp_bump`'s cold path does
- [x] **Scoped to a body with no `return`/`break`/`continue` reaching out of it** (`_contains_early_exit`,
      a generic dataclass walk in the same style as this file's own `_address_taken_vars`): restoring
      `r14` correctly on that kind of exit needs the same scope-stack-aware cleanup machinery
      `defer`/`using` will also need, so it is worth building once for all three rather than bolted onto
      `temp` alone first -- a clear `LowerError` here (RULE §5.1), not a silent leak of the restore
- [x] `ir/passes/const_fold.py`/`dce.py`: `temp_cursor_get`/`temp_cursor_set` added to `_NOT_FOLDABLE`;
      `temp_cursor_set` added to `_SIDE_EFFECTS` (it has no result of its own to keep it alive otherwise,
      same reasoning `store` already needed this for)
- [x] `ir/interp.py`: `temp_cursor_get`/`set` read/write `Machine.temp_cursor` directly (the same
      "correct values, not real OS mechanics" simulation `temp_bump` already uses)
- [x] `tests/run/temp_block.axp` (exit 62): a `temp { }` block allocates and uses 3 MiB, then a
      *later*, outside allocation reuses memory the block's own allocation already committed -- proven,
      not just asserted, via `strace -e trace=mmap,mprotect` showing exactly 2 `mprotect` calls total
      (one for the 16-byte allocation before the block, one for the 3 MiB one inside it; the 16-byte
      allocation *after* the block correctly hits the fast path, no third `mprotect`)
- [x] Full regression: all 14 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four limits)
- [ ] **Carry-forwards:** `temp { }`/`using { }` containing `return`/`break`/`continue`; `using $arena { }`
      (swapping `ctx.alloc`, needs a real Allocator abstraction that does not exist yet); `defer`/
      `errdefer` (needs the same scope-stack cleanup machinery)
- [x] CI green on `main` for this checkpoint (merge commit `a733b3b`)

### M6, checkpoint 4: the scope-stack cleanup machinery -- `defer`, and `temp { }` with early exits
The piece checkpoint 3 explicitly deferred: `return`/`break`/`continue` reaching out of a `temp { }`
block, plus `defer` itself -- both need the exact same thing (every currently-open scope unwound in
LIFO order on any exit), so this builds it once for both rather than bolting one onto the other.
- [x] `FnLower.cleanup_stack`: a list of open frames, `("temp", saved_r14, scope_id)` or
      `("defer", ast_body, scope_id)`. `lower_block` (used uniformly for every `{ }` in this file -- `if`/
      `while`/`for`/function bodies, not just `temp`) now captures `depth = len(cleanup_stack)` on entry
      and, via the new shared `_lower_scoped_statements`, unwinds and pops every frame opened at or after
      that depth once the block ends *normally* -- which is what makes a `defer` declared inside an
      untaken `if`-branch correctly never fire, and a `defer` inside a branch that *is* taken correctly
      fire right when that branch's own block ends, not linger until the whole function returns
- [x] `return`/`break`/`continue` (`lower_stmt`) now walk `cleanup_stack` themselves before jumping: a
      bare `return` unwinds the *entire* stack (exits every enclosing scope); `break`/`continue` only
      unwind down to the depth `loop_stack`'s own entry recorded when that specific loop was entered
      (an outer `temp { }` wrapping the whole loop stays open across an inner `break`, correctly). The
      return *value* expression is lowered before any cleanup runs, matching ordinary defer semantics
      everywhere else (Go, Zig, ...): cleanup can still observe/mutate shared state, but can't retroactively
      change an already-evaluated return value
- [x] `temp { }`'s own early-exit restriction from checkpoint 3 is **lifted**: it now just pushes its
      frame and lowers its body through the same shared machinery, so `return`/`break`/`continue` inside
      it restore `r14` correctly via the general mechanism, not a special case
- [x] `defer <stmt>;` (ir.md §11.9): pushes a frame holding the deferred AST node itself (not yet-
      lowered IR); `_emit_cleanup` lowers it fresh at *each* exit site it needs to run at -- correct under
      Braun-style SSA construction (each site is its own block, `read_var`/block-params resolve exactly
      as of that point in the CFG), at the cost of duplicated code across exit paths. `errdefer` is not
      lowered yet (needs to tell an error-exit apart from an ok one at the unwind site, which nothing
      here threads through); `return become` inside any open `temp`/`defer` scope is a clear `LowerError`
      (ir.md §11.9: "become bên trong using/defer/temp là lỗi compile")
- [x] `scope_enter`/`scope_exit` IR markers (reserved since M3, never emitted until now) are actually
      emitted around every frame, so `ir/verify.py`'s existing ScopeBalance check is real verification
      from here on, not a check that always vacuously passes -- added to `const_fold.py`'s
      `_NOT_FOLDABLE` and `dce.py`'s `_SIDE_EFFECTS` (no result of their own to stay alive otherwise);
      `codegen.py`/`interp.py` both treat them as pure no-ops (zero runtime cost, exactly as a compile-
      time-only bookkeeping marker should be)
- [x] `tests/run/defer.axp` (exit 6): LIFO order between two defers (hand-computed: wrong order would
      read 98 instead of 89 in the low two digits of the log), and a defer inside an untaken `if`-branch
      provably not leaking into the code after it. `tests/run/temp_early_exit.axp` (exit 6): `return`
      and `break` both escaping a `temp { }` block -- each verified during development via
      `strace -e trace=mprotect` with a *deliberately sized* follow-up allocation chosen so it would
      force a detectable extra `mprotect` call if `r14` had *not* been correctly restored (a naive
      "exit code matches" check does not distinguish the two cases, since both stay under memory the
      temp block's own larger allocation already committed either way)
- [x] Full regression: all 16 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four limits)
- [ ] **Carry-forwards:** `errdefer`; `using { }` (needs a real Allocator abstraction); `return become`
      is rejected rather than made to work inside an open scope (PLAN already says this must be a
      compile error, so nothing is actually owed here, just noting it is enforced now)
- [x] CI green on `main` for this checkpoint (merge commit `3fb8366`)

### M6, checkpoint 5: `panic`
- [x] `panic($msg): never` (semantics.md §9): prints the message and `exit_group(134)`, deliberately
      **without** unwinding (`_lower_panic` never touches `self.cleanup_stack`, so an open `temp`/`defer`
      scope at a `panic` site is correct, not a bug -- `ir/verify.py`'s ScopeBalance exit-point list does
      not include `"panic"` for exactly this reason). Scoped to a string-literal message, the same
      restriction `print`/`println` already have (runtime formatting is `std.fmt`, not built yet)
- [x] `panic` is a new IR *terminator* (added to `ir.TERMINATORS`, no successor edges, same shape as
      `unreachable`) rather than an ordinary `void`-returning call, since it never returns and nothing
      after it in its own block is ever reachable -- `b.is_terminated()` becomes true immediately once
      it is emitted, so dead code after a `panic(...)` statement is skipped the same way dead code after
      `return` already is
- [x] The actual message-printing/address/exit logic is `__axp_panic`, a small hand-written native
      function placed like `_start`/`__axp_arena_grow` (`link.py`), called via an ordinary `call` from
      wherever `panic($msg)` appears -- deliberately a *real* call, not inlined, specifically so the
      callee's own `[rsp]` on entry is a genuine return address (abi.md's usual convention, nothing
      special needed): writes the caller-formatted `(ptr, len)` message to stderr (fd 2), then
      `"  at 0x"` plus 16 hex digits of that return address plus a newline (built with 16 unrolled
      nibble-to-ASCII steps -- compare-and-branch rather than a table lookup, since x86-64's RIP-relative
      addressing has no indexed form to look a digit up with directly), then `exit_group(134)`
- [x] Hand-verified end to end, not just by matching the exit code: natively, stderr came back as
      exactly `panic: something went wrong\n  at 0x0000000000401538\n`, and `objdump` confirmed
      `0x401538` is precisely the byte right after the real `call __axp_panic` instruction
      (`e8 74 fb ff ff` at `0x401533`, a 5-byte instruction) in the disassembly
- [x] **Not yet *symbolised*** (semantics.md's own word for this): resolving the printed address to a
      function name needs a real symbol-table walk at runtime, DWARF/M14 territory -- printing the raw
      address is this checkpoint's honest, explicitly-scoped subset, not a silent shortcut
- [x] `tests/run/panic_stmt.axp` (exit 42): `panic` present in a function but not on the taken path,
      proving its presence does not disturb ordinary control flow. `tests/run/panic_fires.axp`
      (exit 134): the panic path actually taken
- [x] Full regression: all 18 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four limits)
- [x] CI green on `main` for this checkpoint (merge commit `17e3780`)

### M6, checkpoint 6: debug-mode `0xDD` poisoning on `temp { }` exit
The first slice of the debug allocator itself (memory.md §8's own checklist): `temp { }`'s "Lifetime
warning" (§1.2 -- "a pointer into a `temp { }` region must not outlive the block. This is not checked
by the compiler; the debug allocator fills reset temp memory with `0xDD` to expose violations") is now
a real, tested behaviour, not just prose.
- [x] A new IR instruction `temp_poison` (operand: the saved cursor a `temp { }` frame already carries;
      no result) -- `lower.py`'s `_emit_cleanup` emits it for every `"temp"` cleanup frame, immediately
      before the `temp_cursor_set` that restores `r14`, so it still observes the full `[saved,
      current-r14)` range that block committed before the cursor moves back. Reuses the exact cleanup
      machinery checkpoint 4 built (fires on a normal block exit and on an early `return`/`break`/
      `continue` alike, with no special-casing of either) -- added to `const_fold.py`'s `_NOT_FOLDABLE`,
      `dce.py`'s `_SIDE_EFFECTS` (no result of its own to stay alive otherwise, same reasoning
      `temp_cursor_set` already needed this for) and `liveness.py`'s `_CALL_LIKE` (it always makes a
      real internal call, unconditionally rather than on a cold path only, so the saved-cursor operand
      -- read again right after by `temp_cursor_set` -- must be kept out of the caller-saved pool across
      it, same reasoning `temp_bump` already established)
- [x] `ir/interp.py`: `temp_poison` fills `machine.segments[...][start:end]` with `0xDD` directly (the
      same "correct values, not real OS mechanics" simulation every other M6 checkpoint's interpreter
      case already uses), reading `machine.temp_cursor` as the *current* end before `temp_cursor_set`'s
      own case (right after it in dispatch order) resets it
- [x] `target/x86_64/codegen.py`'s `_emit_temp_poison`: not inlined -- a real `call __axp_temp_poison`
      (`rdi` = saved cursor, `rsi` = the current, not-yet-restored `r14`), mirroring `panic`'s own
      "a real `call`, not a special case" choice. `link.py`'s `__axp_temp_poison(rdi=start, rsi=end)` is
      a small hand-written native function placed like `_start`/`__axp_arena_grow`/`__axp_panic`: a
      tight `cmp`/`jae`/`mov byte [rdi],0xDD`/`inc`/`jmp` loop, not `rep stosb` -- `encode.py` has no
      string-instruction support yet, and a plain loop needs none
- [x] Hand-verified end to end, not just by matching the exit code: disassembly confirms `main`'s own
      code really does `mov rdi,r12` / `mov rsi,r14` / `call __axp_temp_poison` right where the block
      exits (`r12` is the saved cursor, correctly placed in the callee-saved pool by the ordinary
      register allocator -- `_CALL_LIKE` membership alone is what makes that automatic, no new allocator
      logic needed), and that `__axp_temp_poison` itself disassembles to exactly the intended
      `cmp rdi,rsi` / `jae` / `movabs rcx,0xdd` / `mov BYTE PTR [rdi],cl` / `add rdi,1` / `jmp` / `ret`
- [x] `tests/run/temp_poison.axp` (exit 221): `$leaked` is assigned a pointer *inside* a `temp { }`
      block and read again *after* it exits -- deliberately exercising the exact violation the spec
      describes, not working around it -- and must read back `0xDD` (221) where it read back `99`
      before the block exited. `$outside`, allocated *before* the block, pins the other edge of the
      poisoned range: it must still read back `0` (untouched), proving the fill starts exactly at the
      block's own saved cursor, not from the arena's base -- a wrong implementation that poisoned too
      much or too little, or not at all, would produce a different exit code, not quietly pass
- [x] Full regression: all 19 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four limits)
- [ ] **Carry-forwards:** the rest of the debug allocator (every heap block's own generation-counter
      side table, double-free/use-after-free trapping, guard pages) needs the `Heap`/`PageAllocator`
      this checkpoint has nothing to do with yet -- `temp { }`'s poisoning is the one debug-allocator
      checklist item that was already buildable on top of M6's existing arena mechanism alone; `using
      $arena { }` (swapping `ctx.alloc`) still needs a real Allocator abstraction
- [x] CI green on `main` for this checkpoint (merge commit `27d5dc4`)

### M6, checkpoint 7: `alloc`/`free` over a real page allocator, with double-free trapping
PLAN's own M6 "Done when" criterion ("debug catches double-free") made real, by finishing what
checkpoint 6 could not reach alone: the debug allocator's generation-style side table over genuine heap
blocks (memory.md §8). Scoped to a raw per-request `mmap`/`munmap` page allocator -- `docs/spec/memory.md`
§7's own `PageAllocator`, and the documented fallback `std.mem.Heap` itself uses for large requests --
not yet the ~48-size-class mimalloc-style `Heap` PLAN §2 describes; that is its own, larger, next
checkpoint, now that this one gives it a real backing allocator to sit on.
- [x] `alloc($expr)`/`free($ptr)` (memory.md §6/§7, PLAN §2) are lowered for real -- `sema.py` already
      type-checked both since M2 (`alloc`'s own existing rule, `t.Pointer(self._check_expr(...))`,
      needed no change at all). `lower.py`'s `_lower_alloc` is scoped to a struct-constructor argument
      (matching the parser's own existing fix-it hint, "alloc(Type(...)) for a pointer"): it computes
      the struct's layout size, emits a new `heap_alloc` IR instruction for that many bytes, and reuses
      `_store_struct_ctor` -- the exact same field-initializing code an ordinary local `let $x =
      Point(1, 2);` already uses -- to write the fields there instead of into an `alloca` slot. `free`
      lowers to the new `heap_free` IR instruction. Both added to `const_fold.py`'s `_NOT_FOLDABLE`,
      `dce.py`'s `_SIDE_EFFECTS`, and `liveness.py`'s `_CALL_LIKE` (both are real native calls)
- [x] `ir/interp.py`: `heap_alloc`/`heap_free` track a plain Python `set` of live segment ids
      (`Machine._heap_live`) standing in for the native side table -- `heap_free` on an unknown or
      already-freed segment raises the same `Panicked` exception `panic(...)` itself uses, so the
      interpreter and native agree on exit 134 for the exact same program, not just on the ordinary
      exit-code path
- [x] `target/x86_64/codegen.py`: both are a `load_into(rdi, ptr-or-size)` and a `call`, nothing more --
      every real decision lives in `link.py`'s two new hand-written native functions (placed like
      `_start`/`__axp_arena_grow`/`__axp_panic`/`__axp_temp_poison`):
      - `__axp_heap_alloc(rdi=size) -> rax=ptr`: rounds up to a page, `mmap(NULL, n, PROT_READ|WRITE,
        MAP_PRIVATE|ANONYMOUS, -1, 0)`, then linearly scans a fixed `__heap_table` (64 slots of
        `{ptr, size, alive}`, reserved in `.bss` next to the other M6 runtime-internal blocks, addressed
        through the exact same `__axp_global$`/`lea_rip` mechanism a `static` global already uses --
        `__heap_table` contains `__`, which no user identifier may, PLAN §4.4b, so it can never collide)
        for a dead slot to claim; a table with no free slot panics ("heap: allocation table exhausted")
      - `__axp_heap_free(rdi=ptr) -> void`: scans the same table for a slot whose `ptr` field matches
        exactly; found-and-alive marks it dead and `munmap`s the block; not-found-at-all *or*
        found-but-already-dead both panic ("heap: invalid or double free") -- memory.md §8's own wording
        covers both cases, so one message is enough
      - Neither helper has an ordinary prologue (both are leaf functions reached directly by `call`, the
        same shape `__axp_arena_grow` already established), so each panic path does its own one-off
        `sub rsp, 8` immediately before `call __axp_panic` to restore the 16-byte alignment abi.md §3
        requires at a `call` -- the one new wrinkle none of M6's earlier hand-written helpers needed,
        since none of them made a nested `call` of their own before this checkpoint
- [x] Hand-verified end to end, not just by matching exit codes: `strace -e trace=mmap,munmap` on
      `tests/run/heap_alloc_free.axp` shows exactly the temp arena's own 1 GiB `PROT_NONE` reservation
      followed by one real `mmap(NULL, 4096, PROT_READ|PROT_WRITE, ...)` and, after `free`, one matching
      `munmap` of that same 4096 bytes; `tests/run/heap_double_free.axp`'s stderr reads exactly
      `heap: invalid or double free\n  at 0x...\n` (exit 134), and `objdump` confirms the real
      `call __axp_panic` inside `__axp_heap_free`'s own disassembly, immediately after the `sub rsp,0x8`
      alignment fix
- [x] `tests/run/heap_alloc_free.axp` (exit 12): an ordinary `alloc`-use-`free` round trip -- the
      struct's three fields read back exactly as constructed, proving the returned memory is real and
      writable, not just a pointer that happens not to crash. `tests/run/heap_double_free.axp`
      (exit 134): freeing the exact same pointer twice traps instead of silently corrupting the table or
      double-`munmap`ing
- [x] Full regression: all 21 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four limits)
- [ ] **Carry-forwards:** `mmap` failure (ENOMEM) is not checked -- a negative "address" would be
      treated as valid and almost certainly fault on first use, an accepted gap for now, same honesty-
      about-scope style as checkpoint 2's own unchecked `RESERVE_END`; `__heap_table`'s 64 slots are a
      small fixed cap, not a growable or hashed table (a table-exhaustion panic catches the overflow
      cleanly rather than leaving it undefined, but the cap itself is a real limit); `alloc` on a bare
      scalar argument (not a struct constructor) is not lowered; the real ~48-size-class mimalloc-style
      `Heap` (PLAN §2) -- today's `PageAllocator` is its own documented large-request fallback, not a
      replacement for it; `ctx.alloc` is not a real, swappable value yet (`using { }` still needs it)
- [x] CI green on `main` for this checkpoint (merge commit `e8dfdf3`)

### M6, checkpoint 8: `@constructor(prio)`/`@destructor(prio)`
`_start`'s own steps 5 and 7 (PLAN §4.6): run every `@constructor` function before `main`, every
`@destructor` function after it, both in the priority order attributes.md §6 specifies.
- [x] `lower.py`'s new `_check_lifecycle_attrs` (called from `_lower_function`, right where `err_type`
      is already recorded) reads `@constructor`/`@destructor` straight off `method.attributes` --
      already populated since M2's Collect pass, needing no `sema.py` change at all -- and records the
      priority as `attrs["constructor_prio"]`/`attrs["destructor_prio"]` directly on the `ir.Function`,
      the same place `err_type` already lives. Scoped to a `function()` signature (no parameters, no
      return value) and a single integer-literal priority argument, both checked here rather than in
      `sema.py` (a lowering-stage restriction on an otherwise ordinary function, this file's usual style)
- [x] `link.py`'s `link_module` collects every function carrying either attribute, sorted ascending
      `(prio, mangled name)` for constructors and the exact reverse for destructors (attributes.md §6);
      `_start_suffix_ops` calls each constructor, then `main`, then -- only when there is at least one
      destructor, so the byte-for-byte original sequence survives unchanged for every program that has
      none, which is every one of M6's own fixtures before this one -- stashes `main`'s own return value
      on the stack (`sub rsp,16` keeps 16-byte alignment at each destructor's own nested `call`, the same
      concern checkpoint 7's panic calls first ran into) across the destructor calls before reloading it
      into `rdi` for `exit_group`
- [x] `ir/interp.py`'s `run_program` runs the same two sorted lists (by bare IR name instead of mangled
      name as the tie-break -- provably identical ordering for any single-module program, since every
      mangled name in one module shares the same prefix) around `entry`, so a fixture exercising this
      gets the same stdout/exit parity between the interpreter and native every other fixture already has
- [x] Hand-verified via `objdump`, not just by matching the fixture's expected output: `_start`
      disassembles to exactly `call ctor_a; call ctor_b; call main; sub rsp,0x10; mov [rsp],rax;
      call dtor_b; call dtor_a; mov rdi,[rsp]; add rsp,0x10; mov rax,0xe7; syscall`
- [x] `tests/run/lifecycle.axp`: two constructors (priority 0 and 1) and two destructors (priority 0 and
      1) each `println` their own name; `main` also prints and returns 7. Expected stdout proves both
      the constructor and the reversed destructor ordering in one fixture (`ctor_a`, `ctor_b`, `main`,
      `dtor_b`, `dtor_a`), and the expected exit code (7) proves a destructor running afterward cannot
      have altered the exit status already captured from `main`
- [x] Full regression: all 22 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four limits)
- [ ] **Carry-forwards:** `@constructor`/`@destructor` on a struct *method* (only free functions are
      checked here, matching `lower_module`'s own free-functions-only scope); a priority argument that
      is a named constant or other compile-time expression, not a bare integer literal
- [x] CI green on `main` for this checkpoint (merge commit `49a59b0`)

### M6, checkpoint 9: MXCSR default in `_start`
`_start`'s own step 3 (PLAN §4.6, abi.md §1.8): round-to-nearest, all exceptions masked, FTZ/DAZ off
(strict IEEE) -- the part of MXCSR support that needs nothing else first, unlike `@denormal`'s
save/restore-on-entry-and-exit machinery or the `cpu.get_mxcsr`/`cpu.set_mxcsr`/`cpu.set_rounding`/
`cpu.set_ftz_daz` intrinsics (PLAN §1.8), neither of which this checkpoint touches.
- [x] `target/x86_64/encode.py`'s new `ldmxcsr(rm)` (`0F AE /2`, abi.md §1.8): a memory-only operand,
      following the exact `_encode_modrm_sib`/patch-offset shape `lea`/`movsd_load` already established
      for a `RipMem` operand. `codegen.py`'s `_encode_one` gained the matching `"ldmxcsr"` op-tuple case
      (identical in shape to the existing `"lea_rip"` case)
- [x] `link.py`'s `_start_prefix_ops` (now taking `rodata`, the same way checkpoint 7's two heap helpers
      do) interns the 4-byte constant `0x1F80` into `.rodata` and executes `ldmxcsr` against it via
      `lea_rip`'s own RIP-relative fixup mechanism, right after `r14` is seeded -- MXCSR doesn't depend
      on `r15`'s own value, so there was no need to wait for the Context block's address the way the
      constructor calls effectively do
- [x] Hand-verified against `objdump`, both ways: the two new golden cases in `tests/encode/
      instructions.{py,expected}` (`ldmxcsr [rip+0]` and `ldmxcsr [rbp-4]`, 59 cases now, up from 57)
      were independently confirmed by assembling the raw bytes and letting `objdump -D -b binary`
      disassemble them back to `ldmxcsr DWORD PTR [rip+0x0]`/`ldmxcsr DWORD PTR [rbp-0x4]`; separately,
      `tests/run/hello.axp`'s own compiled `_start` disassembles to `ldmxcsr DWORD PTR [rip+0xfb3]`
      pointing at a `.rodata` entry whose bytes are exactly `80 1f 00 00`
- [x] Full regression: all 22 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four limits) -- no fixture needed a change, since nothing yet reads MXCSR
      back from AXP source (that is `cpu.get_mxcsr`, a carry-forward) to observe the new default
- [ ] **Carry-forwards:** `@denormal(fast|ieee)` (save/restore MXCSR around a function or block, hoisted
      out of loops); the `cpu.get_mxcsr`/`cpu.set_mxcsr`/`cpu.set_rounding`/`cpu.set_ftz_daz` intrinsics
      (need a new `stmxcsr` encoding too, trivially symmetric with `ldmxcsr` but not written yet since
      nothing needs it); the ABI rule that a callee restores MXCSR control bits before returning --
      vacuously true today since nothing changes them yet, not an enforced invariant
- [x] CI green on `main` for this checkpoint (merge commit `565b2d0`)

### M6, checkpoint 10: a real size-classed front end for `std.mem.Heap`
Checkpoint 7's raw per-request `mmap`/`munmap` page allocator becomes what memory.md §6 always said it
would be -- `Heap`'s own *large-request fallback* -- now that a real free-list front end sits in front
of it for small, common sizes, with no syscall on its fast path at all (the actual point of having a
`Heap` instead of just a page allocator everywhere).
- [x] `link.py`'s `__axp_heap_alloc`/`__axp_heap_free` (the exact same two symbols and calling
      convention `alloc`/`free` already call through -- no `sema.py`/`lower.py`/`ir.py`/`codegen.py`/
      `interp.py` change needed anywhere) now classify `size` against `CLASS_SIZES = (32, 128, 512)`
      -- a small, honestly-scoped subset of PLAN §2's own ~48 classes up to 32 KiB. Anything larger
      falls straight through to the unchanged large-object path (mmap/`__heap_table`/munmap)
- [x] Every block, small or large, carries a 16-byte header right before the pointer handed back to
      AXP source: `[0]` is the class index while alive (or `HEAP_FREED_MARK` once freed) for a small
      block, or `HEAP_LARGE_SENTINEL` for a large one; `[8]` is the "next free block" link while a
      small block sits on its class's free list. This is what lets `free` tell the two kinds apart
      without guessing, and without ever needing to dereference memory that might already be `munmap`'d
      (see the next bullet)
- [x] **Fast path (both directions, no syscall):** `alloc` pops `free_list[class]`'s head; `free`
      pushes the freed block back onto it, after first scanning `__heap_table` *by address value only*
      -- checkpoint 7's own double-free trap already never dereferenced the freed pointer itself, only
      compared addresses against the always-mapped `.bss` table, which is exactly what makes it safe to
      run before knowing whether `ptr` is even a small block at all. Only once nothing in the table
      matches does `free` read the small-class header, safe precisely because a small block is never
      returned to the OS in this round (a documented carry-forward, not an oversight)
- [x] **Cold path (refill):** when a class's free list is empty, one `mmap` of a 64 KiB chunk
      (memory.md §6's own "pages of 64 KiB") is carved into equal blocks and linked onto that class's
      free list in a simple loop (no `idiv`: the carve loop just subtracts each block's own size from a
      running remaining-bytes counter), then control jumps back to retry the ordinary pop -- which
      always succeeds, since one 64 KiB chunk holds many blocks of any of these three classes
- [x] Small blocks also get real double-free protection now, not just large ones: a block's header is
      overwritten with `HEAP_FREED_MARK` on free (distinct from every live class index), so a second
      `free` of the same small pointer is caught by the same header check that routes it, rather than
      silently corrupting the free list or handing the same pointer out twice
- [x] Hand-verified against `strace`, not just exit codes: `tests/run/heap_alloc_free.axp` (a 12-byte
      struct, class 32) now shows exactly one `mmap(..., 65536, ...)` for the chunk refill and **no**
      `munmap` at all; the new `tests/run/heap_large.axp` (520 bytes, over every class) shows exactly
      one `mmap(..., 4096, ...)` and a matching `munmap` on `free` -- proving both paths are actually
      taken, not just asserted. `objdump` confirms `__axp_heap_alloc`'s disassembly matches the classify
      chain, free-list pop, refill, and carve loop exactly as designed
- [x] `tests/run/heap_large.axp` (exit 33): a 65-field, 520-byte struct -- bigger than every size class
      -- allocated, read back (first and last field), and freed, exercising the large-object path
      through the *same* `alloc`/`free` entry points the small classes use
- [x] Full regression: all 23 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four limits) -- `tests/run/heap_double_free.axp` (a small-class pointer)
      still traps correctly, now via the header check rather than the table
- [ ] **Carry-forwards:** the full ~48-class table up to 32 KiB (three classes prove the mechanism,
      not the coverage); small blocks are never returned to the OS (no `madvise(MADV_DONTNEED)`/
      `munmap` for an emptied 64 KiB chunk -- an M12-era "transfer cache" concern per memory.md §6's own
      milestone split); per-thread heaps/remote free/transfer cache (M12, single-thread only here, as
      PLAN itself schedules); a formal, CI-gated `10^8`-allocation benchmark (the Done-criterion's own
      wording) -- this checkpoint makes the *mechanism* capable of sustaining it (no syscall on the fast
      path), but wiring an actual benchmark run into `tools/bench.py` is separate, not yet done
- [x] CI green on `main` for this checkpoint (merge commit `44151e8`)

### M6, checkpoint 11: string literals as ordinary pointer-valued expressions
PLAN's own M6 "Done when" criterion: "`openat` takes a literal without copying". Before this
checkpoint, a string literal could only be lowered inside `print`/`println`'s own special-cased
argument handling (`lower.py`'s `_lower_print`) -- used anywhere else (e.g. a `syscall6` path
argument), `lower_expr` had no case for `ast.StringLit` at all and raised `LowerError`.
- [x] A new IR instruction `str_addr` (`ptr`, no operands, `attrs["bytes"]` = the literal's already-
      decoded bytes) -- `lower.py`'s `lower_expr` now handles `ast.StringLit` generically by emitting
      it, the same "carry the bytes through as an attribute, let codegen intern them" shape
      `call.intrinsic`'s own `"bytes"` attr already established for `print`/`println`. Added to
      `const_fold.py`'s `_NOT_FOLDABLE` (an address is not a foldable constant *value*); no `dce.py`/
      `liveness.py` change needed -- it has an ordinary result DCE already keeps alive correctly on its
      own, and makes no internal call
- [x] `sema.py`'s `syscall6` argument check now special-cases a string-literal argument (skips the
      `t.INT`-assignability check that a literal's own sema type, `t.Array(t.BYTE, None)`, would
      otherwise fail) -- every pointer is a valid 64-bit syscall register value (abi.md §3.2), the exact
      reasoning `print`/`println` already apply to their own string-literal arguments
- [x] `ir/interp.py`: `str_addr` allocates a fresh segment holding exactly the literal's bytes (the
      same "correct values, not real OS mechanics" simulation every other M6 address-producing op
      already uses) -- `syscall6`'s existing `write(fd, buf, len)` simulation already reads from
      *any* segment by address, so this needed no interpreter-side `write` change at all
- [x] `target/x86_64/codegen.py`: `str_addr` is `self.rodata.intern(instr.attrs["bytes"])` + `lea_rip`
      + `store_from` -- byte-for-byte the same mechanism `_emit_intrinsic`'s `print` case already uses,
      just producing a value instead of writing it to stdout directly
- [x] Hand-verified via `objdump`, going beyond the automated fixture: a real `syscall6(257 /*openat*/,
      -100 /*AT_FDCWD*/, "/dev/null", 0, 0, 0, 0)` disassembles to `lea rax,[rip+...]` straight into
      `.rodata`, then `mov rsi,rbx` (the path argument, still the same address, no copy anywhere in
      between) and `syscall` -- and actually succeeds (a non-negative fd) against the real kernel.
      Not itself a `tests/run/` fixture: the interpreter has no virtual filesystem to open a path
      against (the same "not a real OS" scoping M5's own `syscall6` simulation already settled), so
      `openat` specifically cannot be a differential-tested fixture the way `write` can
- [x] `tests/run/syscall_literal.axp` (exit 8, stdout `"literal\n"`): a string literal passed directly
      to `syscall6(1 /*write*/, 1, "literal\n", 8, 0, 0, 0)` -- the one syscall argument-passing path
      both the interpreter oracle and native agree on byte-for-byte, proving the *mechanism* `openat`
      itself also relies on, even though `openat`'s own result isn't differential-testable
- [x] Full regression: all 24 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four limits)
- [ ] **Carry-forwards:** a string literal used anywhere *other* than a direct call argument (e.g.
      stored into a `let`, compared, concatenated) is still not lowered -- `str_addr` only reaches
      `lower_expr`'s generic dispatch, which is enough for `syscall6` and similar call sites, not a
      general `string`/`zstring` type with its own operations (`std.fmt`, M6+ per `_lower_print`'s own
      docstring, still not built)
- [x] CI green on `main` for this checkpoint (merge commit `033d47f`)

### M6, checkpoint 12: the real ~44-class size table
Checkpoint 10 proved the free-list/refill *mechanism* with three classes; this checkpoint gives it
PLAN §2's own "~48 classes up to 32 KiB" for real, with zero other code changes anywhere.
- [x] `link.py`'s `CLASS_SIZES` grows from `(32, 128, 512)` to a 44-entry doubling-with-quarter-steps
      table from 8 to 32768 bytes (each power-of-two range split into 4 linearly-spaced classes, the
      same shape jemalloc/mimalloc-style size classes use) -- 44, not exactly 48, is close enough that
      a different exact count is not a different design. `_heap_alloc_ops`/`_heap_free_ops` already
      generated their classify chain, free-list array size, and per-class branches entirely from
      `len(CLASS_SIZES)`/`CLASS_SIZES` itself (checkpoint 10's own design choice), so this table swap
      needed no other code change at all -- not in `link.py`, and nowhere else
- [x] `HEAP_CHUNK_SIZE`'s fixed 64 KiB is *not* scaled per class: the largest few classes (whose own
      block size, once the 16-byte header is added, approaches or exceeds 64 KiB) only fit one block
      per refill, so every allocation there triggers a fresh `mmap` -- correct, just not amortized the
      way mimalloc's own per-class segment sizing would be. A documented carry-forward, not a
      correctness gap: `tests/run/heap_large.axp` already pins the *other* edge (above every class,
      the large-object fallback) and remains correct regardless
- [x] `tests/run/heap_large.axp` regenerated (4097 `int64` fields, 32776 bytes -- the old 65-field,
      520-byte version now falls inside the new table's own `640`-byte class, so it would no longer
      have exercised the large-object path at all): confirmed via `strace` to still `mmap`/`munmap`
      exactly once (36864 bytes, i.e. `32776 + 16` rounded up to a page), with the same exit code (33)
- [x] Hand-verified via `objdump` and `strace`, not just exit codes: the smallest existing fixture
      (`heap_alloc_free.axp`, a 12-byte struct) now classifies into the `16`-byte class (previously
      `32`) and still shows exactly one `mmap(65536)` refill and no `munmap`; `__axp_heap_alloc`'s
      disassembly confirms the first several classify-chain comparisons are exactly `8, 16, 24, 32, 40`
- [x] Full regression: all 24 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four limits)
- [ ] **Carry-forwards:** everything checkpoint 10 already carried forward still applies (small blocks
      never returned to the OS, no per-thread heaps/remote free/transfer cache, no formal `10^8`-
      allocation benchmark run) -- this checkpoint only replaces the class *table*, not the mechanism
- [x] CI green on `main` for this checkpoint (merge commit `37e9782`)

### M6, checkpoint 13: `madvise(MADV_HUGEPAGE)` on arena growth
memory.md §5's own "hugepage/prefault" checklist item: "`grow` = `mprotect(RW)` in 2 MiB steps, plus
`madvise(MADV_HUGEPAGE)`" -- the one word of that sentence checkpoint 2 left out.
- [x] `link.py`'s `__axp_arena_grow` now issues one `madvise(addr, len, MADV_HUGEPAGE)` immediately
      after its existing `mprotect`, over the *exact same* range (`rdi`/`rsi` are untouched by the
      `mprotect` syscall itself, abi.md §5's own clobber set is just `rax`/`rcx`/`r11` -- the same
      reasoning `r8`/`r10` already relied on to survive it). A hint, not a requirement: its return value
      is never checked, so a kernel with transparent hugepages disabled or unsupported just gets an
      ignored `EINVAL`/`ENOSYS`, never a trap
- [x] Hand-verified via `strace`: `tests/run/temp_arena.axp`'s own two growth steps each show a
      `mprotect(...)` immediately followed by `madvise(..., MADV_HUGEPAGE) = 0` over the identical
      address and length
- [x] Full regression: all 24 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four limits) -- no fixture needed a change, since `madvise`'s own return
      value was never observable from AXP source either way
- [ ] **Carry-forwards:** `Arena.reserve($bytes, hugetlb: true)`/`prefault: true` (memory.md §5's own
      `MAP_HUGETLB`/`MAP_POPULATE` options) are a real user-facing `Arena` *type*'s own API, which does
      not exist yet (only the hidden, compiler-internal temp arena does) -- this checkpoint is the one
      piece of "hugepage/prefault" buildable without that type existing first
- [x] CI green on `main` for this checkpoint (merge commit `0973222`)

### M6, checkpoint 14: scalar `f32`/`f64` arithmetic in the backend
The real prerequisite `std.math` itself needed before any function in it could be written: before
this checkpoint, `codegen.py`'s `_width` had no entry for `f32`/`f64` at all, and every float-typed IR
instruction `lower.py` already emits (`fadd`/`fsub`/`fmul`/`fdiv`/`fneg`, `fcmp.{oeq,one,olt,ole,ogt,
oge}`, `sitofp`/`fptosi`/`fpext`/`fptrunc` -- all of this already existed end to end at the IR level,
proven correct by the interpreter's own `_FLOAT_BINOP`/`_FCMP` since M3) hit a plain `CodegenError`.
This checkpoint is backend-only: no `sema.py`/`lower.py`/`ir.py`/`interp.py` change was needed anywhere.
- [x] **Every float value lives in its own dedicated stack slot, never a persistently-allocated
      register** -- the same deliberate simplification M4's naive integer tier used before M5's real
      RegAlloc, just never extended to floats until now. A new `Frame.float_slot_offset` (parallel to
      `slot_offset`, in both `codegen.Frame` and `codegen_ssa.SSAFrame`) backs two new methods on the
      base `FuncCodegen` class, `load_float_into`/`store_float_from`, inherited **unchanged** by the
      real SSA/RegAlloc tier -- a float value is never a candidate for `regalloc.py`'s GP pools in the
      first place, so there is no "consult the allocator instead" to override the way `load_into`/
      `store_from` are. This one design choice is what keeps the whole checkpoint from needing to touch
      `liveness.py`/`regalloc.py`/`parallel_copy.py` at all
- [x] `target/x86_64/encode.py` grows a width-generic (4 = `f32`/`ss`, 8 = `f64`/`sd`) SSE2 family:
      `movs_load`/`movs_store` (fixed to return a patch offset at all -- M4's own `movsd_load` silently
      discarded it, never a problem until a `RipMem` float-constant operand needed one), `s_binop_rr`
      (add/sub/mul/div), `ucomis_rr`, `xorp_rr` (negation), `cvtsi2s_rr`/`cvttsi2s_rr` (int64 <-> float),
      `cvts2s_rr` (`f32 <-> f64`). 15 new golden cases in `tests/encode/instructions.{py,expected}` (74
      total, up from 59), each independently confirmed against a real `objdump` disassembly
- [x] Parameter passing, call arguments, and return all split into two independent counters/register
      files (`XMM_ARG_REGS`/`XMM_RETURN_REG`, new in `regs.py`) instead of one shared `ARG_REGS`
      sequence -- fixed in *four* places that each had their own copy of "zip params with ARG_REGS"
      (the naive tier's prologue and `_emit_call`, the SSA tier's prologue and its parallel-copy-based
      `_load_args_into_regs`), since a float argument is never a candidate for the int parallel-copy
      machinery (`_location_moves` skips it) the same reason it is never a candidate for `regalloc.py`.
      Block-argument edge copies (`_emit_edge_copy`/`_emit_edge_copy_with_result`, in *both* tiers --
      the naive tier's own copy of this was the one piece checkpoint 14 almost shipped without, caught
      by `float_loop.axp` crashing with a `KeyError` under `--naive-regalloc`, not by inspection) route
      a float param through the same `load_float_into`/`store_float_from` pair directly, never through
      `parallel_copy.sequentialize`: every float value owns a never-reused slot, so a plain sequential
      copy can never collide the way GP register/spill-slot reuse can
- [x] **A real bug caught only by actually running the native binary, not by reasoning about the
      encoding:** `fneg`'s first implementation XORed the sign bit directly against a `.rodata` mask
      through `xorpd`'s own memory operand form -- which requires that address 16-byte *aligned*, a
      guarantee an arbitrary `.rodata` offset does not have. Violating it raises `#GP`, delivered as a
      `SIGSEGV` with a nonsensical `si_addr=NULL`, not a clean "unmapped page" fault -- genuinely
      confusing until `strace`'s own `si_addr` field was inspected directly. Fixed by loading the mask
      into a scratch XMM register via `movs_load` (which has no alignment requirement, being a scalar
      move) first, then `xorp_rr`'s register-to-register form (no memory access at all by that point)
- [x] Hand-verified via `objdump` beyond the golden encoder cases: `add_mul`'s own disassembly shows the
      three `f64` parameters landing in `xmm0`-`xmm2` and the arithmetic chain exactly as designed;
      `classify`'s own disassembly shows `oeq` as `ucomisd`+`sete`+`setnp`+`and` and `ogt` as
      `ucomisd`+`seta`, matching the ordered-comparison mapping documented in `_emit_fcmp`
- [x] `tests/run/float_arith.axp` (exit 187): parameters, all four arithmetic ops, and negation, with
      the final return value shaped specifically to distinguish a sign bug in `fneg` from a magnitude
      bug in `combine` (simply adding the two back together would have hidden exactly that class of
      bug). `tests/run/float_cmp.axp` (exit 224): all six ordered comparisons, including the two
      compound ones (`oeq`/`one`). `tests/run/float_convert.axp` (exit 31): `sitofp`/`fptosi`/`fpext`/
      `fptrunc` chained together. `tests/run/float_loop.axp` (exit 7): a float accumulator carried as a
      `while` loop's own block parameter -- the one fixture that caught the naive tier's missing
      edge-copy fix, and that specifically exercises `_emit_edge_copy` under real iteration, not just a
      single straight-line call
- [x] Full regression, both tiers: all 28 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/
      `repro`/`regalloc-stress` (all four limits) on the real SSA tier, and all four new float fixtures
      independently re-verified under `--naive-regalloc` too (not part of the automated suite's own
      per-fixture loop, since `run_tests.py`'s `native`/`repro`/`regalloc-stress` stages exercise only
      the real tier by default -- a manual check matching the rigor the naive-tier edge-copy bug needed
      to be caught at all)
- [ ] **Carry-forwards:** `uitofp`/`fptoui` (unsigned int <-> float -- x86-64 has no single-instruction
      unsigned form before AVX-512's `cvtusi2sd`, not worth the comparison-and-branch workaround before
      anything needs it); float values as struct fields, array elements, or `atomic_*` operands; a float
      ok-arm in an error union's `ret.err`/`call.err` path (the naive tier's `ret.err` and the SSA
      tier's `_emit_edge_copy_with_result`'s own `params[0]` are both still int-only); `@fast_math`;
      vector (`vec<f32/f64, N>`) forms entirely (M8); the `let $i: int32 = ...`/explicit-annotation
      workaround one `tests/run/float_convert.axp` expression needed for an unrelated, pre-existing
      `let`-inference quirk with a composite expression shape, not investigated further since it is
      orthogonal to float support itself
- [x] CI green on `main` for this checkpoint (merge commit `8155692`)

### M6, checkpoint 15: `std.math`'s first functions -- `sqrt`/`abs`/`floor`/`ceil`/`min`/`max`
Six functions chosen specifically because each is a single *correctly-rounded* x86 instruction --
zero numerical-approximation risk, unlike the genuinely transcendental functions (`exp`/`log`/`sin`/
`cos`/`pow`/...) PLAN §1.6's own SLEEF-style accuracy tiers are really about. `sema.py` already
type-checked all six since before this session (`_UNARY_SAME_TYPE_BUILTINS = {"sqrt", "floor", "ceil",
"abs", "min", "max"}` -- a pre-existing, unused hook); only `lower.py`/`codegen.py` had anything left
to do.
- [x] `lower.py`'s `_lower_call` dispatches `sqrt`/`floor`/`ceil`/`abs` (unary) and `min`/`max` (binary)
      to six new IR instructions (`sqrt`, `ffloor`, `fceil`, `fabs`, `fmin`, `fmax`), scoped to
      `float32`/`float64` arguments only -- integer `abs`/`min`/`max` are a real, separate feature (no
      float instruction involved at all) carried forward, not silently miscompiled as a float operation
- [x] Exposed as bare prelude-style builtins, not `math.sqrt(...)` -- the same scoping choice M5's
      atomics already made, since a real `std.math` *module* namespace needs actual module-qualified
      builtin dispatch that does not exist yet (nothing in the frontend currently resolves
      `path.segment(...)` against anything but a struct static/enum variant)
- [x] `ir/interp.py`: all six reuse Python's own `math.sqrt`/`abs`/`math.floor`/`math.ceil`/`min`/`max`
      directly, and (deliberately not added to `const_fold.py`'s `_NOT_FOLDABLE`) are constant-foldable
      for free through the same "run it through the interpreter's own `_execute`" mechanism every other
      pure op already gets -- confirmed separately: an all-literal-argument version of this checkpoint's
      own test folds away to a single constant at compile time, which is also *why* the committed
      fixture uses function parameters instead, to actually exercise the new codegen
- [x] `target/x86_64/encode.py`: `sqrts_rr` (`sqrtss`/`sqrtsd`), `andp_rr` (`andps`/`andpd`, `abs`'s
      clear-sign-bit mask -- loaded into a scratch register first, never used as `andp*`'s own memory
      operand directly, the same alignment reasoning checkpoint 14's `fneg` fix already established),
      `rounds_rr` (`roundss`/`roundsd`, SSE4.1's 3-byte `0F 3A` opcode map plus an immediate rounding-
      mode byte -- `floor`/`ceil` map onto modes 1/2, with the inexact-exception-suppression bit always
      set, matching every other compiler's own default lowering), and `min`/`max` added directly to the
      existing `s_binop_rr`'s opcode table (`minsd`/`maxsd` are byte-for-byte the same instruction shape
      as `add`/`sub`/`mul`/`div`). 9 new golden cases in `tests/encode/instructions.{py,expected}` (83
      total, up from 74), each confirmed against a real `objdump` disassembly
- [x] Hand-verified via `objdump` beyond the golden cases: `compute`'s own disassembly shows
      `sqrtsd`/`andpd`/`roundsd xmm0,xmm0,0x9`/`roundsd xmm0,xmm0,0xa`/`minsd`/`maxsd` in exactly the
      order the source calls them, `0x9`/`0xa` matching `floor`/`ceil`'s mode-1/mode-2-plus-
      suppress-inexact encoding exactly as designed
- [x] `tests/run/math_builtins.axp` (exit 33): all six functions over function *parameters*, not
      literals (literals alone would constant-fold away before reaching any of the new codegen at all)
- [x] Full regression: all 29 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four limits)
- [ ] **Carry-forwards:** integer `abs`/`min`/`max` (a real, separate feature); the transcendental
      `std.math` functions (`exp`/`log`/`sin`/`cos`/`pow`/...), which need real SLEEF-style polynomial
      approximation to meet PLAN §1.6's own accuracy tiers, not just a single hardware instruction; the
      real `std.math` module namespace (today's bare builtin names are a deliberate stand-in); `round`/
      `trunc` (not in `sema.py`'s own pre-existing `_UNARY_SAME_TYPE_BUILTINS` set, so out of this
      checkpoint's scope on the same "match the existing design intent" reasoning that kept it to
      exactly these six)
- [x] CI green on `main` for this checkpoint (merge commit `895d2e4`)

### M6, checkpoint 16: `@denormal(fast|ieee)` and the MXCSR intrinsics
semantics.md §4: `@denormal(fast)` sets FTZ+DAZ in MXCSR on entry and restores the previous state on
exit; `@denormal(ieee)` forces IEEE handling back on. Scoped to a whole *function* here -- the spec's
own "or block" form needs a block to have a single well-defined entry/exit pair the way a function's
prologue/epilogue already does, which a bare `{ }` does not, and is carried forward.
- [x] `lower.py`'s `_check_lifecycle_attrs` (the same method checkpoint 8's `@constructor`/
      `@destructor` already extended) now also reads `@denormal`, validating its one argument is a
      bare `fast`/`ieee` identifier -- which parses as a one-segment `PathExpr`, the same shape
      `@cpu_dispatch(avx512, ...)`'s own feature names already use, not a string or a `$`-prefixed
      variable -- and records `attrs["denormal_mode"]` on the `ir.Function`, the same place
      `err_type`/`constructor_prio` already live
- [x] **Scoped to the real SSA/RegAlloc tier only.** `codegen_ssa.py`'s `compile_function` reserves an
      extra 8-byte `[saved | scratch]` pair in the frame (`SSAFrame.mxcsr_offset`, parallel to
      `spill_offset`/`float_slot_offset`, not tied to any one SSA value) and, once every parameter is
      in its own home, emits `stmxcsr` (save) + `or`/`and` `0x8040` (FTZ bit 15 | DAZ bit 6) + `ldmxcsr`
      (apply) -- then splices an `ldmxcsr` *restore* into the exact same `_epilogue_prefix_ops`/
      `_EpilogueOpsProxy` mechanism checkpoint 5's callee-saved-register restores already use, so it
      runs before every `leave` on every exit path. The naive tier's `compile_function` raises a clear
      `CodegenError` for `@denormal` instead of miscompiling it -- harmless in practice, since nothing
      in `tools/run_tests.py`'s own automated stages ever builds with `--naive-regalloc` (confirmed by
      reading the stage implementations, not assumed)
- [x] `encode.py`'s new `stmxcsr` is `ldmxcsr`'s own store form (`/3` instead of `/2`, otherwise
      identical). 2 new golden cases, both confirmed against a real `objdump` disassembly
- [x] `get_mxcsr()`/`set_mxcsr($v)` (bare prelude-style builtins, the same scoping choice checkpoint 15's
      `std.math` functions already made) always round-trip through a throwaway stack scratch slot
      (`sub rsp,16` / `stmxcsr`or`ldmxcsr [rsp]` / `add rsp,16`) rather than a value's own destination
      directly: unlike a float value, `get_mxcsr`'s `i32` result is an ordinary GP value free to be
      register-allocated, so it may have no stack slot of its own at all for `stmxcsr` to target
- [x] `ir/interp.py` simulates the entire feature with a plain `machine.mxcsr` field (defaulting to
      `0x1F80`, matching `_start`'s own real default) -- `run_function` saves/sets/restores it around a
      `@denormal` function's own body in a `try`/`finally`, so the interpreter and native agree on
      every `get_mxcsr()` observation a test can make, not just on ordinary arithmetic results
- [x] Hand-verified via `objdump`, not just the fixture's own exit code: `with_fast`'s disassembly shows
      `stmxcsr`/`or eax,0x8040`/`ldmxcsr` on entry and a spliced `ldmxcsr [rbp-8]` (the saved value)
      right before `leave`, exactly as designed
- [x] `tests/run/denormal.axp` (exit 15): all four checks pass -- the default before entering, the
      modified value while inside a `@denormal(fast)` function, the restored default right after it
      returns, and `set_mxcsr`'s own round trip. (An earlier draft of this fixture used decimal weights
      1/10/100/1000 instead of 1/2/4/8 and appeared to fail at 87 instead of 1111 -- a pure exit-code-
      truncation artifact of the test's own design, `1111 & 0xFF == 87`, not a bug in `@denormal` at
      all; caught by checking each sub-value individually before concluding anything was wrong)
- [x] Full regression: all 30 `tests/run/*.axp` fixtures pass under `ir-interp`/`native`/`repro`/
      `regalloc-stress` (all four limits) on the real tier
- [ ] **Carry-forwards:** `@denormal` on a `{ }` block (needs a real block-scoped entry/exit construct,
      which does not exist); `@denormal` under `--naive-regalloc` (a clear error today, not silent
      miscompilation); the compiler-driven hoisting semantics.md §4 describes ("the compiler places the
      switch at the outermost attributed function or block, never inside a loop") -- not applicable yet
      since nothing here ever places the switch anywhere *but* the function's own entry/exit; `cpu.
      set_rounding`/`cpu.set_ftz_daz` (the two named convenience wrappers around `set_mxcsr`, PLAN
      §1.8 -- `get_mxcsr`/`set_mxcsr` themselves are the two this checkpoint actually needed)
- [x] CI green on `main` for this checkpoint (merge commit `2b8e5bc`)

### M6, checkpoint 17: struct methods (self-host pivot, step 1)
PLAN §4.4b / AXP-core: static methods (`Struct.name(args)`, no receiver) and instance methods
(`$recv.name(args)`, an implicit leading `$self: *Struct`) -- needed throughout the self-hosted
`compiler/` source. `sema.py` already fully type-checked these (parsing, `_check_method_call`'s
mutation/arg checks); the gap was entirely in `lower.py`, which had no lowering path for either call
shape or for a method's own body at all.
- [x] `_method_ir_name(struct, method_name)`: mangles to a bare IR name (`"Vec3__sum"`) -- collision-
      free with user code since `__` can never appear in a user identifier (PLAN §4.4b)
- [x] `lower_module` now also iterates `self.program.structs` -> `struct.methods` (generic structs/
      methods skipped, monomorphization carried forward, same as the free-function loop's own generics
      skip); `sorted()` on both loops keeps output deterministic
- [x] `_lower_function`/`_prepare_call`/`_lower_direct_call` each split into a thin wrapper plus a
      generalized `_with_params`/`_for` sibling, so a method and a free function share every byte of
      parameter-expansion, call-argument-matching and call-emission logic -- a method is never a special
      case in any of that code, only in how its receiver is supplied
- [x] `_lower_method(bare_name, struct, method)`: prepends a synthetic `t.Field("$self", t.Pointer(
      struct))` to `method.params` and reuses the *existing* pointer-parameter path unchanged -- the one
      that already does `fl.ptr_pointee[p_name] = fl.field_kind(p_type.inner)` for any `*T` parameter --
      so `$self.x` field access and `$self.method()` nested calls need no new code in the parameter or
      field-access logic itself. (First draft used the key `"self"` instead of `"$self"`; caught before
      any test ran, by checking `ast.Param.name`'s own convention -- it includes the leading `$`, same as
      `ast.VarRef.name`, which is what `$self.x`'s lowering actually looks up by -- not by running
      anything first.)
- [x] `_lower_static_method_call`/`_lower_method_call`, wired into `_lower_call`'s dispatch (a 2-segment
      `PathExpr` callee whose first segment names a struct; a `FieldExpr` callee resolved via the
      existing `_resolve_base`, which already handled a local struct value, a pointer variable, and
      nested field chains without any change). An instance call prepends the receiver's own address to
      `_prepare_call_for`'s flattened args and emits the same `call` shape `_lower_direct_call_for` does
- [x] `tests/run/struct_method.axp` (exit 72): a static method (`Vec3.make_sum(a,b,c): int32`) and two
      instance methods, one mutating through `$self` (`scale`) and one reading (`sum`) -- checked via the
      interpreter first, then `--naive-regalloc`, then the real SSA tier native build (all three agree),
      then the full `tools/run_tests.py` suite (31/31 fixtures, all green, across all four
      `--regalloc-limit` values)
- [ ] **Carry-forwards:** struct-by-value *return* (`Vec3.zero(): Vec3`) is a pre-existing, unrelated gap
      -- `_lower_function_with_params`'s `ret_ir = ir_scalar_type(method.return_type)` only ever
      supported a scalar return for *any* function, method or free; a constructor-style factory method
      needs the hidden-pointer-return ABI extended to returns, not just params, carried forward
      separately. Interface-bound dispatch (`$x.method()` where `x: T` is a generic bound to an
      interface, not a concrete struct) is explicitly rejected with a clear `LowerError`, not silently
      miscompiled -- real interface dispatch is its own, larger self-host-blocking item (see "Next
      steps")
- [x] CI green on `main` for this checkpoint (merge commit `099fcb1`)

### M6, checkpoint 18: `errdefer` (self-host pivot, step 2)
syntax.md §6.7 / abi.md §4: `errdefer` runs only when its scope exits through an error. The parser and
`sema.py` already fully handled `errdefer` (same `ast.DeferStmt.is_err` flag, type-checked identically to
plain `defer`); the gap was entirely in `lower.py`, which raised a clear `LowerError` for it and, more
subtly, never threaded "is this exit an error exit" through `_emit_cleanup` at all.
- [x] `_emit_cleanup(frames, is_err_exit=False)`: an `"errdefer"`-kind frame's body is skipped unless
      `is_err_exit` is true; every other frame kind (`"defer"`, `"temp"`) runs on every exit exactly as
      before -- `scope_exit` is still emitted unconditionally either way, so `ir/verify.py`'s
      ScopeBalance check sees a 1:1 match with `scope_enter` regardless of which body actually ran
- [x] `_lower_defer` pushes `("errdefer", ...)` instead of `("defer", ...)` for `stmt.is_err`; no other
      change, since `_emit_cleanup` already knows how to run either kind's body identically once allowed to
- [x] The one `return <err-arm>;` call site now passes `is_err_exit=True`; every other `_emit_cleanup`
      call site (`return <ok-arm>`/`return;`, `break`/`continue`, a block falling off its own end) keeps
      the default `False` -- none of those are ever an error exit
- [x] **A real pre-existing bug, found while wiring this up, not introduced by it:** `_lower_try`'s own
      error-propagation path (`try f()` where `f()` fails) called `b.ret_err(...)` directly, with no
      `_emit_cleanup` call at all -- skipping *every* cleanup frame, including plain `defer`, not just
      `errdefer`. abi.md §4 is explicit that `try`'s error path must run cleanups in LIFO order before
      returning. Never caught before because no existing fixture combined `try` with an open `defer`/
      `temp` around it (`tests/run/error_union.axp` has neither). Fixed by adding the same
      `_emit_cleanup(..., is_err_exit=True)` call `_lower_try`'s `err_block` was missing, right before its
      `ret_err`
- [x] `tests/run/errdefer.axp` (module `run.errdefer_stmt` -- `errdefer` itself is a keyword and cannot
      appear in a dotted module path; caught by the parser, not assumed, on the first run). Exit 61:
      a `static $log` accumulator (the same side-channel-free style `tests/run/defer.axp` already uses)
      proves both that `errdefer` never fires on an ok exit and that it fires, in the correct LIFO order
      against a plain `defer`, specifically on a `try`'s own auto-propagated error exit -- not just on an
      explicit `return <err-arm>`. Checked via the interpreter, both codegen tiers (native + `--naive-
      regalloc`), and the full suite (32/32 fixtures, all four `--regalloc-limit` values)
- [ ] **Carry-forwards:** `try` is specified as an error inside a `defer`/`errdefer` body (syntax.md
      §6.7) -- not yet diagnosed by `sema.py` (no `in_defer` context flag exists yet); lowering it today
      would likely miscompile rather than error cleanly, since `_emit_cleanup` just inlines the defer
      body's statements via the ordinary `lower_stmt`/`lower_block` path, same as it always has, with no
      awareness that a `try` inside it is invalid
- [x] CI green on `main` for this checkpoint (merge commit `b817b82`)

### M6, checkpoint 19: integer enums + `match`/`is` (self-host pivot, step 3)
PLAN §4.4b / AXP-core: `enum Color: int32 { Red = 1, ... }` (a fieldless, explicitly-reprensented
integer enum -- `types.Enum.is_integer_enum`), plus `match`/`is` over it. `sema.py` already fully
type-checked both (exhaustiveness via `_check_match`, pattern typing via `_check_pattern`); `lower.py`
had zero enum/match/is support at all (its own module docstring listed both as out of scope since M3).
Scoped deliberately narrow, the same risk-ordering `std.math` already used: a *payload* enum (tagged
union, `EnumVariant.fields`) needs real tag+payload construction and match-arm field binding, a much
larger piece carried forward; an integer enum needs none of that, since `layout.py`'s own `_enum_layout`
already short-circuits it to a bare `repr_type`-sized value with no tag/payload at all.
- [x] `ir_scalar_type` now returns an integer enum's `repr_type`'s own scalar IR type (`i8`/`i16`/
      `i32`/`i64`) instead of `None` -- the one change that makes every *existing* scalar-typed code
      path (function parameters, locals, `addr_taken`, comparisons) handle an integer enum for free,
      with no new dispatch needed anywhere else in the file for the common "just pass it around" case.
      A payload enum still correctly returns `None` (untouched, goes through `_resolve_base`/`mem`)
- [x] `EnumName.Variant` as a bare value (`_lower_enum_value`): an integer enum's variant lowers to a
      plain `ir.Const`, the same shape an ordinary int literal already produces -- exactly like the
      existing single-segment named-`const` `PathExpr` branch right above it, just keyed on a 2-segment
      path and `self.program.enums` instead of `self.program.consts`
- [x] `_resolve_enum_pattern_value`/`_collect_pattern_values`: shared helpers `match` and `is` both use
      to learn a pattern's enum type and the set of tag values it matches (`None` for a `Wildcard`/
      `BindPattern`, meaning "matches unconditionally") -- found by searching through an `OrPattern`'s
      own alternatives, since lower.py has no general type-of-expression pass to lean on instead (same
      reason `_classify_return_arm` exists). A `CtorPattern` that binds fields (`Variant($x)`) raises a
      clear `LowerError`, not a silent miscompile, same as an unassigned (auto-increment) variant's value
- [x] `_lower_match`: each non-`else`, non-wildcard arm becomes one `icmp.eq`-chain (`or`-ed together for
      an `OrPattern`'s several variants) guarding its own body block, chained exactly like `_lower_if`'s
      own `then`/`else` recursion. `sema.py`'s own exhaustiveness check (`_check_match`) already
      guarantees every variant is covered when there is no `else` arm, so the dead fallthrough after the
      last arm ends in a real `unreachable` terminator, not an assumption. A value-producing `match`
      (`expected is not None`) requires every arm to actually produce one, enforced the same way
      `catch { }` already enforces it on its own block-bodied arm
- [x] `_lower_is`: `$x is Enum.A | Enum.B` is the exact same `icmp.eq`-chain as one `match` arm,
      standalone, returning the `i8` condition directly
- [x] `tests/run/enum_match.axp` (exit 150): `weight()` -- a value-producing `match` with a single-
      variant arm, an `OrPattern` arm, and an `else` arm; `describe()` -- a void-producing `match` whose
      arms are `Block`s (the statement-style use); two `is` expressions, one true and one false. Checked
      via the interpreter, both codegen tiers, and the full suite (33/33 fixtures, all four
      `--regalloc-limit` values)
- [ ] **Carry-forwards:** payload (tagged-union) enums entirely -- construction with field args, `match`
      field-binding patterns, `@error_of(Enum)` error-set embedding (types.md §7.3); auto-incrementing
      enum variants with no explicit `= N` (sema.py's own `EnumVariant.value` is simply `None` for one
      today -- a pre-existing gap, not introduced here, now surfaced with a clear `LowerError` instead of
      a silent crash); `LiteralPattern`/`RangePattern` over a plain (non-enum) integer scrutinee (no
      general type-of-expression pass to resolve the scrutinee's width from); an unsigned-`repr_type`
      integer enum used in a signed-sensitive op (`<`/`>`/`/`) -- `_is_unsigned`'s own `isinstance(...,
      t.Primitive)` check does not see through an `Enum`, equality/`match`/`is` are unaffected since they
      never consult signedness, but this stays a latent gap for anything that would need it later
- [x] CI green on `main` for this checkpoint (merge commit `d07446a`)

### M6, checkpoint 20: generics in codegen -- real monomorphization (self-host pivot, step 4)
PLAN §4.4b / AXP-core, and a correction to the originally-planned step order: the "interfaces" item
after struct methods turned out to have no separate implementation of its own at all. syntax.md is
explicit: **"Dispatch is static only. Interfaces are used as generic bounds (`<T: Shape>`), and there
is no implicit vtable."** So "interface dispatch" is not a mechanism to build -- it is simply what
*monomorphization* already does automatically, once a generic's type parameter is substituted with a
concrete struct. `sema.py`'s own "Monomorphize" pass (pass 6) is -- by its own module docstring --
"bound-satisfaction checking... full instantiation is a later milestone's concern", so this checkpoint
is that later milestone's first real piece: on-demand specialization triggered from `lower.py` itself,
not a separate compiler pass.
- [x] Scoped to generic *free functions* only, called via the explicit `f<T1, T2>(args)` syntax
      (`ast.GenericCallExpr`, matching exactly what `sema.py`'s own `_check_generic_call` already
      requires -- there is no type-argument inference from call-site argument types in M9). Generic
      structs and generic methods stay carried forward, same as checkpoint 17/19's own carry-forwards
- [x] `Lower` gains a module-wide `self._specialized` cache (`(fn_name, concrete-type-reprs) -> bare IR
      name`) and a `self.module` reference, set once at the top of `lower_module`; `FnLower` gains an
      `outer` back-reference to it (one constructor site to update) so a `GenericCallExpr` encountered
      while lowering any function's body can trigger a new specialization and append it to the module
      directly, with no separate pre-pass over call sites first -- the same "lower on first use" style
      this file already uses for everything else
- [x] `_substitute_type`/`_mangle_type` (module-level helpers): the former mirrors `sema.py`'s own
      private `_substitute` exactly (reimplemented, not imported, since `lower.py` otherwise has zero
      dependency on `sema.py`); the latter builds a symbol-safe mangled name component per concrete type
      argument, scoped to exactly what a generic parameter can resolve to and still lower (scalar,
      pointer, integer enum, or struct)
- [x] `_specialize_generic_function(fn, type_args)`: builds a *substituted* `t.Method` (concrete
      `params`/`return_type`, `generics=[]`) and lowers it through the exact same
      `_lower_function_with_params` every other function already goes through -- nothing inside
      `FnLower` needed to change at all, because once the parameters are concrete, the body's own
      expressions never need to know they came from a generic in the first place (no AST-level
      substitution anywhere in the body). `$v.sum()` on a by-value struct parameter already resolves
      through the existing `_resolve_base`/struct-method-call path (checkpoint 17) with zero new code
- [x] `_lower_generic_call`: resolves the callee, specializes it, then defers to the ordinary
      `_lower_direct_call_for` -- a `GenericCallExpr` has the same `.args` shape `_prepare_call_for`
      already reads, so a monomorphized call is, from that point on, indistinguishable from an ordinary
      direct call
- [x] `tests/run/generics.axp` (exit 113): `identity<int32>` called twice (proving the specialization
      cache -- one lowered body, reused, not two copies) and `total<T: Summable>($v: T)` called with a
      concrete struct that satisfies the bound only structurally (no explicit `Pair: Summable` bound
      needed by `sema.py`'s own rule, though this fixture declares it anyway for clarity) -- proving
      generic-bound method dispatch needs no interface-specific lowering code at all. Checked via the
      interpreter, both codegen tiers, and the full suite (34/34 fixtures, all four `--regalloc-limit`
      values)
- [ ] **Carry-forwards:** generic structs (`struct Box<T> { $v: T; }`) and generic methods; type-argument
      *inference* from call-site argument types (no `f<T>(...)` spelled out); a generic function body
      that references its own type parameter via an `as T` cast or a `T(...)` constructor call (needs
      AST-level substitution inside the body, not just at the parameter/return-type boundary -- this
      checkpoint's fixture avoids both on purpose); a monomorphized function whose substituted return
      type is a struct (struct-by-value return is checkpoint 17's own pre-existing carried-forward gap,
      inherited here unchanged, not reintroduced)
- [x] CI green on `main` for this checkpoint (merge commit `bf10ae9`)

### M6, checkpoint 21: fixed-size arrays ('[N]T') and runtime indexing (self-host pivot, step 5)
PLAN §4.4b / AXP-core. Scoped to a *fixed-size* array (`[N]T`) only -- `layout.py`'s own `size_of`
already specs a slice (`[]T`) as a 16-byte `{ptr, len}` *value*, a materially different representation
(fat pointer, not a single contiguous object `self.mem` already addresses the way a struct local is),
carried forward as its own, larger piece, the same risk-ordering every checkpoint since 17 has used.
- [x] `_resolve_ast_type` (lower.py's own small subset of `sema.py`'s type resolver, used for `let`/
      `var` annotations) gains `ast.ArrayType` (`[N]T`/`[]T`) and enum names -- the latter a small gap
      found while extending this, not previously needed since no `let $x: SomeEnum = ...;` fixture had
      existed before checkpoint 19
- [x] `_lower_decl` gains an `ast.ArrayLit` branch: alloca'd and stored element-by-element exactly like
      a struct constructor already is (`self.mem[name] = (addr, declared)`) -- requires an explicit
      `[N]T` annotation (`let $a: [4]int32 = [...];`), since this file has no array-literal element-type
      inference (no general type-of-expression pass, the same reason `match`/`is` needed a concrete
      `Enum.Variant` pattern to resolve a type from in checkpoint 19)
- [x] **Completes a documented-but-never-implemented half of `gep` itself** (ir.md §5: "`gep base,
      index, scale, offset`"): every existing call site only ever used the 1-operand, constant-`offset`
      form (a struct field's fixed byte offset); array indexing is the first caller needing a *dynamic*
      offset, computed as an ordinary `i64` multiply (`index * elem_size`, reusing already-proven
      arithmetic lowering) and passed as `gep`'s second operand -- so the completed op only ever adds
      one more already-scaled operand to the base address, never a `scale` attribute of its own.
      `interp.py`/`codegen.py` both extended with a 2-line `len(operands) > 1` check; every pre-existing
      1-operand call site is unaffected
- [x] `_resolve_index` (new, mirroring `_resolve_base`'s existing `FieldExpr` branch): resolves `$a[i]`'s
      address generically enough that reading (`lower_expr`'s `IndexExpr` branch, added alongside the
      existing `FieldExpr` one), writing and `+=`-style compound assignment (`_lower_assign`'s own
      existing fallback path, already generic over `_resolve_base`) and `&$a[i]` (`_lower_unary`'s `&`
      case, also already generic) all need zero further new code -- the same "resolve once, every
      existing consumer already composes" design checkpoint 17's struct methods used
- [x] `tests/run/array_index.axp` (exit 199): a `while`-loop read-sum over all four elements (a runtime,
      non-constant index) plus a write-then-read at a literal index, covering both `_resolve_index`'s
      dynamic path and its degenerate (but still dynamically-computed, not specially folded) constant-
      index case. Checked via the interpreter, both codegen tiers, and the full suite (35/35 fixtures,
      all four `--regalloc-limit` values) -- and, given this checkpoint touches raw address arithmetic
      directly, additionally hand-verified via `objdump`: the disassembly shows exactly the designed
      `imul` (index × element size) followed by `add` (base + scaled offset) sequence, with a 32-bit
      load/store at the end matching the `int32` element width
- [ ] **Carry-forwards:** slices (`[]T`) entirely -- construction, `.len`, `alloc_slice<T>`, slicing
      syntax (`arr[a..b]`); an array of structs (rejected today with a clear `LowerError`, needs the
      same struct-GEP-then-recurse logic `_resolve_base`'s own `FieldExpr` branch already has for a
      struct field, just keyed by a computed rather than a fixed offset); bounds checking (none at all
      today -- debug-mode bounds checks are a `std`-level concern for later, same as `@error_of`)
- [x] CI green on `main` for this checkpoint (merge commit `a9425b1`)

### M6, checkpoint 22: slices ('[]T') (self-host pivot, step 6)
PLAN §4.4b / AXP-core, memory.md §1. The checkpoint 21 carry-forward: a slice is a 16-byte `{ptr, len}`
*value* (`layout.py`'s own spec, unchanged), but it turns out to need almost nothing new once it is
address-backed in `self.mem` exactly like a fixed array or struct local already is -- the same place
checkpoint 21's own completed `gep` dynamic-indexing machinery already lives.
- [x] `alloc_slice<T>($n)` (memory.md §1's own named example): intercepted in `_lower_decl` as a
      `GenericCallExpr` whose callee is literally `alloc_slice` -- heap-allocates `n * size_of(T)` bytes
      via the one native `heap_alloc` helper `alloc`/`free` already go through (`ctx.alloc` is still not
      a real, swappable value, carried forward with `using`), then stores `{data_ptr, n}` into a fresh
      16-byte `alloca`. Needs an explicit `[]T` annotation, the same "no element-type inference" rule
      checkpoint 21's array literal already established
- [x] `.len`: intercepted in `lower_expr` *before* the generic `FieldExpr` dispatch (which only ever
      expects a `t.Struct` base) -- a fixed array's `.len` is a plain `ir.Const` (the size is already
      known at lowering time, no runtime storage at all, the same treatment `sizeof` gets); a slice's
      `.len` is an ordinary `load` from its own second word. Falls through to the generic struct-field
      path untouched if the receiver is not actually an `Array` (a struct literally named `$len` a
      field is still found correctly, just resolves its own base address twice, harmlessly)
- [x] `_resolve_index` needed exactly one new line: `_resolve_base(expr.receiver)` already returns the
      *same* `(addr, Array)` shape for both a fixed array and a slice, so the only difference is one
      extra `load` to fetch the slice's own data pointer before the identical dynamic-`gep` address
      computation checkpoint 21 already built runs unchanged. Reading, writing, `+=` and `&$s[i]` all
      still need zero further code, same as checkpoint 21's own "resolve once" design
- [x] `tests/run/slices.axp` (exit 103): `alloc_slice<int32>(4)`, written and read back through a
      runtime index, `.len` read on both the slice and (separately) a fixed array in the same function.
      Checked via the interpreter, both codegen tiers, and the full suite (36/36 fixtures, all four
      `--regalloc-limit` values)
- [ ] **Carry-forwards:** a slice of structs (same restriction checkpoint 21 already has for arrays);
      slicing syntax (`arr[a..b]`, producing a sub-slice); a slice-typed function parameter or return
      value (today a slice only ever exists as a `let`/`var` local -- passing/returning it needs the
      same "small aggregate, N eightbytes" ABI classification checkpoint 17's struct-by-value params
      already use, generalized to recognize a slice's fixed 2-eightbyte shape too, not attempted here);
      bounds checking (still none at all, same carried-forward note as checkpoint 21)
- [x] CI green on `main` for this checkpoint (merge commit `e5f3796`)

### M6, checkpoint 23: payload (tagged-union) enums (self-host pivot, step 7)
PLAN §4.4b / AXP-core, the checkpoint 19 carry-forward: construction (`Shape.Circle(5.0)`) and `match`
with field-binding patterns (`Shape.Circle($r) => ...`) over a real tagged union. `sema.py` already
fully type-checked both (the enum-constructor branch of `_check_call`, and `_check_pattern`'s own
`CtorPattern` field-arity/sub-pattern checking); the gap was entirely in `lower.py`.
- [x] Construction (`_lower_decl`): address-backed in `self.mem` exactly like a struct constructor
      already is -- tag at offset 0 (`EnumLayout.tag_size`), payload fields at their own
      `variant_offsets` within `payload_offset`. **`EnumVariant.tag` is never actually assigned
      anywhere in `sema.py`** (confirmed by reading it, not assumed) -- the tag this file uses is each
      variant's own position in `enum.variants` (declaration order, deterministic), the same positional
      scheme both the construction side and `_collect_pattern_values` use
- [x] `_lower_function_with_params`/`_prepare_call_for` (the by-value struct-parameter/-argument
      expansion checkpoint 17 and M5 already have) generalized to also classify a payload enum the
      same "small aggregate, N eightbytes" way (abi.md §2) -- it only ever needed `EnumLayout.size`/
      `.align` in place of `StructLayout.size`/`.align`, the rest of the expansion logic is identical
- [x] `_lower_match`/`_collect_pattern_values` generalized for a payload-enum scrutinee: resolved to
      its own *address* (never a bare scalar, like a struct), its tag loaded from the shared offset 0
      every variant has; a matching arm's own field-binding pattern is bound via the new
      `_bind_payload_fields` (scoped to a plain `$name` per field -- a nested/literal sub-pattern is
      carried forward) right before its body lowers. `is` stays scoped to integer enums (a field-
      binding pattern has nowhere to bind *into* in a bare expression, carried forward separately)
- [x] **A real, previously-unexercised native-codegen bug, found while passing a payload enum by
      value, not introduced by it:** the generic `load`/`store` ops' operand handling (`codegen.py`,
      shared by both tiers) called `load_into` unconditionally regardless of the value's type --
      `load_into` only ever handles a GP value (`mov_imm` for a `Const`), with no float check at all,
      so a `float64` field's own `store` during construction crashed trying to feed a raw Python
      `float` into `mov_imm64`. Never caught before because every prior float value came straight from
      a parameter or an arithmetic result (checkpoint 14's own scope), never a generic memory load/
      store through an arbitrary address. Fixed by splitting `load`/`store` on the value's own type,
      routing a float through `load_float_into`/`store_float_from` plus the *already-generic* (despite
      its name) `movs_load_rbp`/`movs_store_rbp` ops with an arbitrary base register -- no new encoder
      function needed, only the dispatch split
- [x] `tests/run/payload_enum.axp` (exit 24): `Shape.Circle($r)`/`Shape.Rect($w, $h)`/`Shape.Point()`
      constructed, passed by value to a function, and matched with field binding on two of the three
      variants. Checked via the interpreter, both codegen tiers, and the full suite (37/37 fixtures,
      all four `--regalloc-limit` values)
- [ ] **Carry-forwards:** a nested or literal sub-pattern inside a field-binding `CtorPattern`
      (`Shape.Circle(0.0)` as a pattern, or `Shape.Circle(Vec2($x, $y))`); `is` with a field-binding
      payload pattern; `@error_of(Enum)` error-set embedding (types.md §7.3); a payload enum field of
      struct type (rejected today with a clear `LowerError`, same restriction checkpoint 21/22 already
      have for an array/slice element)
- [x] CI green on `main` for this checkpoint (merge commit `1fb7ed8`)

### M6, checkpoint 24: sizeof/alignof/offsetof (self-host pivot, step 8)
PLAN §4.4b / AXP-core, prelude.md §3. With generic structs (needs `sema.py` surgery) and closures (see
below -- needs new codegen infrastructure, not just `lower.py`) both confirmed bigger than every
checkpoint since 17, this one was picked instead: genuinely trivial once checked, since `sema.py`'s own
`_check_call` already says outright that these three "are usable anywhere, not only inside a `const`" --
they are always a compile-time constant, resolved the same way whether in a `const` or an ordinary
expression. No runtime computation was ever going to be needed; the only question was whether `lower.py`
read the value back out at all, and it did not.
- [x] `_lower_call` intercepts `sizeof`/`alignof`/`offsetof` as bare prelude-style builtins (the same
      scoping choice every other one in this file already makes), each becoming a plain `ir.Const("i64",
      ...)` computed directly from `layout.py`'s own `size_of`/`align_of`/`offset_of` -- the identical
      functions `sema.py`'s own const-eval already calls, so the value lowering produces can never
      disagree with what `sema.py` already proved was a valid compile-time constant
- [x] `_type_arg_from_expr`: `sizeof(int32)`'s argument parses as an ordinary bare-name expression (a
      single-segment `PathExpr`, there being no dedicated type-argument grammar) -- smuggled into
      `_resolve_ast_type` via a synthetic `ast.TypePath`, reimplemented against this file's own type
      resolver rather than importing `sema.py`'s equivalent helper, for the same "zero dependency on
      sema.py" reason every other reimplemented helper in this file exists
- [x] `tests/run/sizeof.axp` (exit 44): `sizeof`/`alignof` on primitives and a struct, `offsetof` on a
      struct field after a padding gap (`Pair.b` at offset 8, past `$a: int32`'s own 4 bytes). Checked
      via the interpreter, both codegen tiers, and the full suite (38/38 fixtures, all four
      `--regalloc-limit` values)
- [ ] **Carry-forwards:** none specific to this checkpoint -- the three intrinsics are now fully
      lowered for every type shape this file can already resolve a type from (primitives, structs,
      enums, pointers, fixed arrays); a slice or a generic type argument simply inherits whatever
      `_resolve_ast_type`/`layout.py` already do or do not support for those, same as everywhere else
- [x] **Closures confirmed to need real new infrastructure, not just `lower.py`, same finding as
      generic structs:** a non-capturing anonymous function (PLAN §5, AXP-core) is sema-complete
      (`_check_anon_fn` already resolves it to a `t.FunctionPtr`), but using one as anything beyond an
      immediately-invoked literal needs a function *value* -- loading a function's own address into a
      register -- which `load_into` (both tiers) explicitly rejects today (`isinstance(value, ir.Global):
      raise CodegenError(...)`), and an *indirect* call (through that loaded address, not a fixed
      symbol name) which `_emit_call` does not support at all (`self.name_map[instr.attrs["callee"]]`
      is always a compile-time-known string, never consulting a runtime value). Confirmed by reading
      both, not assumed. Carried forward with the same "needs its own design pass, not a guess" posture
      generic structs already have
- [x] CI green on `main` for this checkpoint (merge commit `efd3f52`)

### M6, checkpoint 25: generic structs (self-host pivot, step 9; project owner's pick)
PLAN §4.4b / AXP-core, checkpoint 20's own carry-forward. Asked the project owner how to prioritize
given two remaining self-host items both needed a real design pass (generic structs: `sema.py` surgery;
closures: new function-value/indirect-call infrastructure) -- generic structs was the pick, as the more
contained change and the one more likely to see heavy use in a self-hosted compiler's own AST/container
types.
- [x] **The actual fix, in `sema.py` (not `lower.py` -- the first self-host checkpoint since 16 that
      needed to touch it):** `_resolve_type_path` previously returned the *bare* generic struct for
      `Box<int32>`, silently ignoring `path.type_args` entirely, confirmed by reading it in the
      previous checkpoint. Now builds (or, on a repeat reference, returns the cached) a field-
      substituted concrete `Struct` via the new `_specialize_struct` -- the same on-demand,
      cache-by-`(name, type-arg reprs)` style `lower.py`'s own generic-*function* monomorphization
      (checkpoint 20) already uses, now mirrored for structs. Bound-checking reuses the existing
      `_check_bound_satisfied` unchanged
- [x] `_check_generic_call` gains a struct branch (`Box<int32>(5)`, which parses as a `GenericCallExpr`
      the same way any other `f<T>(args)` does -- previously fell all the way through to "unknown
      generic function", since the dispatch only ever checked `self.program.functions`) -- reuses the
      existing `_check_struct_ctor_args` unchanged, since it only ever needed `struct.fields`/
      `.qualified_name`, both already correctly substituted on the concrete struct
- [x] `program._struct_specializations`: one small, new cache dict on `Program`, shared by both
      `sema.py` (which builds it) and `lower.py` (which only ever *looks it up*, by the exact same
      `(qualified_name, type-arg reprs)` key, never rebuilding a specialization itself) -- `lower.py`
      stays with zero dependency on any `sema.py` function, the same design rule every other mirrored
      helper in this file already follows
- [x] `lower.py`: `_resolve_ast_type`'s own `TypePath` branch and `_lower_decl`'s new `GenericCallExpr`
      construction branch both just read the shared cache. Everything downstream of that -- field
      read/write (`_resolve_base`'s existing `FieldExpr` branch), the by-value struct-parameter/
      -argument expansion (checkpoint 23's own generalization) -- needed zero further changes, since a
      concrete specialized struct is, to every one of those, indistinguishable from an ordinary
      (non-generic) struct
- [x] `tests/run/generic_struct.axp` (exit 142): `Box<int32>` and `Box<int64>` as two *distinct*
      concrete instantiations of the same generic struct, each constructed and field-read. Checked via
      the interpreter, both codegen tiers, and the full suite (39/39 fixtures, all four
      `--regalloc-limit` values)
- [ ] **Carry-forwards:** generic *methods* on a generic struct (`_specialize_struct` only ever
      substitutes `fields`; `concrete.methods` stays empty, by design, for this checkpoint); a generic
      struct constructor used as a general expression rather than only via `let`/`var` (the same pre-
      existing scoping limit an ordinary, non-generic struct constructor already has); type-argument
      *inference* (still none anywhere in this file, matching checkpoint 20's own free-function scope)
- [x] CI green on `main` for this checkpoint (merge commit `4667009`)

### M6, checkpoint 26: generic struct methods (self-host pivot, step 10; checkpoint 25's own carry-forward)
PLAN §4.4b / AXP-core. Checkpoint 25 scoped generic structs to fields only, leaving every concrete
specialization's own `.methods` empty on purpose; this picks that up, both in `sema.py` (type-checking)
and `lower.py` (lowering), substituting a method's params/return the same way fields were already
substituted.
- [x] `sema.py`: `program._struct_specialization_origin` (new, alongside `_struct_specializations`,
      populated by the same `_specialize_struct` call) maps a concrete struct's `qualified_name` back
      to `(template, type_args)` -- not a new field on `Struct` itself, since only `_specialize_struct`
      and this checkpoint's own lookups ever need it. `_substituted_struct_method` builds a
      *substituted* `Method` on demand from the template; `_check_method_call`/`_check_field` both try
      it as a fallback when `struct.methods.get(name)` comes back empty -- without this, `$a.set(99)`'s
      own argument against `param.type == T` (an unsubstituted `TypeVar`) would check against the wrong
      type entirely, not just fail to find the method
- [x] `lower.py`: `Lower._specialize_struct_method(concrete, method_name)` mirrors `_specialize_generic_
      function`'s own cache-by-key, lower-on-first-use style, but for a struct's method instead of a
      free function -- looks up the same `(template, type_args)` origin `sema.py` already resolved,
      substitutes params/return, and lowers through the *existing* `_lower_method`/
      `_lower_function_with_params` unchanged (static vs. instance, same split checkpoint 17 already
      has). `_lower_method_call` tries it when `struct.methods.get(field.name)` is empty; `_emit_method_
      call` (new, factored out of `_lower_method_call`'s own tail) is the one piece both the ordinary
      and the generic-struct path share from there on
- [x] The method *body* itself needed zero substitution at all -- `$self.value` inside `Box<T>.get()`
      already resolves through the concrete struct's own (already-substituted) field, the exact same
      `_resolve_base`/`FieldExpr` path checkpoint 17's struct methods always used; `$self` itself binds
      to `*concrete` (a pointer to the *specialized* struct) via `_lower_method`'s existing pointer-
      parameter mechanism, unchanged
- [x] `tests/run/generic_method.axp` (exit 99): `Box<int32>.set($v)` (mutating) and `.get()` (reading),
      both specialized from the same generic template. Checked via the interpreter, both codegen tiers,
      and the full suite (40/40 fixtures, all four `--regalloc-limit` values)
- [ ] **Carry-forwards:** a *static* generic method called with explicit instantiation syntax (e.g.
      `Box<int32>.make(5)` -- `_lower_static_method_call`/`_check_call`'s own struct-static-method path
      were not touched this checkpoint, only the instance-method path `$x.method()` goes through);
      everything else generic structs already carried forward unchanged (methods on a generic struct
      with its own further generic parameters, type-argument inference)
- [x] CI green on `main` for this checkpoint (merge commit `bf0c82f`)

### M6, checkpoint 27: closures -- function values and indirect calls (self-host pivot, step 11)
PLAN §5, AXP-core's own "non-capturing anonymous functions". Asked the project owner directly; told to
implement it (non-capturing, `call rax` / `lea [rip+disp32]`, mark `abi_frozen`), re-confirm `?T` and
`using { }`'s own status, and avoid adding `arr[a..b]` slicing syntax beyond spec when cleaning up
smaller items later. `sema.py` was already fully type-checked for both halves of this (confirmed by
reading it, not assumed): `_check_closure_non_capture` already enforces "no capture", and `_check_call`'s
own generic `callee_ty` fallback already handles calling through *any* `t.FunctionPtr`-typed value. The
entire gap was in `lower.py`/`codegen.py`, which had never produced or consumed a function value at all.
- [x] **Function values:** `load_into` (both tiers) previously raised `CodegenError` outright for an
      `ir.Global` operand; now emits `lea_rip` against the function's own mangled label (`self.name_map`),
      the same way any other `.text`/`.rodata` reference already does. `link.py`'s `"rip"` fixup kind
      (previously resolved only against `rodata_offset`/a global) now also checks `func_offset` -- a
      function's own address is just another RIP-relative reference once the label exists, no new fixup
      kind needed
- [x] A named function used as a plain value (`let $f: function(int32): int32 = add_one;`, no call
      parens) lowers to `ir.Global("fn", name)` in `lower_expr`'s own `PathExpr` dispatch, guarded
      against a *generic* function (no single address until specialized, a clear `LowerError`, not a
      silent miscompile). `$f`'s own full `t.FunctionPtr` signature is stashed in `self.ptr_pointee` --
      the same side-table a `*T` pointer variable's pointee kind already lives in, reused here since
      nothing else in this file tracks a function-pointer-typed variable's signature anywhere else
- [x] `_lower_anon_fn`: an `AnonFn` literal (`function($x: int32): int32 => $x * 2`) lowers to a real,
      uniquely-named top-level function (`anonfn__N`, a deterministic counter -- never `id(expr)`,
      determinism.md's own requirement), appended to the module as soon as it is discovered, exactly
      like a generic specialization already is. An expression body is wrapped in a synthetic one-
      statement `return` block (`_SynthAstNode`, a minimal stand-in `ast_node` -- `_lower_function_
      with_params` only ever reads its `.body`) so it reuses `_lower_function_with_params` completely
      unchanged
- [x] **Indirect calls:** `_lower_indirect_call` (`$f(args)` where `expr.callee` is a plain `VarRef`)
      reads `$f`'s stashed signature to type the arguments/return, then emits the new `call.indirect`
      op. `encode.py` gained `call_r64` (`FF /2`, near indirect -- no REX.W needed, same as `jmp r/m64`/
      `push`/`pop`); `_emit_call_indirect` (`codegen.py`, shared by both tiers) pushes the loaded
      callee address before `_load_args_into_regs` runs and pops it into `rax` right before `call rax`
      -- safe because `_load_args_into_regs` (either tier, confirmed by reading both) never touches
      `rsp` on its own, so the pair nets zero change to 16-byte call-site alignment
- [x] **`abi_frozen` (abi.md §1, attributes.md): marked, not just noted.** `Lower._abi_frozen_pending`
      collects every bare function name referenced as a value anywhere during lowering, applied as
      `func.attrs["abi_frozen"] = True` once `lower_module` finishes (the target may not have its own
      `ir.Function` built yet at the point its address is taken, so this is a deliberate final pass, not
      a retroactive patch mid-lowering); an `AnonFn`'s own synthesized function is marked unconditionally
      at creation, since there is no other way to ever reach it. Has no codegen effect yet (M10a's IPRA,
      the only thing that would ever need to tell `abi_frozen` apart from an internal convention, does
      not exist), but is the attribute ir.md §8 says a frozen function carries, recorded now rather than
      guessed at later
- [x] **A real, previously-unexercised bug in the register allocator, found by a native-tier-only exit-
      code mismatch (31 vs. the correct 31 from the interpreter and the naive tier -- initially 30),
      not introduced by guesswork:** `liveness.py`'s own `_CALL_LIKE` set (which values must avoid every
      caller-saved register across) listed `"call"`/`"call.err"`/`"syscall"`/... but not the brand new
      `"call.indirect"`, so the real SSA tier left a value alive in a caller-saved register straight
      through an indirect call, which `_emit_call_indirect`'s own internal `rax` usage then silently
      overwrote. Fixed by adding `"call.indirect"` to `_CALL_LIKE`
- [x] `call_r64`'s own two new golden cases (`call rax`/`call r11`, the latter exercising `REX.B`) hand-
      verified against a real `objdump` disassembly, same rigor as every other new encoder function this
      session. `tests/run/closures.axp` (exit 31): a named function used as a value and an `AnonFn`
      literal, both called indirectly. Checked via the interpreter, both codegen tiers, and the full
      suite (41/41 fixtures, all four `--regalloc-limit` values) -- and, given the regalloc bug this
      surfaced, additionally hand-verified via `objdump`: the disassembly shows exactly the designed
      `lea`/`push`/(load args)/`pop`/`call rax` sequence for both calls, with the first result correctly
      preserved in a callee-saved register (`rbx`) across the second indirect call
- [ ] **Carry-forwards:** a captured variable (still correctly rejected by `sema.py`'s own
      `_check_closure_non_capture`, unchanged -- this checkpoint only ever implements the non-capturing
      case PLAN §5 actually specifies); calling through a `FieldExpr` or other non-`VarRef` receiver
      shape (`_lower_indirect_call` is scoped to a plain `$f(args)`); more than the ABI's own register-
      count limit of arguments (same pre-existing limit `_emit_call`/`_emit_call_indirect` both share)
- [x] **Re-confirmed, as asked, not re-guessed:** `?T`/`??`/`?.` (optional types) have *zero* lowering
      support anywhere in `lower.py` -- only `_substitute_type`'s generic passthrough touches
      `t.Optional` at all. `layout.py` already specs the representation (`?*T`/`?function(...)`: the
      null niche, no extra tag, already a `size_of` special case; any other `?T`: `{value: T, present:
      bool}`), so the design exists, nothing is lowered. `using { }` is unchanged from checkpoint 20's
      own finding (a real spec ambiguity, not a missing feature) -- **but today's own closures work adds
      one new, relevant fact, not a resolution:** `Allocator`/`Arena` *could* now be hand-built as an
      ordinary struct of function-pointer fields (manual "vtable", no language magic, consistent with
      syntax.md's "no *implicit* vtable") using this checkpoint's own function values, which did not
      exist before today -- but memory.md §2 declares them as real `interface`s, not structs, so doing
      this would be a spec deviation, not an implementation of what is already written down. Still the
      project owner's call, not attempted
- [x] CI green on `main` for this checkpoint (merge commit `336f55b`)

### M6, checkpoint 28: a missing integer-enum value is now a clear diagnostic (self-host pivot, step 12)
Checkpoint 19's own carry-forward, re-examined rather than implemented on the original assumption.
**That checkpoint's own carried-forward note called this "auto-incrementing enum variants" -- checked
against the spec before writing any code, and that framing turned out to be wrong.** syntax.md §4.3's
own grammar makes an integer-enum variant's `= expr` optional syntactically (`variant = ident [ "(" ...
")" ] [ "=" expr ]`), but neither it nor any other spec document (`types.md`, `PLAN.md`, searched, not
assumed) ever states an auto-increment rule for the omitted case. Silently defaulting to one would have
been inventing behavior the spec never wrote down, not implementing something that was already there --
exactly the mistake the project owner's own note about not adding `arr[a..b]` beyond spec was warning
against, just for a different feature.
- [x] `sema.py`'s enum-building pass (pass 2 "Resolve") now diagnoses a missing `= N` directly
      (`MISSING_ENUM_VALUE`, `E0441`) instead of silently letting `EnumVariant.value` stay `None` --
      previously, a program with this gap passed type-checking cleanly and only failed much later, at
      `lower.py`'s own lowering stage (constructing the variant, or using it in `match`/`is`), with a
      more confusing error far from the actual mistake. `lower.py`'s own two matching `LowerError`
      messages (checkpoints 19/23) are now effectively unreachable for any program `sema.py` has
      already checked, but are kept as a defensive fallback, not removed -- this file is still callable
      on an AST that never went through `sema.py` at all
- [x] `tests/sema/type_errors.axp` gained one line (`enum BadCounter: int32 { A = 1, B }`) and
      `type_errors.expected` was regenerated from the real diagnostic output, not hand-written, to stay
      exactly in sync with where `MISSING_ENUM_VALUE` actually fires relative to every other diagnostic
      already in that golden file (pass 2, before the pass-3 `CONTAINMENT_CYCLE` and pass-5 errors it
      sits between). Full suite: 41/41 `tests/run` fixtures plus this updated `tests/sema` golden case,
      all green, across all four `--regalloc-limit` values
- [ ] **Carry-forward, corrected:** whether an omitted integer-enum variant value should ever auto-
      increment at all is now a genuine open question for the project owner (not something to silently
      implement) -- if the answer turns out to be "yes, make it auto-increment", this diagnostic is
      exactly the one place that decision gets reversed, nothing else in `sema.py`/`lower.py` assumes
      either answer
- [x] CI green on `main` for this checkpoint (merge commit `1b8b4ab`)

### M6, checkpoint 29: `try` inside `defer`/`errdefer` is now a clear diagnostic (self-host pivot, step 13)
Checkpoint 18's own carry-forward. Unlike checkpoint 28's auto-increment question, syntax.md §6.7 is
completely unambiguous here: "`try` is an error inside a `defer`/`errdefer` body" -- a real spec rule,
not an assumption, so this one was simply unimplemented, not previously mischaracterized.
- [x] `FnContext` gains `in_defer_depth` (a counter, not a boolean, so nested `defer`-inside-`defer`
      stays correct) incremented/decremented around `_check_stmt`'s own `DeferStmt` handling, the same
      style `ctx.loop_labels` already uses for `break`/`continue` validity. `_check_expr`'s `TryExpr`
      branch checks it first and reports `TRY_IN_DEFER` (`E0442`) before continuing to check the `try`'s
      own operand normally -- the diagnostic does not replace the rest of `try`'s own checking, just
      adds to it, so a `try` that is both inside a `defer` *and* otherwise malformed still gets both
      diagnostics, not just one
- [x] `tests/sema/type_errors.axp` gained a `with_bad_defer(): int|Big` function with a `try` inside its
      own `defer { }`; `type_errors.expected` regenerated from the real output, which also surfaced (not
      a bug, an expected consequence of reusing the same oversized `Big` error type a second time) one
      more `E0404` for `with_bad_defer`'s own return type. Full suite green locally across all four
      `--regalloc-limit` values
- [ ] **No carry-forward left for this one** -- the diagnostic covers both `defer` and `errdefer`
      bodies, at any nesting depth, and both a block-bodied and an expression-bodied one (`_check_stmt`'s
      existing `DeferStmt` branch already dispatches to both shapes through the same wrapped call)
- [x] CI green on `main` for this checkpoint (merge commit `eb3fd4e`)

### M6, checkpoint 30: optional pointers (`?*T`), the null-niche case (self-host pivot, step 14)
PLAN §5, AXP-core's own `?T`/`??`/`?.`. Re-confirmed at checkpoint 27 to have zero lowering support
anywhere; scoped here to exactly the null-niche case abi.md already specs as needing none of the
general machinery -- "`?*T`: uses the null niche and returns in `rax`, with no flag". `sema.py` was
already fully type-checked for `null`/`??` (confirmed by reading it: `NullLit` resolves to `t.Optional(
ErrorType)`, a sentinel assignable to any `?T`; `NullCoalesceExpr` already unwraps to the inner type).
- [x] `ir_scalar_type` treats `t.Optional` with a `Pointer`/`FunctionPtr` inner as plain `"ptr"` -- the
      same one-line-generalizes-everything move checkpoint 19's integer enums and checkpoint 23's
      payload enums already used, letting every existing "ptr"-typed code path (parameters, locals,
      returns) handle a `?*T` for free. Any other `?T` still resolves (`_resolve_ast_type`'s new
      `OptionalType` branch) but is not lowered -- `layout.py`'s own `_optional_layout` ({value,
      present}) is a materially different representation, carried forward separately
- [x] `null` lowers to a plain `ir.Const("ptr", 0)`, accepting `expected` of `None` (so `null == $p`
      works, not only `$p == null`) or `"ptr"`, and rejecting anything else with a clear error rather
      than silently assuming the null-niche case applies
- [x] `??` reuses the *existing* `select` op unchanged (`select($p != null, $p, $fallback)`) -- the
      exact same IR shape `_lower_select` already builds for the `select()` builtin, not a new op
- [x] `tests/run/optional_ptr.axp` (exit 100): a function returning `?*Pt` (non-null via `alloc`, or
      `null`), unwrapped with `??` against a fallback on both paths. Checked via the interpreter, both
      codegen tiers, and the full suite (42/42 fixtures, all four `--regalloc-limit` values)
- [ ] **Carry-forwards:** any `?T` whose inner type is not a pointer/function pointer (needs the real
      `{value, present}` tag+payload representation, a materially larger piece); `?.` (optional field
      access, `OptFieldExpr` -- sema-complete, confirmed, but not lowered); dereferencing a `?*T`
      directly after a null check without `??` (this language has no flow-sensitive null-narrowing in
      `sema.py` at all -- `*$p` still requires exactly `t.Pointer`, never `t.Optional(t.Pointer)`, so
      `??`/`?.` are the only two ways to ever reach the inner `*T`, not a gap introduced by this
      checkpoint)
- [x] CI green on `main` for this checkpoint (merge commit `0c1c47c`)

### M6, checkpoint 31: integer-enum auto-increment, decided with the project owner (self-host pivot, step 15)
Checkpoint 28 diagnosed a missing `= N` rather than guess at an unwritten auto-increment rule, and
recorded the real question as open (PROGRESS.md's own Open Questions). Asked the project owner directly
alongside the decision to start `compiler/`; the answer: auto-increment, C/Rust-style -- the first
omitted `= N` is `0`; each later omitted one continues from the previous variant's own value + 1
(explicit or not); an explicit `= N` resets the counter to `N + 1` for whatever comes after it.
- [x] `sema.py`'s enum-building pass now tracks a running `next_value` counter across `item.variants`
      in declaration order, replacing checkpoint 28's `MISSING_ENUM_VALUE` diagnostic entirely (E0441
      retired, not reassigned -- never reused for anything else)
- [x] `lower.py`'s two matching `variant.value is None` fallback checks (in `_lower_enum_value` and
      `_collect_pattern_values`) are now provably unreachable for any program `sema.py` has already
      checked (every variant always gets a value, explicit or auto-incremented) -- reworded as the
      defensive-only fallbacks they now are, not removed, since this file is still callable on an AST
      that never went through `sema.py` at all
- [x] `tests/sema/type_errors.axp`'s own `BadCounter` case (checkpoint 28's own addition) is removed --
      it no longer produces any diagnostic at all, so there is nothing left for that golden file to
      show; `type_errors.expected` regenerated from the real (now one-diagnostic-shorter) output.
      `tests/run/enum_autoinc.axp` (exit 114) is the real behavioral proof instead: two enums, one with
      every variant omitted (`0, 1, 2`) and one mixing explicit resets with omitted continuations
      (`10, 11, 100, 101`). Checked via the interpreter, both codegen tiers, and the full suite (43/43
      fixtures, all four `--regalloc-limit` values)
- [ ] CI green on `main` for this checkpoint (not yet pushed/merged)

## Next steps
1. ~~Push `m5/isel-regalloc`, confirm CI is green, merge to `main`.~~ Done (merge commit `b51ee92`, CI
   green on `main`).
2. ~~Reorder the milestone table: self-host (M9) moves right after M6, ahead of M7/M8.~~ Done: PLAN §7
   got an "Actual execution order" note, and this file's own milestone table above now reflects it.
3. ~~M6 checkpoints 1-5 (`static` globals, Context/`r14`/VM arena, `temp { }`, `defer`/scope-stack
   cleanup, `panic`).~~ Done (merge commits `b404407`, `80c22b0`, `a733b3b`, `3fb8366`, `17e3780`, all
   CI green on `main`).
4. ~~M6 checkpoint 6: debug-mode `0xDD` poisoning on `temp { }` exit.~~ Done (merge commit `27d5dc4`,
   CI green on `main`).
5. ~~M6 checkpoint 7: `alloc`/`free` over a real `PageAllocator`, with double-free/invalid-free
   trapping.~~ Done (merge commit `e8dfdf3`, CI green on `main`).
6. ~~M6 checkpoint 8: `@constructor(prio)`/`@destructor(prio)`.~~ Done (merge commit `49a59b0`, CI
   green on `main`).
7. ~~M6 checkpoint 9: MXCSR default (`0x1F80`) set in `_start`.~~ Done (merge commit `565b2d0`, CI
   green on `main`).
8. ~~M6 checkpoint 10: a real size-classed free-list front end for `std.mem.Heap`.~~ Done (merge commit
   `44151e8`, CI green on `main`).
9. ~~M6 checkpoint 11: string literals as ordinary pointer-valued expressions (`str_addr`),
   satisfying the "`openat` takes a literal without copying" Done-criterion.~~ Done (merge commit
   `033d47f`, CI green on `main`).
10. ~~M6 checkpoint 12: the real ~44-class size table.~~ Done (merge commit `37e9782`, CI green on
    `main`).
11. ~~M6 checkpoint 13: `madvise(MADV_HUGEPAGE)` on arena growth.~~ Done (merge commit `0973222`, CI
    green on `main`).
12. ~~M6 checkpoint 14: scalar `f32`/`f64` arithmetic, comparisons and conversions in the backend.~~
    Done (merge commit `8155692`, CI green on `main`).
13. ~~M6 checkpoint 15: `std.math`'s first functions -- `sqrt`/`abs`/`floor`/`ceil`/`min`/`max`.~~
    Done (merge commit `895d2e4`, CI green on `main`).
14. ~~M6 checkpoint 16: `@denormal(fast|ieee)` and the `get_mxcsr`/`set_mxcsr` intrinsics.~~ Done
    (merge commit `2b8e5bc`, CI green on `main`).
15. **Self-host pivot (2026-12-19):** reprioritized away from the remaining letter of the M6 checklist
    (transcendental `std.math`, vDSO, the formal benchmark -- all carried forward, unstarted, not
    needed for M9 per PLAN §7) and toward the frontend gaps that actually block `axpc2 == axpc3`.
16. ~~M6 checkpoint 17: struct methods (static + instance, implicit `$self`).~~ Done (merge commit
    `099fcb1`, CI green on `main`).
17. ~~M6 checkpoint 18: `errdefer` (and the `try`-cleanup bug fix).~~ Done (merge commit `b817b82`, CI
    green on `main`).
18. ~~M6 checkpoint 19: integer enums + `match`/`is`.~~ Done (merge commit `d07446a`, CI green on
    `main`).
19. ~~M6 checkpoint 20: generics in codegen (real monomorphization).~~ Done, and it turned out to *be*
    "interfaces" in full. Merge commit `bf10ae9`, CI green on `main`.
20. **`using $alloc { }` re-examined, now a genuine open design question, not just a missing feature --
    see "Open questions" below.** The earlier framing ("blocked on interface dispatch") assumed
    `*Allocator` needs a vtable; checkpoint 20 confirmed syntax.md's "dispatch is static only, no
    implicit vtable" instead, which raises a real question memory.md's own `$alloc: *Allocator;`
    example does not answer: how is a *runtime-swappable* allocator field dispatched at all without one?
    Not attempted speculatively -- flagged for the project owner instead of guessing at unspecified
    mechanics. `using temp $arena { }` (the one PLAN §7 actually lists for M9, not the general-allocator
    form) may turn out not to need this at all -- see the open question's own note.
21. ~~M6 checkpoint 21: fixed-size arrays (`[N]T`) and runtime indexing.~~ Done (merge commit `a9425b1`,
    CI green on `main`).
22. ~~M6 checkpoint 22: slices (`[]T`) -- `alloc_slice<T>`, `.len`, indexing.~~ Done (merge commit
    `e5f3796`, CI green on `main`).
23. **Generic structs re-examined, found to need `sema.py` surgery, not just `lower.py`:** unlike
    every checkpoint since 17, `_resolve_type_path` (`sema.py`'s own type resolver) returns the *bare*
    generic struct for `Box<int32>`, completely ignoring the type arguments -- confirmed by reading it,
    not assumed. Real generic structs need `sema.py` itself to build/cache a substituted concrete
    `t.Struct` per instantiation, a materially bigger and riskier change than any self-host checkpoint
    so far (every other one only ever needed `lower.py`, since `sema.py` had already fully type-checked
    the feature). Payload enums were sema-complete already (confirmed the same way) and taken next
    instead, in this order's place.
24. ~~M6 checkpoint 23: payload (tagged-union) enums.~~ Done (merge commit `1fb7ed8`, CI green on
    `main`).
25. ~~M6 checkpoint 24: `sizeof`/`alignof`/`offsetof`.~~ Done (merge commit `efd3f52`, CI green on
    `main`).
26. **Asked the project owner how to prioritize between the two items that needed a real design pass;
    chose generic structs/methods.** ~~M6 checkpoint 25: generic structs (fields, not methods yet).~~
    Done (merge commit `4667009`, CI green on `main`).
27. ~~M6 checkpoint 26: generic struct methods.~~ Done (merge commit `bf0c82f`, CI green on `main`).
28. ~~M6 checkpoint 27: closures (function values + indirect calls).~~ Done (merge commit `336f55b`,
    CI green on `main`).
29. **Every self-host AXP-core item from the project owner's original priority list is now either done
    or carried forward as a well-scoped, specific gap (no more items needing their own design pass).**
30. ~~M6 checkpoint 28: a missing integer-enum value is now a clear diagnostic.~~ Done (merge commit
    `1b8b4ab`, CI green on `main`).
31. ~~M6 checkpoint 29: `try` inside `defer`/`errdefer` is now a clear diagnostic.~~ Done (merge commit
    `eb3fd4e`, CI green on `main`).
32. **Checkpoint 26's own "static generic method with explicit instantiation" carry-forward corrected,
    same way checkpoint 28's auto-increment one was -- checked against the grammar before planning an
    implementation, and the premise was wrong.** `Box<int32>.make(5)` is not valid syntax at all:
    syntax.md §7.2's own parser only ever reads a `<...>` type-argument list *after* a full `a.b.c`
    dot-chain (`_parse_ident_primary`, confirmed by reading it), never between two segments, so there
    is no grammar position for type arguments between a struct name and a static method name. The only
    way `Box`'s own `T` could reach a static method call is type-argument *inference* from context
    (`let $b: Box<int32> = Box.make(5);`, inferring `T=int32` from the annotation) -- a real, separate,
    larger feature (inference does not exist anywhere in this file for *any* generic call, free-
    function or struct), not a small carry-forward fix. Not attempted.
33. ~~M6 checkpoint 30: optional pointers (`?*T`).~~ Done (merge commit `0c1c47c`, CI green on `main`).
34. ~~M6 checkpoint 31: integer-enum auto-increment.~~ Lowering/sema done and fixture green locally
    (interpreter, both codegen tiers, full suite); not yet pushed/merged.
35. **Decided with the project owner: start `compiler/`, beginning with the lexer -- the actual M9
    self-host milestone, not further `axpc0` feature work.** `axpc0`'s own AXP-core coverage is judged
    sufficient to begin; the remaining small carry-forwards (calling through a non-`VarRef` function-
    pointer receiver, checkpoint 27; `?.` and a non-pointer `?T`, checkpoint 30; a nested/literal
    sub-pattern inside a field-binding `CtorPattern`, checkpoint 23) are fixed only if `compiler/`'s own
    source genuinely needs one, not implemented ahead of time. `using { }` stays explicitly deferred,
    not resolved -- `compiler/` passes `*Arena` explicitly instead, sidestepping the open question
    rather than answering it. Debug-mode bounds checking on array/slice indexing (checkpoint 21's own
    carry-forward) may be worth doing earlier than the others if testing the lexer/parser needs to
    catch a slice index-out-of-bounds. Slicing syntax (`arr[a..b]`) stays scoped to exactly what the
    spec already defines, the project owner's own explicit note, if it comes up at all. Type-argument
    inference for any generic call (checkpoint 32's own finding), a captured closure (PLAN §5's own
    scope, correctly rejected), the transcendental `std.math` functions, vDSO `clock_gettime`, and the
    formal `10^8`-allocation benchmark all stay carried forward, not needed for M9.

## Environment notes
- **Development machine:** Windows 10 IoT Enterprise LTSC 2021.
- **Local Linux:** WSL2 Ubuntu 22.04 installed (2026-12-16), passwordless sudo, Python 3.10.12 available.
  Used for fast local iteration during M1; CI (Python 3.12) remains the authoritative check (RULE §1).
- **Docker inside WSL2** is still needed to register the `bench-x86_64` self-hosted runner (open item below).

## Decision log
| Date | Decision | Sections |
|---|---|---|
| 2026-12-16 | Syntax: `$` variables, braces, mandatory `;`, reads like English, not PHP-compatible | PLAN §0, §12 |
| 2026-12-16 | `let` immutable / `var` mutable; mutating methods inferred | §12.2 |
| 2026-12-16 | Ranges: `until` / `to` + optional `step`; no `down` | §12.5 |
| 2026-12-16 | Errors: `T\|E` + `try`, tag in CF; `struct` only; explicit pointers; no runtime string concat/interpolation | §3.1, §12 |
| 2026-12-16 | Type names `int32/uint8/float32`; `int`/`float` defaults; range types deferred to M14 | §12.3 |
| 2026-12-16 | `use ... as` import aliases | §12.2 |
| 2026-12-16 | x86_64 first; arm64 as a separate track after M9 | §13 |
| 2026-12-16 | CI (GitHub Actions) is the source of truth for tests and benchmarks | §0, RULE §1 |
| 2026-12-16 | Repository content is English only; no AI attribution in commits | RULE §2, §3 |
| 2026-12-16 | `std.math` with accurate/fast tiers, scalar and vector forms bit-identical; scalar in M6, vector in M8 | PLAN §1.6, §10.C, §10.H |
| 2026-12-16 | `@denormal(fast\|ieee)` separate from `@fast_math`; MXCSR intrinsics; default `0x1F80`; MXCSR control bits preserved across calls | PLAN §1.8, §3, §4.6, §13.2 |
| 2026-12-16 | General-purpose `Heap`: size classes, per-thread heaps, remote free, transfer cache; single-thread in M6, multi-thread in M12; allocator-contention bench | PLAN §2, §10.F, §10.H |
| 2026-12-16 | `bench-x86_64` self-hosted runner: AVX-512 (AMX by M13), fixed frequency, isolated cores, online before M8 | PLAN §8 |
| 2026-12-16 | Generic-vs-comparison rule is token-based (whitespace-insensitive); `axp fmt` normalises spacing | PLAN §12.4, syntax.md §7.2, §8 |
| 2026-12-16 | M10 split into M10a (CC/IPRA/RegAlloc) and M10b (machine model, scheduling, calibration) | PLAN §7 |
| 2026-12-16 | Spec split into 17 documents; `docs/spec/` wins over PLAN.md on conflict | RULE §1 |
| 2026-12-16 | `void` type (implicit return type; `void\|E` for error-only functions) | types.md §5 |
| 2026-12-16 | Float→int out of range is an unspecified value in release, not UB; `int → bool` disallowed | types.md §7.2 |
| 2026-12-16 | Error-set embedding via `@error_of(Enum)`; `@test` attribute | types.md §7.3, attributes.md §6 |
| 2026-12-16 | Spec code blocks: `module`-headed blocks are complete files, others parse in snippet mode with `...` placeholders | syntax.md §10 |
| 2026-12-16 | Frame pointers: off in release, on in debug (`--frame-pointers`); stack probes for frames > 4 KiB | abi.md §1, §6 |
| 2026-12-16 | Panic prints a symbolised address and exits with status 134; no unwinding | semantics.md §9 |
| 2026-12-16 | No paid cloud runners. `bench-x86_64` = maintainer's i5-11400H (Tiger Lake-H, AVX-512, no AMX) as a WSL2 self-hosted runner, registered before M8; `tools/cpu_probe.py` makes missing-feature gates SKIPPED | PLAN §8, bench.md §6 |
| 2026-12-16 | Rust (`rustc -O3 -C target-cpu=native`) is a baseline everywhere; function-level benchmarks compare AXP, C and Rust per call (gates: ≤ 1.3× at M7, ≤ 1.0× at M10b) | PLAN §7, §10.H, §11.6, bench.md §4 |
| 2026-12-16 | Zig added as a baseline (0.17.1 pinned, `ReleaseFast` and `ReleaseSafe`); function benchmarks are AXP vs C vs Rust vs Zig, and gates use the fastest | PLAN §10.H, bench.md §2, §4 |
| 2026-12-16 | Benchmarks run in one pinned Docker image (Ubuntu 24.04 by digest, gcc 14, clang 18, Rust 1.100.1, Zig 0.17.1) with identical limits: cpuset pinning (no CFS quota), memory cap without swap, no network | bench.md §10, RULE §7 |
| 2026-12-16 | Benchmark results render as Markdown on the GitHub Actions run summary, and are also kept as `report.md`/`report.json` artifacts | bench.md §9 |
| 2026-12-17 | Range (`until`/`to`/`step`) is a real precedence-level-10 expression reachable from any expression position, not three special-cased call sites; Sema (M2), not the parser, rejects a range used somewhere one is not allowed | syntax.md §7.1, parser.py |
| 2026-12-17 | `...` as a bare expression/statement/field-list placeholder is accepted in every file, not only snippet-mode ones, since the spec's own "complete" (`module`-headed) examples use it too | syntax.md §10 |
| 2026-12-17 | Diagnostics always carry a repo-relative path, never the absolute host path used to open the file | determinism.md §1 |
| 2026-12-17 | Nominal types (`Struct`/`Enum`/`Interface`) compare by qualified name/identity only, never structurally; everything else (`Pointer`/`Array`/`Optional`/`ErrorUnion`/...) compares structurally | types.py |
| 2026-12-17 | Integer/float literals are untyped until used: `expected` threads through `_check_expr`/`let`/`var`/`return`/assign/call-args instead of literals defaulting to a fixed `int64`/`float64` | types.md §6, sema.py |
| 2026-12-17 | Prelude constants (`KiB/MiB/GiB/TiB`, `PI`, `E`) are pre-populated into `program.consts` at `Sema.__init__`, not lazily resolved | prelude.md §12.11 |
| 2026-12-17 | `layout.py` functions are demand-driven and memoized rather than ordered by pass, so `sizeof`/`alignof` can be called from Resolve, Const-eval, or Check-bodies interchangeably | layout.md |
| 2026-12-17 | An `Instr` with a result doubles as its own SSA value (no separate `Value` wrapper); `bool`/`icmp`/`fcmp` results are plain `i8` (0/1), not a separate 1-bit type the spec never asked for | ir.md §2-3, ir.py |
| 2026-12-17 | The IR text format ships printer-only in M3; the parser is deferred to whichever backend milestone first needs hand-written `.ir` fixtures, since every M3 test drives the pipeline through `lower.py` instead | ir.md §5, textfmt.py |
| 2026-12-17 | `lower.py`'s M3 scope: free functions only (no methods/generics/interfaces/closures/enums/match/error-unions/`@soa`/atomics/vectors/`asm`/`defer`/`using`); every unsupported construct is a clear `LowerError`, never a miscompile | ir.md §1, lower.py |
| 2026-12-17 | The interpreter represents pointers as `Addr(segment, offset)` pairs over independently allocated byte-array segments, not raw 64-bit addresses -- realistic addresses are deferred to the ELF-layout backend (M4) | ir.md §7, interp.py |
| 2026-12-17 | Interpreter integers are stored canonically unsigned (raw bit pattern); signed ops (`icmp.s*`, `sdiv`, `srem`, `ashr`, `sitofp`, `sext`) reinterpret on demand instead of the env holding a pre-signed value | ir.md §2, interp.py |
| 2026-12-17 | M4's codegen is a deliberately naive "everything lives on the stack" tier (no register allocation); real ISel/RegAlloc/ABI lowering is M5's job, same split M3 made between a working-but-naive `lower.py` and M5+'s real code generation | PLAN §4, PROGRESS.md M4 checklist |
| 2026-12-17 | Branch relaxation (rel8-then-widen) is not implemented in M4; every jump is unconditionally `rel32` -- always correct, deferred as a size/performance optimisation to M7/M10 | ir.md/PLAN §4.4 |
| 2026-12-17 | A value's own stack slot and the backing bytes of an `alloca` are read/written at exactly that value's declared IR-type width, never a blanket 8 bytes "and hope the rest is zero" -- there is no hardware zero-extension guarantee for a stack slot the way there is for a 32-bit register write | codegen.py |
| 2026-12-17 | The `encode` test stage checks encoder output against bytes verified once by hand against a real `objdump` disassembly, committed as the golden file -- the automated stage itself stays Linux/`objdump`-free (`needs_linux = False`) | PLAN §9, tests/encode/instructions.py |
| 2026-12-17 | M4 writes only two of elf.md §2's three `PT_LOAD` segments (`.text` R-X, `.rodata`+note R); the third (`.data`/`.bss`, R-W) is omitted rather than written empty, since no `static` global is lowered before M6's runtime exists | elf.md §2 |
| 2026-12-17 | M5 scopes down to error unions + `select` + atomics, on M4's still-naive codegen tier; real ISel/RegAlloc, `become`, struct-ABI classification and inline `asm` are explicitly carried forward (not "M5 is done", a scoped slice of it is) | PROGRESS.md M5 checklist |
| 2026-12-17 | A `call.err` target's result lives in `params[0]`, set directly by `lower.py` (never through the edge's own phi/`args` list); DCE treats that specific param as always-live so removing it can never shift every other param at that target down by one | ir.md §3, builder.py, dce.py |
| 2026-12-17 | `return <expr>;` inside a `T|E`-returning function picks ok vs. err by the expression's own statically-known type (an explicit `as` cast settles it outright; a bare literal defaults to ok) -- sema.py accepts either arm without recording which one was meant (a pre-existing hole, see the M5 bug list), so lowering has to decide on its own | lower.py |
| 2026-12-17 | M5's atomics are prelude-style builtin functions over a `*T` pointer (`atomic_load($p)`, ...), not PLAN's own `$x.fetch_add()` method syntax; every op is unconditionally SeqCst | ir.md §3, lower.py, sema.py |
| 2026-12-17 | `return become f(...)` requires the callee's return type to match the caller's exactly (including whether both return `T|E`); error coercion between a tail call's differing error types is deferred | lower.py |
| 2026-12-17 | The interpreter's `syscall6` support simulates only `write`(fd 1/2) and `close` (always `-EBADF`); any other syscall number is a clear `InterpError`, never a silently-wrong simulated result | ir.md §7, interp.py |
| 2026-12-17 | Struct-by-value parameters are limited in M5 to <=32 bytes *and* a size that is a multiple of 8 -- avoids any partial-eightbyte-width classification entirely, at the cost of rejecting oddly-sized structs until that's worth handling | abi.md §2, lower.py |
| 2026-12-17 | Struct-by-value *returns* are not implemented in M5 (only parameters); `ret` would need to carry more than one value, or `sret`, neither of which exists yet | abi.md §2 |
| 2026-12-17 | Full-risk SSA-direct linear-scan RegAlloc chosen over a scoped-down or classical (block-linearization) allocator, after reviewing four specific hazard classes (parallel-copy cycles, early-clobber/fixed-register collisions, the Wimmer-Franz loop-hole bug, width mismatches) and committing to real verification (a register-pressure stress stage, a deliberate torture fixture) rather than just the existing small suite | PLAN §4, PROGRESS.md M5 checklist |
| 2026-12-17 | `rax`/`rcx`/`rdx`/`r10` permanently excluded from both RegAlloc pools (never allocated to any value), rather than tracked as "free when not locally in use" -- structurally eliminates the early-clobber hazard class instead of needing per-instruction interference checks | regalloc.py |
| 2026-12-17 | `liveness.py` gives every value one contiguous hole-free interval (conservative, extended across every block boundary it is live at) rather than splitting around uses -- strictly safer than a hole-splitting allocator, at the cost of more register pressure, not of correctness | liveness.py |
| 2026-12-17 | `codegen_ssa.py` subclasses M4's `FuncCodegen` instead of a parallel from-scratch codegen, overriding only value-location resolution (`load_into`/`store_from`) and edge/call-argument copy resolution; every per-instruction translation method is inherited unchanged | codegen_ssa.py |
| 2026-12-17 | `tools/run_tests.py` gained a `regalloc-stress` stage (`--regalloc-limit` swept over 1-4) as a permanent CI stage, not a one-off script, specifically because ordinary fixtures almost never pressure spilling/cycle-breaks/fixed-register contention on their own | tools/run_tests.py |
| 2026-12-17 | M4's naive tier is kept (not deleted) as `--naive-regalloc`, the repro/differential-fuzzing reference path, since both tiers must agree on every program against the same `ir/interp.py` oracle | link.py |
| 2026-12-17 | M6's `static` globals are scoped to scalar types only (int/float/bool); array/struct/SoA statics raise `LowerError` until this file's layout-aware byte packing is extended to match | lower.py |
| 2026-12-17 | Every `.data`/`.bss` global entry is padded to a multiple of 8 bytes at placement time, so `elf/writer.py` never needs to know a global's own alignment -- simple and sufficient since M6's scalar-only scope never exceeds 8-byte alignment | link.py, elf/writer.py |
| 2026-12-17 | M6 is being built as a sequence of merged checkpoints (`static` globals first), not attempted as one round, given its size (Context, arena, `using`/`temp`/`defer`, panic, debug allocator, `Heap`, `std.math`, vDSO) | PROGRESS.md M6 checklist |
| 2026-12-17 | Context/r14/VM arena implemented via a small set of new, dedicated compiler intrinsics (`temp_alloc`, plus hand-written native-only `_start`/`__axp_arena_grow` sequences) rather than building a general inline-`asm` pipeline first -- mirrors M5's own `atomic_*`/`syscall6` precedent; generic inline `asm` (needed for `runtime/`'s other needs, e.g. `rdtscp`/`cpuid`) stays its own future checkpoint | asm.md §11.1, PROGRESS.md M6 checklist |
| 2026-12-17 | `temp_alloc`'s size argument must be a compile-time constant, already a multiple of 16, checked in `lower.py` (not `sema.py`, since it is a lowering-stage restriction on an otherwise ordinary call, not a type error); dynamic sizes are carried forward | lower.py |
| 2026-12-17 | The temp arena reserves a fixed 1 GiB (`PROT_NONE`, costs no real memory) rather than the spec's own 64 GiB example, a conservative starting size for this checkpoint, easy to raise later; the reservation-exceeded panic path is not implemented yet (carried forward) | link.py |
| 2026-12-17 | The hidden Context block (`r15`) is a compiler-internal 16-byte blob at the very start of `.bss`, never a `static` global and never nameable from AXP source -- `_start`'s own `mov r15, <addr>` immediate is patched after the whole `.data`/`.bss` layout is computed, the same "layout first, patch after" shape every other fixup already uses | link.py |
| 2026-12-17 | `temp { }` is scoped to bodies with no `return`/`break`/`continue` reaching out of them; restoring `r14` correctly on that exit shape needs the same scope-stack cleanup machinery `defer`/`using` will also need, worth building once for all three rather than first for `temp` alone | lower.py |
| 2026-12-17 | `defer`'s scope is the lexical `{ }` block it is written in (runs when that block's own lowering ends, in LIFO order with siblings), not the whole enclosing function (Go-style) -- matches abi.md §3.1b's own "errdefer -> defer -> exit using/temp" unwind-on-any-scope-exit wording more directly than function-only scoping would | lower.py |
| 2026-12-17 | A deferred statement's AST node is re-lowered at each exit site that needs to run it (not lowered once into a reusable IR fragment) -- correct under Braun-style SSA construction as-is (each site is its own block), at the cost of duplicated code across exit paths; revisit if/when that duplication actually shows up in a benchmark | lower.py |
| 2026-12-17 | `scope_enter`/`scope_exit` (reserved in the IR since M3) are emitted starting this checkpoint, making `ir/verify.py`'s ScopeBalance check real from here on; both are zero-cost no-ops in codegen.py/interp.py | lower.py, verify.py |
| 2026-12-17 | `panic` reaches its own message/address/exit logic through a real native `call` to `__axp_panic` (not an inlined sequence), specifically so that function's own `[rsp]` on entry is a genuine return address usable for the "symbolised return address" the spec asks for, with no special-casing needed | codegen.py, link.py |
| 2026-12-17 | `panic`'s printed address is not yet symbolised to a function name (needs a real runtime symbol-table walk, DWARF/M14 territory); printing the raw hex address is this checkpoint's explicitly-scoped subset | link.py, semantics.md §9 |
| 2026-12-17 | `panic` deliberately does not run `temp`/`defer` cleanup (semantics.md §9: "no unwinding"); `ir/verify.py`'s ScopeBalance exit-point check does not include `"panic"`, so an open scope at a panic site is correct, not flagged | ir.py, lower.py |
| 2026-12-18 | `temp { }`'s exit-time `0xDD` poisoning (memory.md §8) is built as its own `temp_poison` IR instruction emitted by the existing cleanup-frame machinery, not folded into `temp_cursor_set` itself -- keeps "restore the cursor" and "fill what it covered" as two separately-testable, separately-skippable (once a release/debug mode distinction exists) steps | lower.py |
| 2026-12-18 | `__axp_temp_poison`'s fill loop is hand-written `cmp`/`jae`/`mov`/`add`/`jmp` rather than `rep stosb` -- `encode.py` has no string-instruction encoding yet, and adding one just for this one loop is not worth it before something else actually needs `rep`/`movs`/`stos` | encode.py, link.py |
| 2026-12-18 | M6's remaining debug-allocator checklist (generation-counter side table, double-free/use-after-free trapping, guard pages) is scoped to come after a `PageAllocator` exists, as its own checkpoint (7) -- `temp { }` poisoning was the one piece buildable on the arena mechanism alone, the rest needs real heap blocks to attach a side table to | PROGRESS.md M6 checklist |
| 2026-12-18 | `alloc`/`free`'s checkpoint-7 scope is a raw per-request `mmap`/`munmap` page allocator (memory.md §7's own `PageAllocator`), not the ~48-size-class mimalloc-style `Heap` PLAN §2 describes -- the size-classed allocator is its own later checkpoint, now with a real backing allocator (and large-request fallback) to sit on | memory.md §7, link.py |
| 2026-12-18 | `alloc($expr)` is scoped to a struct-constructor argument only (matching the parser's own existing fix-it hint); a bare scalar argument is not lowered yet -- `sema.py`'s own type rule already supports either, so this is purely a `lower.py`-stage restriction, not a type-checking gap | lower.py |
| 2026-12-18 | The heap side table (`__heap_table`, double-free/invalid-free detection) is a small, fixed 64-slot array scanned linearly, not a growable or hashed table -- a table-exhaustion panic catches the overflow cleanly, consistent with the project's established "scope now, generalize when something actually needs it" style (regalloc's own two pools, the temp arena's fixed 1 GiB reservation) | link.py |
| 2026-12-18 | A hand-written native helper that itself issues a nested `call` (checkpoint 7's `__axp_heap_alloc`/`__axp_heap_free`, calling `__axp_panic`) must restore 16-byte stack alignment itself with its own one-off `sub rsp, 8` -- none of M6's earlier hand-written helpers (`__axp_arena_grow`, `__axp_panic`, `__axp_temp_poison`) needed this, since none of them made a nested `call` of their own | link.py, abi.md §3 |
| 2026-12-18 | `@constructor`/`@destructor`'s priority argument is scoped to a bare integer literal, checked in `lower.py` rather than `sema.py` (a lowering-stage restriction on an otherwise ordinary function, matching `temp_alloc`'s own compile-time-constant restriction) -- a named constant or other compile-time expression is carried forward | lower.py |
| 2026-12-18 | `_start_suffix_ops` only emits the extra stash-main's-return-value-across-destructors stack traffic when `dtor_mangled` is non-empty -- every program with no `@destructor` (every M6 fixture before checkpoint 8) gets the byte-for-byte original sequence, not a new one that merely happens to behave the same | link.py |
| 2026-12-18 | MXCSR checkpoint 9 is scoped to `_start`'s own default-setting step alone -- `@denormal`'s save/restore-around-a-region machinery and the `cpu.get_mxcsr`/`set_mxcsr`/`set_rounding`/`set_ftz_daz` intrinsics (which would need a new `stmxcsr` encoding too) are carried forward, since nothing in M6's own checklist needs them before the size-classed `Heap`/`std.math`/vDSO work | abi.md §1.8, PLAN §1.8 |
| 2026-12-18 | The size-classed `Heap` (checkpoint 10) is scoped to three classes (`32, 128, 512`), not PLAN §2's own ~48 up to 32 KiB -- the free-list/refill *mechanism* (no syscall on the fast path) is the real thing being proven, not class-table coverage, which is a straightforward later enlargement of the same table, not a different architecture | memory.md §6, link.py |
| 2026-12-18 | Checkpoint 7's raw page allocator is kept exactly as `Heap`'s own large-request fallback (memory.md §6 always said it would be one), reached via the same `__axp_heap_alloc`/`__axp_heap_free` symbols/calling-convention `alloc`/`free` already call -- no `sema.py`/`lower.py`/`ir.py`/`codegen.py`/`interp.py` change was needed anywhere for checkpoint 10 | link.py |
| 2026-12-18 | Every heap block (small or large) carries a 16-byte header right before the pointer handed back to AXP source, so `free` can tell small from large without guessing and without ever dereferencing memory that might already be `munmap`'d (`free` checks `__heap_table` by address value *before* reading any header, exactly reusing checkpoint 7's own never-dereference-the-freed-pointer property) | link.py |
| 2026-12-18 | Small heap blocks are never returned to the OS in this round (no `munmap`/`madvise(MADV_DONTNEED)` for an emptied 64 KiB chunk) -- an M12-era "transfer cache" concern per memory.md §6's own milestone split, not an oversight; a block's header is still overwritten with a `HEAP_FREED_MARK` sentinel on free, so double-free detection is real for small blocks too, independent of whether the memory is ever reclaimed | link.py |
| 2026-12-18 | A string literal's `str_addr` lowering reaches only `lower_expr`'s generic dispatch (enough for `syscall6` and similar call-argument sites) -- storing one into a `let`, comparing, or concatenating strings is still not lowered; a general `string`/`zstring` type with its own operations is `std.fmt`, M6+, per `_lower_print`'s own long-standing docstring | lower.py |
| 2026-12-18 | `openat`'s own "takes a literal without copying" check is hand-verified via `objdump`/a real run, not a `tests/run/` fixture -- the interpreter has no virtual filesystem to open a path against (M5's own `syscall6` simulation already drew this line at `write`/`close` only); `write` carries the exact same literal-address mechanism and *is* differential-tested | PLAN §7 Done-criteria, interp.py |
| 2026-12-18 | The real ~44-class size table (checkpoint 12) is a doubling-with-quarter-steps progression (8 to 32768, each power-of-two range split into 4 linearly-spaced classes) -- the standard jemalloc/mimalloc shape, chosen because checkpoint 10 already generated every other piece (classify chain, free-list array size, per-class branches) directly from `len(CLASS_SIZES)`, so no other code needed to change to adopt it | link.py |
| 2026-12-18 | `HEAP_CHUNK_SIZE` stays a fixed 64 KiB across every class rather than scaling up for the largest ones -- the top few classes only fit one block per refill (an `mmap` on nearly every allocation there), a known amortization gap, not a correctness one; real per-class segment sizing (mimalloc's own approach) is carried forward | link.py |
| 2026-12-18 | `madvise(MADV_HUGEPAGE)` (checkpoint 13) is the one piece of memory.md §5's "hugepage/prefault" buildable without a real, user-facing `Arena` type existing first -- `Arena.reserve($bytes, hugetlb: true)`/`prefault: true` are that type's own API surface, carried forward until the type itself exists | memory.md §5, link.py |
| 2026-12-19 | Checkpoint 14 scopes float values to "always a dedicated stack slot, never a persistently-allocated register" -- the same simplification M4's naive integer tier used before M5's real RegAlloc -- rather than adding a second (XMM) register class to `regalloc.py`/`liveness.py`/`parallel_copy.py`; this is what let the whole checkpoint land without touching any of those three files | codegen.py, codegen_ssa.py |
| 2026-12-19 | `xorps`/`xorpd`'s own memory-operand form is never used for float negation (checkpoint 14) -- it requires a 16-byte-*aligned* address, which an arbitrary `.rodata` offset is not guaranteed to be, and a real run (not encoding review) caught the `#GP`/`SIGSEGV` this causes; the mask is always loaded into a scratch XMM register via the alignment-free `movs_load` first, then XORed register-to-register | encode.py, codegen.py |
| 2026-12-19 | `uitofp`/`fptoui` (unsigned int <-> float conversions) are carried forward from checkpoint 14 -- x86-64 has no single-instruction unsigned form before AVX-512's `cvtusi2sd`, and the signed-comparison-and-branch software workaround is not worth building before `std.math`/anything else actually needs it | encode.py, codegen.py |
| 2026-12-19 | `std.math`'s own functions are sequenced by instruction-level risk, not spec order: `sqrt`/`abs`/`min`/`max`/`floor`/`ceil`/`round`/`trunc` (each one correctly-rounded x86 instruction, zero approximation risk) come before the genuinely transcendental functions (`exp`/`log`/`sin`/`cos`/`pow`/...), which need real SLEEF-style polynomial approximation work to meet PLAN §1.6's own ULP accuracy tiers and are a much larger, separate undertaking | PLAN §1.6, §10.C |
| 2026-12-19 | Checkpoint 15 scopes to exactly `sqrt`/`floor`/`ceil`/`abs`/`min`/`max` -- `sema.py`'s own pre-existing `_UNARY_SAME_TYPE_BUILTINS` set, unused until now -- rather than also adding `round`/`trunc`, which sema never anticipated; matching existing design intent over inventing additional builtins | sema.py, lower.py |
| 2026-12-19 | `sqrt`/`floor`/`ceil`/`abs`/`min`/`max` are exposed as bare prelude-style builtins, not `math.sqrt(...)` -- the same scoping choice M5's atomics already made, since resolving `path.segment(...)` against a real module namespace (rather than only a struct static/enum variant, the only two cases `_check_call`'s `PathExpr` handling covers today) does not exist in the frontend yet | lower.py |
| 2026-12-19 | Integer `abs`/`min`/`max` are carried forward from checkpoint 15 -- `sema.py`'s own type rule for these three builtins does not restrict the argument type to float, but this checkpoint's `lower.py` dispatch does (a lowering-stage restriction, not a type error), since an integer version needs real branch/`cmov` codegen, a genuinely separate feature from the float instructions this checkpoint adds | lower.py |
| 2026-12-19 | `@denormal(fast\|ieee)` (checkpoint 16) is scoped to a whole function, never a `{ }` block -- semantics.md §4's "or block" form needs a block to have a single well-defined entry/exit pair the way a function's own prologue/epilogue already does, which a bare block does not | semantics.md §4, lower.py |
| 2026-12-19 | `@denormal` is real on the SSA/RegAlloc tier only; the naive tier raises a clear `CodegenError` instead of silently miscompiling it -- confirmed, by reading `tools/run_tests.py`'s own stage implementations rather than assuming, that no automated stage ever builds with `--naive-regalloc` | codegen.py, tools/run_tests.py |
| 2026-12-19 | `get_mxcsr`/`set_mxcsr` always round-trip through a throwaway stack scratch slot rather than a value's own destination directly -- unlike a float value (always stack-resident by design, checkpoint 14), an ordinary `i32` GP value may be register-allocated with no stack slot at all for `stmxcsr` to target | codegen.py |
| 2026-12-19 | **Self-host pivot.** Decided with the project owner to stop pursuing the remaining letter of the M6 checklist (transcendental `std.math`, vDSO `clock_gettime`, `@denormal` block form, the formal benchmark) and instead prioritize what PLAN §7 actually requires for M9 (`axpc2 == axpc3`): a correct M5/M6 core plus the AXP-core frontend features `bootstrap/axpc0` does not lower yet -- struct methods, enum+`match`, interfaces, generics codegen, closures, slices -- and `using`/`errdefer`. vDSO's ELF/auxv symbol-resolution research (checkpoint-adjacent, done in `vdso_explore.py`/`vdso_explore2.py`/`vdso_resolve_ref.py`, scratchpad-only) is fully validated against a real kernel but the assembly was never started, and stays that way until self-host lands | PLAN §7, PROGRESS.md |
| 2026-12-19 | Struct methods (checkpoint 17) always pass `$self` by pointer (`*Struct`), never by value, regardless of `method.mutates_self` -- uniform with how an ordinary `*T` parameter already works for both reading and writing fields (`struct_ptr.axp`'s own pre-existing pattern), so no special-casing is needed for a mutating vs. a non-mutating method at the lowering stage | lower.py |
| 2026-12-19 | `errdefer` (checkpoint 18) is threaded through `_emit_cleanup` as a single `is_err_exit` boolean the caller passes in, not a second parallel cleanup stack -- every exit site already knew statically whether it was an error exit (`_classify_return_arm`'s own "ok"/"err" split, or `_lower_try`'s dedicated `err_block`), so no new bookkeeping was needed beyond passing that fact one level down | lower.py |
| 2026-12-19 | Fixing `_lower_try`'s missing-cleanup bug was done in the same checkpoint as `errdefer`, not split into its own, because the fix is one `_emit_cleanup` call reusing machinery `errdefer` itself needed anyway, and no fixture could have exercised the bug in isolation without first having `errdefer` (or a `defer`+`try` combination) to prove it with | lower.py, PROGRESS.md |
| 2026-12-19 | Checkpoint 19 scopes `match`/`is` (and enums generally) to a fieldless *integer* enum only -- the same risk-ordering `std.math` already used (simple, zero-ambiguity instructions before a genuinely larger piece) -- because a payload (tagged-union) enum needs real tag+payload construction and match-arm field binding, while an integer enum needs none of that at all: `layout.py`'s own `_enum_layout` already short-circuits it to a bare `repr_type`-sized value | layout.py, lower.py, PLAN §4.4b |
| 2026-12-19 | `ir_scalar_type` treating an integer enum as its own `repr_type`'s scalar IR type (checkpoint 19) was chosen over adding enum-specific branches throughout `lower.py` -- every existing scalar-typed code path (parameters, locals, `addr_taken`, comparisons) then handles an integer enum for free, with zero new dispatch needed anywhere outside the handful of genuinely new constructs (`EnumName.Variant` as a value, `match`, `is`) | lower.py |
| 2026-12-19 | `using` is confirmed *blocked on interface dispatch*, not just lower-priority -- memory.md §26 specs `Allocator`/`Arena` as real interfaces, so it cannot be attempted before checkpoint 17's own deferred "larger self-host-blocking item" (real interface dispatch) exists; the "Next steps" ordering was updated to put interfaces ahead of it for this reason, not just by the project owner's original list order | memory.md §26, PROGRESS.md |
| 2026-12-19 | **Correction, same day:** "interface dispatch" is not a separate mechanism to build at all -- syntax.md is explicit that "dispatch is static only ... no implicit vtable"; an interface is purely a generic bound, resolved entirely by monomorphization. Checkpoint 20 (generics in codegen) therefore *is* checkpoint 17's own deferred item, not a prerequisite for it; the originally-planned "interfaces" step was dropped from the order, not just reordered | syntax.md, lower.py, PROGRESS.md |
| 2026-12-19 | Generics-in-codegen (checkpoint 20) is scoped to free functions called via explicit `f<T>(...)` only -- no type-argument inference from call-site argument types (matching `sema.py`'s own `_check_generic_call`, which already requires the same), and no generic structs/methods -- because a generic function body needs zero AST-level changes once its parameters are substituted to concrete types (every expression inside it already works purely off concrete IR types, never a static type of its own), while a generic *struct* needs its own layout computed per instantiation, a materially different and larger problem | lower.py |
| 2026-12-19 | `using $alloc { }`'s real blocker turned out to be an unresolved spec ambiguity (how a runtime-swappable `*Allocator` field dispatches at all under "no implicit vtable"), not a missing-feature gap lower.py could close on its own -- flagged as an open question for the project owner rather than guessing at unspecified mechanics and baking a wrong design into the lowering code | PROGRESS.md's own "Open questions" |
| 2026-12-19 | Checkpoint 21 scopes arrays to `[N]T` only, deferring `[]T` -- a slice is a 16-byte `{ptr, len}` *value* (`layout.py`'s own spec), a materially different representation from a single contiguous object, not just a smaller version of the same feature; this is the same risk-ordering every checkpoint since 17 has used (ship the simpler, zero-ambiguity shape first) | layout.py, lower.py |
| 2026-12-19 | `gep`'s dynamic-offset operand (ir.md §5's own documented `gep base, index, scale, offset`) was completed rather than inventing a separate address-computation op for array indexing -- it was already specified, just never implemented since nothing needed a runtime offset before; `index * elem_size` is computed as an ordinary `i64` multiply first, so the completed op never needed a `scale` attribute of its own, only one more already-scaled operand | ir.md §5, lower.py, interp.py, codegen.py |
| 2026-12-19 | An array/slice bounds-checking op (`gep`'s dynamic form has none at all right now) is carried forward rather than added speculatively alongside indexing itself -- debug-mode bounds checks are a `std`-level policy decision (which checks run in which build mode, what a failure does) the same way `@error_of`'s error-set embedding is, not something to default-guess while just making indexing work at all | PROGRESS.md |
| 2026-12-19 | Checkpoint 22 (slices) needed almost no new lowering machinery because `_resolve_base`/`_resolve_index` already return the identical `(addr, t.Array)` shape for both a fixed array and a slice -- the slice carry-forward from checkpoint 21 turned out to be "one extra `load` for the data pointer," not a parallel implementation, confirming the "address-backed local, like a struct" design choice generalizes cleanly | lower.py |
| 2026-12-19 | A slice-typed function parameter/return is carried forward from checkpoint 22, not attempted alongside construction -- it needs the same "small aggregate, N eightbytes" ABI classification checkpoint 17's struct-by-value parameters already use, generalized to also recognize a slice's fixed 2-eightbyte shape, a distinct piece of work from "a slice exists as a local variable at all" | lower.py |
| 2026-12-19 | A payload enum variant's tag (checkpoint 23) is this file's own choice -- each variant's position in `enum.variants`, declaration order -- rather than adding a new field sema.py never populates. `EnumVariant.tag` ("assigned tag index for a payload enum") exists in types.py's own docstring but is never actually set anywhere in sema.py, confirmed by reading it, not assumed; the positional scheme is used consistently on both the construction side and the `match` side, so it never needs to be compared against anything sema.py produced | types.py, lower.py |
| 2026-12-19 | Generic structs were re-scoped behind payload enums (reordering the self-host pivot's own priority list) after discovering `sema.py`'s own `_resolve_type_path` ignores a generic struct's type arguments entirely (`Box<int32>` resolves to the bare generic `Box`) -- a materially bigger, riskier change than any checkpoint since 17, all of which only ever needed `lower.py` because `sema.py` had already fully type-checked the feature. Payload enums were confirmed sema-complete the same way (reading `_check_call`'s enum-constructor branch and `_check_pattern`'s `CtorPattern` handling) and taken first instead | sema.py, PROGRESS.md |
| 2026-12-19 | **A real, previously-unexercised native-codegen bug found while implementing payload enums, not introduced by them:** the generic `load`/`store` ops called `load_into` unconditionally with no float check, so a `float64` field's own construction crashed feeding a raw Python `float` into the integer-only `mov_imm64`. Fixed by splitting `load`/`store` on the value's own type in `codegen.py` (shared by both tiers), reusing the *already-generic* (despite its name) `movs_load_rbp`/`movs_store_rbp` ops with an arbitrary base register -- no new encoder function needed. Never caught before because every prior float value came straight from a parameter or an arithmetic result (checkpoint 14's own scope), never a generic memory load/store through an arbitrary address | codegen.py |
| 2026-12-19 | `sizeof`/`alignof`/`offsetof` (checkpoint 24) were picked over generic structs and closures specifically *because* both of those were just confirmed to need a real design pass (`sema.py` surgery; function values + indirect calls) -- this one is the opposite case, genuinely trivial once checked: `sema.py`'s own `_check_call` already states these are "usable anywhere, not only inside a `const`", so lowering them is reading an already-proven compile-time constant back out via `layout.py`, never new runtime behavior | sema.py, layout.py, lower.py |
| 2026-12-19 | Closures (non-capturing anonymous functions) are confirmed blocked on the same two missing pieces a function-pointer *value* would need regardless of where it came from -- `load_into` rejecting `ir.Global`, and `_emit_call` never consulting a runtime callee -- so this is really "first-class function values" as a prerequisite, not a closure-specific gap; fixing it would also unlock passing an ordinary named function by value, not just an anonymous one | lower.py, codegen.py |
| 2026-12-19 | Asked the project owner to choose between generic structs and closures (both needed a design pass, not a guess) rather than picking unilaterally, given both changes reach outside `lower.py` into shared infrastructure (`sema.py`'s type resolver; the ABI-level call mechanism) where a wrong guess has a wider blast radius than any checkpoint since 17. Generic structs was chosen | PROGRESS.md |
| 2026-12-19 | `program._struct_specializations` (checkpoint 25) is a cache shared by *reference* between `sema.py` (which builds it during type-checking) and `lower.py` (which only ever reads it) -- not two independent caches kept in sync, and not a `lower.py` reimplementation of `sema.py`'s own `_specialize_struct` -- because by the time `lower.py` runs, every generic-struct instantiation the program could possibly use has already been resolved and cached once during `sema.py`'s own pass 5, making a second build-and-cache in `lower.py` pure duplicated risk for no benefit | sema.py, lower.py |
| 2026-12-19 | `_specialize_struct` (checkpoint 25) substitutes only a generic struct's `fields`, leaving `concrete.methods` empty even when the generic template has some -- generic *methods* on a generic struct are carried forward as their own, separate piece, not attempted speculatively alongside the fields-only case this checkpoint's own fixture actually needed | sema.py |
| 2026-12-19 | `program._struct_specialization_origin` (checkpoint 26) is a new dict on `Program`, not a new field on `Struct` itself -- `Struct.__slots__` would need every other place that constructs a plain (non-generic) `Struct` to also supply it, for a lookup only `_specialize_struct`'s own callers (and this checkpoint's method fallback) ever need | sema.py |
| 2026-12-19 | `sema.py`'s own method-lookup fallback (`_substituted_struct_method`, checkpoint 26) was necessary, not optional, even though `lower.py` has its own parallel `_specialize_struct_method` -- without it, a generic method's *unsubstituted* `param.type` (a bare `TypeVar`) would drive argument type-checking and the call's own result type, silently producing the wrong type for perfectly valid code, not just a missing-method error | sema.py |
| 2026-12-19 | Asked the project owner directly before starting closures (checkpoint 27), rather than designing the ABI-level mechanism unilaterally -- function values and indirect calls are the one remaining self-host item that reaches outside `lower.py` into shared, harder-to-reverse infrastructure (the calling convention itself). Told to proceed (non-capturing, `call rax`/`lea [rip+disp32]`, mark `abi_frozen`), and to re-confirm (not re-guess) `?T`/`using { }`'s own status, and to not add `arr[a..b]` syntax beyond spec later | PROGRESS.md |
| 2026-12-19 | A named function's own address, and an `AnonFn` literal's own synthesized function, are both resolved through the *same* `"rip"` fixup kind `lea_rip` already used for `.rodata`/global-data references (checkpoint 27) -- extending `link.py`'s existing fixup resolution to also check `func_offset`, rather than inventing a separate fixup kind for "address of a function" specifically, since RIP-relative addressing works identically regardless of which `.text`-adjacent table the target symbol's address comes from | link.py |
| 2026-12-19 | The indirect-call callee address is round-tripped through a `push`/`pop` pair around `_load_args_into_regs` (checkpoint 27) rather than picked to survive in some register untouched by argument loading -- confirmed by reading both codegen tiers' `_load_args_into_regs` that neither ever touches `rsp` on its own, so the pair is provably safe and needs no register-allocation-aware reasoning about which register argument loading might clobber | codegen.py |
| 2026-12-19 | `abi_frozen` (checkpoint 27) is applied in one final pass over `mod.functions` at the end of `lower_module`, not as each address-taking reference is discovered mid-lowering -- the target function may not have its own `ir.Function` object built yet at that point (lowering order is `sorted()` by name, not by reference order), so collecting bare names into a pending set and resolving them against the finished module avoids a chicken-and-egg ordering bug entirely, rather than trying to lower functions in dependency order | lower.py |
| 2026-12-19 | **A real bug in `liveness.py`'s `_CALL_LIKE` set, found by a native-tier-only exit-code mismatch, not by inspection:** the new `"call.indirect"` op was missing from the set of ops that force a live-across value out of the caller-saved register pool, so the real SSA tier (never the naive tier, which never shares registers at all, and never the interpreter, which has no registers) left a value in a caller-saved register straight through an indirect call that then silently clobbered it. Caught specifically because this checkpoint's own fixture, like every one since 17, was cross-checked against both codegen tiers and the interpreter before being called done, not just one | liveness.py |
| 2026-12-19 | `using { }`'s open question (first raised at checkpoint 20) was re-confirmed, not re-derived from scratch, once closures made a third option available -- a hand-built struct-of-function-pointers "Allocator". Documented as a new fact alongside the existing two guesses rather than treated as a resolution, since memory.md still declares `Allocator`/`Arena` as real interfaces, not structs, making this option a spec deviation like the others | PROGRESS.md |
| 2026-12-19 | Checkpoint 19's own carry-forward note called the missing-integer-enum-value gap "auto-incrementing enum variants" -- an assumption, not a verified fact. Checked against syntax.md, types.md and PLAN.md before writing checkpoint 28's fix and found no auto-increment rule anywhere; diagnosing it as a clear error instead of guessing at unwritten behavior, consistent with the project owner's own "don't add syntax beyond spec" instruction for a different feature in this same session | sema.py, PROGRESS.md |
| 2026-12-19 | `sema.py`'s new `MISSING_ENUM_VALUE` diagnostic (E0441, checkpoint 28) fires during pass 2 ("Resolve"), where the enum's own variants are already being built, rather than being deferred to `lower.py` -- a program with this gap previously passed type-checking cleanly and only failed much later, at the lowering stage, with a more confusing error far from the actual mistake | sema.py |
| 2026-12-19 | `ctx.in_defer_depth` (checkpoint 29) is a counter, not a boolean -- `defer { defer { ... } }` is legal syntax even though it is unusual, and a counter correctly un-sets the "inside a defer" state only once every nesting level has exited, the same reasoning `ctx.loop_labels` already being a stack (not a single flag) reflects for `break`/`continue` | sema.py |
| 2026-12-19 | Checkpoint 29's own diagnostic was picked right after checkpoint 28 specifically because syntax.md §6.7 states the `try`-inside-`defer` rule unambiguously, unlike the enum auto-increment question checkpoint 28 just found was *not* actually specified anywhere -- the two carry-forwards look similar ("add a diagnostic for a carried-forward gap") but have an opposite epistemic status, worth telling apart rather than treating every "add a diagnostic" carry-forward the same way | PROGRESS.md |
| 2026-12-19 | Checkpoint 26's own "static generic method, explicit instantiation" carry-forward was re-examined against the grammar (`_parse_ident_primary`) before attempting an implementation, the same discipline checkpoint 28's auto-increment correction established -- `Box<int32>.make(5)` turned out not to be valid syntax at all (no grammar position for type arguments between path segments), so the real gap is type-argument inference, a separate and larger feature, not a quick carry-forward fix; corrected in PROGRESS.md rather than implemented on the wrong premise | PROGRESS.md |
| 2026-12-19 | Optional types (checkpoint 30) are scoped to exactly the null-niche case (`?*T`/`?function(...)`) -- the same risk-ordering every checkpoint since 17 has used, picking the shape abi.md already specs as needing *no* new representation at all (a plain "ptr", zero means null) over the general `{value, present}` tag+payload case `layout.py`'s own `_optional_layout` requires, a materially larger and separate piece | abi.md, layout.py, lower.py |
| 2026-12-19 | `??` (checkpoint 30) was implemented by reusing the existing `select` op unchanged, not a new op -- `$p ?? $fallback` is exactly `select($p != null, $p, $fallback)`, and `_lower_select` already builds that exact IR shape for the `select()` builtin, so there was nothing to add to `codegen.py`/`interp.py` at all for this piece | lower.py |
| 2026-12-19 | Dereferencing a `?*T` directly after a null check (without going through `??`/`?.` first) is confirmed impossible in this language today, not a gap checkpoint 30 introduced -- `sema.py`'s unary `*` operator requires exactly `t.Pointer`, never `t.Optional(t.Pointer)`, and there is no flow-sensitive null-narrowing analysis anywhere in `sema.py` to make an `if $p != null { *$p }` block treat `$p` as narrowed; `??`/`?.` remain the only two ways to ever reach the inner `*T` | sema.py |
| 2026-12-19 | **Decided with the project owner, alongside starting `compiler/`:** integer-enum variants auto-increment, C/Rust-style (checkpoint 31) -- resolving the open question checkpoint 28 raised rather than left it carried forward. `using { }` stays explicitly deferred for now: `compiler/` will pass `*Arena` explicitly instead, so the open design question about a runtime-swappable allocator does not need resolving before self-host work can start | sema.py, PROGRESS.md |
| 2026-12-19 | Checkpoint 28's own `MISSING_ENUM_VALUE` diagnostic (E0441) is retired outright, not reassigned to anything else, once auto-increment replaced it -- `tests/sema/type_errors.axp`'s own `BadCounter` case (added specifically to exercise that diagnostic) is removed rather than kept as dead weight, since a correctly auto-incrementing enum produces no diagnostic at all for that golden file to show | sema.py, tests/sema |
| 2026-12-19 | The remaining small carry-forwards (`?.`, literal/nested match sub-patterns, non-`VarRef` indirect-call receivers) are deliberately *not* being implemented speculatively -- the project owner's own direction is to fix each one only when `compiler/`'s actual source genuinely needs it, except debug-mode bounds checking, which may be worth doing earlier if testing the lexer/parser needs to catch a slice index-out-of-bounds | PROGRESS.md |

## Bugs found and fixed while writing M5 (kept here as a record, not in code comments, per RULE §9)
- **`regalloc.py`'s two register pools silently shared physical registers without the allocator knowing
  it.** `GENERAL_POOL` and `CALLEE_SAVED_POOL` both include `rbx`/`r12`/`r13` (a non-call-crossing value
  may use any of the 8 general registers, *including* the 3 callee-saved ones; a call-crossing value is
  restricted to just those 3) -- but the first implementation tracked two fully independent
  `active`/`free` lists, one per pool. Taking `r13` from the callee-saved pool's free list never removed
  it from the general pool's *separate* free list, so a second, unrelated value could be (and was) handed
  the exact same physical register while the first was still live. Caught immediately by
  `tests/run/recursion.axp` going from exit 55 to exit 2 the moment the real tier replaced M4's naive one
  as the default -- disassembly showed `fib`'s own parameter `$n` and an unrelated `icmp` result both
  landing in `r13` a few instructions apart, the second silently clobbering the first. Fixed by unifying
  both into a single active list and a single free-register concept, with eligibility (which pool an
  interval may draw from) checked per-interval at allocation time instead of via separate bookkeeping.
- **The parallel-copy cycle-break temporary and an ordinary spill-to-spill move's own relay register were
  the same physical register (`rax`).** A 2-cycle broken via `temp := old_a; a := old_b; b := temp` is
  correct in the abstract move list `parallel_copy.sequentialize` produces, but when the middle move
  (`a := old_b`) is itself a spill-to-spill transfer, `codegen_ssa.py`'s generic handling for that case
  *also* routed through `rax` as a transient relay -- silently overwriting the cycle's own saved value
  before the final move could read it back out. Invisible in the ordinary test suite (not enough register
  pressure for both cycle values to ever be spilled at once) and invisible even at moderate
  `--regalloc-limit` values (one of the two often still lands in a register, where the cycle resolves as
  a plain register move with no relay involved at all) -- only surfaced once the dedicated
  `regalloc_torture.axp` fixture's `swap_cycle` was stress-tested at `--regalloc-limit=1`, which forces
  *both* cycle values to spill simultaneously. This is precisely the class of silent, pressure-dependent
  bug the full-risk option was accepted knowing it would need dedicated stress testing to surface at all --
  found specifically *because* that stress stage was built, not because of any local reasoning catching it
  beforehand. Fixed by giving the cycle-break temporary (`COPY_SCRATCH = rax`) and the ordinary
  spill-to-spill relay (`SPILL_RELAY_SCRATCH = rcx`) two different, permanently-unallocated registers.
- **`verify.py` required every `call.err` target to have a non-empty `params` list, which is wrong**:
  once a `catch { ... }`'s result is genuinely unused (e.g. used only for its side effect, like an early
  `return`), DCE correctly removes the now-dead result param -- that isn't a verification failure, it's
  DCE doing its job. The real bug this masked was worse: removing `params[0]` in isolation would have
  shifted every *other* param at that target down by one index without `codegen.py`/`interp.py` knowing
  to stop treating the new index 0 as the implicit result. Fixed by having `dce.py`'s block-parameter
  pruning treat a `call.err` target's `params[0]` as always-live, so it is simply never removed (a small,
  deliberate loss of optimisation, not a correctness compromise) -- caught by `tests/run/error_union.axp`,
  specifically the one statement that discards a `catch`'s result.
- **`atomic_cas`'s native codegen loaded the address and the expected value into the same register
  (`rax`)**, with the second load silently clobbering the first -- `cmpxchg`'s comparison operand is
  architecturally `rax`/`eax`, which collided with using `rax` for the memory address too. Fixed by
  moving the address into `rdx` instead, leaving `rax` free for the value `cmpxchg` actually needs there.
  Caught before it ever ran, by re-deriving the x86 operand convention by hand while writing the
  `codegen.py` case -- a good reminder that "which register does this instruction's encoding hard-code"
  is exactly the kind of thing worth checking against the manual rather than assuming the calling
  convention's usual registers are free to reuse.
- A `$?`-reporting shell quirk already on record from M3 (this sandbox's WSL-through-git-Bash wrapper
  loses a command's real exit status across `;`/newline-separated commands in one `wsl.exe bash -lc`
  call) produced a *second* false alarm this round: both the interpreter and the native build of
  `error_union.axp`/a minimal catch-value reduction appeared to return 0 instead of the expected 5/17.
  Calling `driver.main([...])` directly in Python, and checking the native binary's exit status via
  `subprocess.run(...).returncode`, confirmed both were correct all along (5 and 17) -- the bug was
  purely in how this one shell reports `$?`, not in any AXP code. Recorded again here specifically so a
  future session does not re-lose time to the same artifact a third time.

## Bugs found and fixed while writing M4 (kept here as a record, not in code comments, per RULE §9)
- **Four real encoder bugs, every one caught by comparing against a real `objdump` disassembly, not by
  reasoning about the bit-twiddling harder:**
  - `alu_rr`'s 8-bit opcode selection special-cased `add`'s 8-bit opcode (`0x02`) as if it applied to
    every ALU op; `or`/`and`/`sub`/`xor`/`cmp` at 8-bit width silently encoded as the wrong instruction
    entirely. Fixed to the uniform rule each of these six opcode families actually follows (the 8-bit
    form is always exactly one less than the 32/64-bit form).
  - `shift()` hard-coded the ModRM `reg` (opcode-extension) field to `4` (`shl`) regardless of the
    requested op, so `shr`/`sar` both silently encoded as `shl`. Fixed to use the already-computed `ext`
    value instead of the leftover literal.
  - `movsxd` (`63 /r`) was routed through `_two_byte`, which unconditionally prepends `0x0F` -- so it
    encoded as `0F 63` (`packsswb`, a completely different, SSE-era instruction) instead of the correct
    one-byte opcode. Given its own dedicated encoder function instead.
  - `vaddsd`'s VEX.vvvv field (the second source register) was packed without the one's-complement
    inversion the VEX encoding requires, and a `RipMem` operand's disp32 patch offset was off by one
    byte (computed as if the ModRM byte were 2 bytes, not 1) -- harmless until something actually patched
    it, which `lea_rip` does for every `print`/`println` call, so this would have corrupted the loaded
    string address (and the byte after it) the first time anything used it.
- **`link.py` checked `"main" not in ir_module.functions`**, but `.functions` is a `list[Function]`, not
  a dict keyed by name -- this membership test could never be true (a string is never equal to a
  `Function` object), so a genuinely missing `main` would have produced a confusing downstream KeyError
  instead of the intended clear diagnostic. Fixed to `ir_module.function("main") is None`, using the
  lookup helper `ir.py` already provides.
- **`codegen.py` checked for the IR op name `"imul"`, but ir.md's own op table (and `lower.py`) call it
  `"mul"`** -- every multiplication in a real program hit "instruction 'mul' is not lowered", caught
  immediately by `tests/run/arithmetic.axp` and `struct_ptr.axp`, both of which multiply.
  Fixed the dispatch to match `mul` and translate it to the `imul` *encoding* internally (signed
  multiply's low bits are identical to unsigned, ir.md §2, so one encoding covers both).
- **Calls were emitted to the callee's bare IR name (e.g. `"fib"`) instead of its mangled symbol**, so
  every recursive/non-leaf call failed to link ("call to undefined function 'fib'") even though the
  function obviously existed, just under its real, mangled name. Fixed by threading the whole-module
  bare-name-to-mangled-name map into `codegen.py` so a `call` instruction's target is resolved through it
  before being handed to the linker.
- All eight found by actually building and running `tests/run/*.axp` as real native binaries (five by a
  failing build or a wrong exit code, four of those by cross-checking raw encoder output against
  `objdump`) -- concrete evidence for PLAN's own "so sánh với objdump/llvm-mc" verification strategy,
  the same way M1-M3's bugs were each caught by the real pipeline rather than by inspection.

## Bugs found and fixed while writing M3 (kept here as a record, not in code comments, per RULE §9)
- **The single worst bug of M3, found via `tests/run/loops.axp`:** `Builder._replace_param` (trivial-phi
  removal) rewrote a block's branch-argument lists by *rebinding* them (`instr.attrs["args"] = [...]` via
  a list comprehension) instead of mutating the existing list object in place. `self._edges` keeps the
  exact same list objects that each terminator's `attrs["args"]`/`attrs["t_args"]`/etc. hold, specifically
  so that a later `args.append(...)` (when some *other* variable's phi is resolved afterward) still lands
  in the instruction that actually gets printed/executed. Rebinding silently created a second, disconnected
  list: whichever variable's phi got resolved *before* a nested trivial-phi removal fired kept writing into
  the orphaned old list, while the real terminator kept its stale, shorter one -- the verifier caught this
  immediately as "N arguments passed, block expects N+1" once a `break` inside a `while` made a *different*,
  outer `for` loop's own block trivially collapse mid-construction. Fixed by mutating every list in place
  (`lst[i] = value` instead of list-comprehension rebinding) in `_replace_param`.
- **`Builder.finish_dangling` stamped `unreachable` into an `if`/loop merge block just because it had no
  instructions yet**, not because it had no predecessors -- which is true of *every* freshly created block,
  so it corrupted the ordinary case (an `if`'s merge block, meant to keep accumulating the statements that
  come after the `if`) rather than only the genuinely dead case (a `loop {}` nobody breaks out of). Fixed
  to check `self._edges.get(block, [])` (real incoming edges) instead of `block.terminator() is None`.
- **DCE's liveness walk crashed on `BlockParam`** (`AttributeError: 'BlockParam' object has no attribute
  'operands'`): the worklist mixed `Instr` and `BlockParam` objects, and `ir.all_operands()` assumes an
  `Instr`. Fixed by giving `BlockParam` its own liveness rule in the worklist (its value comes from the
  matching argument on every incoming edge, not from "operands" on the param itself), rather than only
  skipping it, which would have under-marked things live.
- **A 16-byte pointer encoding silently overran adjacent struct fields:** the interpreter's first
  `_store_ptr`/`_load_ptr` packed `(segment, offset)` as two 8-byte words (16 bytes total), but
  `layout.py`'s `PTR_SIZE` is 8 -- storing a pointer field would stomp whatever the layout engine placed
  right after it. Fixed to pack both into one 8-byte word (`segment << 32 | offset`), with segment ids
  starting at 1 so 0 is free to mean null.
- **`struct.fields` stores field names with the leading `$`** (copied straight from `ast.Field`), but
  `FieldExpr.name` never has one (syntax.md §12.1: no `$` after `.`) -- `lower.py`'s field lookup compared
  the two directly and could never match, so `$v.x` failed with "'Vec3' has no field 'x'" even though the
  field obviously existed. Fixed to strip the `$` before comparing, the same way `sema.py`'s own field
  lookup already does (`f.name[1:]`).
- **Integer op results were inconsistently signed vs. unsigned internally** (`add`/`sub`/`mul`/`neg` wrapped
  as signed, `and`/`or`/`xor`/`shl`/`not` wrapped as unsigned), so an `icmp.u*` comparison on a value that
  happened to come from an `add` would compare the wrong thing in Python (a negative int against a
  non-negative one) instead of comparing their bit patterns as unsigned. Settled on one canonical
  representation -- every integer value is stored as its raw unsigned bit pattern -- with `_as_signed()`
  reinterpreting on demand only where the operation is actually signed (ir.md §2: "signedness is carried by
  the operations, not the types").
- A short-circuit `and`/`or` lowering attempt that tried to pass values directly as branch arguments
  (`b.cbr(left, rhs_blk, [], merge, [left])`) never actually produced a block parameter -- `Builder` only
  creates those lazily through a *named variable* read while a block is unsealed, never from a bare value
  handed to `cbr`/`br`. Rewrote to write the short-circuit result into a hidden per-expression variable and
  read it back in `merge`, which is what actually triggers the phi machinery -- the same mechanism every
  other control-flow construct in `lower.py` already relies on.
- All six found via the real `tests/run/*.axp` fixtures (either the verifier rejecting the lowered IR, or
  an interpreter traceback, or a wrong exit code against the hand-computed expected value), plus one
  re-confirmed under `PYTHONHASHSEED=1,2,3`.

## Bugs found and fixed while writing M2 (kept here as a record, not in code comments, per RULE §9)
- **Real determinism bug:** `_free_var_refs` returned a raw Python `set` of captured variable names, iterated directly when reporting closure-capture diagnostics; under hash randomization the report order could differ across runs. Fixed by returning `sorted(found)`; verified by running the same fixture under `PYTHONHASHSEED=1,2,3` and diffing identical output.
- **`_check_assign_target` had a no-op `pass`** where pointer-vs-value mutability logic should have been, so `$p.x = 1` through a `let`-bound pointer was never validated and chained field assignment through a `let` struct value was never flagged. Rewrote using a diagnostic-free `_quiet_type_of()` helper that walks the access chain to tell whether any step crosses a pointer (always writable) from one that requires the root binding to be `var`.
- **Mutating-method-call-via-`let` was never enforced** despite the `mutates_self` fixpoint inference already existing. Added the actual check plus a `TypeVar`-bound-method dispatch fallback (`$s.area()` on a generic `T: Shape` parameter previously failed with "T has no method area" because `struct_of(TypeVar)` returns `None` and nothing fell back to the bound interface's methods).
- **Integer/float literals always typed as fixed `int64`/`float64`** instead of "untyped until used" (types.md §6), which was a false-positive type mismatch on almost every `return 0;` inside an `int32`-returning function. Fixed by threading an `expected` type through `_check_expr` and friends.
- **`Vec3.zero()` struct static-method calls and `Shape.Circle(2.0)` enum-variant construction both failed to parse as calls** ("not declared" / "not callable") because `_check_call` only special-cased 2-segment paths for enum variants, not struct statics, and had no `EnumName.Variant(args)` branch at all. Added both.
- **`sizeof`/`alignof`/`offsetof` only worked inside `const` declarations**, not as ordinary expressions inside function bodies. Added a static-global fallback for bare `$name` lookups and wired these three builtins into `_check_call` so they reuse `_const_eval`.
- **`offsetof(Header.len)`'s const-eval branch was dead code:** it assumed the argument parsed as a `FieldExpr`, but `Header.len` actually parses as a 2-segment `PathExpr`. Fixed the detection accordingly and removed the now-redundant duplicate helper.
- Several smaller dead-code cleanups in Sema (duplicated sub-expression checks in the `&` unary branch, a `pass` branch referencing a nonexistent method, a dead `if False else` ternary) that risked double-reported diagnostics or silently did nothing.

## Bugs found and fixed while writing M1 (kept here as a record, not in code comments, per RULE §9)
- **Missing `?` token:** the lexer had no token for a bare `?`, so `?T`/`?*T` optional types could never lex. Added `TokenKind.QUESTION`.
- **`for (;;)` habit was unreachable:** the C-style-for check ran before the `for` keyword itself was consumed, so it was comparing `KW_FOR` against `LPAREN` and could never trigger. Fixed the order.
- **asm `in` direction collided with the keyword `KW_IN`:** `in(reg) $ptr` failed to parse because `in` is a reserved word (`for ... in`), so the direction-word check (which only matched plain `IDENT`) never matched it. Found via the real `asm.md` spec example failing the `parse-examples` stage.
- **`try { ... }` recovery only skipped the opening `{`:** left the block's body and closing `}` in the token stream, which then got consumed as the *enclosing* block's closer -- corrupting everything parsed after it for the rest of the file. Fixed to skip the whole balanced `{ }` group.
- **`axp fmt` mis-indented any block nested inside an expression** (a `catch { }`, an anonymous function body, a `match` arm) whenever that expression was rendered through the `_expr_text` string-building helper, because that helper built its scratch buffer at indent 0 instead of the real current indent. Fixed by moving indent tracking onto the `Printer` itself (`p.indent`) instead of threading it as a parameter through dozens of functions, which removes the whole class of "forgot to pass the right value" bugs.
- **asm register names were double-quoted on reformat:** `out("eax")` stored the register as the raw string token text (quotes included), and the printer quoted it again. Fixed to store the decoded value.
- All five caught either by a local smoke test (first three) or by the real `parse-examples`/`fmt` stages running against the committed spec and test fixtures (last two) -- concrete evidence for why both exist.

## Open questions
- **AMX hardware for the M13 GEMM gate:** not available. AMX gates stay SKIPPED until one exists.
- **Registering the laptop as `bench-x86_64`:** needs WSL2 Ubuntu 22.04 installed (admin rights), Docker inside WSL, and the GitHub runner set up there. Due before M8.
- **clang 18 vs newer LLVM in rustc/zig:** the Ubuntu 24.04 clang is older than the LLVM inside Rust 1.100 and Zig 0.17. If this skews C results, switch to a pinned apt.llvm.org clang (recorded as a decision).
- **How is a runtime-swappable `*Allocator`/`*Arena` field dispatched at all, given "no implicit vtable"
  (2026-12-19, found during M6 checkpoint 20)?** syntax.md is explicit that interface dispatch is static
  only, resolved by monomorphization -- but memory.md §2's own `Context` example declares `$alloc:
  *Allocator;` as an ordinary struct field, and `using $alloc { }` (syntax.md §6.7) reads as swapping
  *which concrete allocator* is active at runtime, for code that was already compiled once. Those two
  specs do not obviously reconcile: a field whose static type is `*Allocator` has nothing to dispatch
  through without some vtable-like mechanism, implicit or not. Two guesses, neither attempted
  speculatively: (a) `Context` itself is meant to be generic (`Context<A: Allocator>`), and nothing is
  actually swapped at runtime, only selected at compile time per instantiation; or (b) `using temp
  $arena { }` (the one form PLAN §7 actually lists as needed for M9, not the general-allocator form)
  only ever needs to swap a bump-cursor *value* between pre-existing arena objects -- much like r14
  already works -- never a method call through the field itself, so it may not need this resolved at
  all for self-host specifically. Needs the project owner's call, not a guess baked into `lower.py`.
  **Re-confirmed, and one new fact added, 2026-12-19 during M6 checkpoint 27 (closures):** still
  unresolved, not a regression -- but checkpoint 27's own function values (`load_into`'s new
  `ir.Global` case, indirect calls) now make a third option *possible* that did not exist before today:
  (c) `Allocator`/`Arena` hand-built as an ordinary struct of function-pointer fields (a manual
  "vtable", no language magic, arguably still consistent with syntax.md's "no *implicit* vtable" since
  nothing about it is implicit). This is not a resolution, only a newly-available option -- memory.md
  §2 declares them as real `interface`s, not structs, so (c) would be a spec deviation, same objection
  (a) and (b) do not have. Still the project owner's call.
- ~~Should an integer-enum variant with no explicit `= N` auto-increment...?~~ **Resolved 2026-12-19,
  M6 checkpoint 31: yes, C/Rust-style.** The first omitted `= N` is `0`; each later omitted one
  continues from the previous variant's own value + 1 (explicit or not); an explicit `= N` resets the
  counter to `N + 1` for whatever comes after it. Decided with the project owner; `MISSING_ENUM_VALUE`
  (E0441, checkpoint 28's own diagnostic) is retired.
