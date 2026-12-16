# AXP — Progress

Last updated: 2026-12-16

## Current status
- **Active milestone:** M0 — freeze the spec and set up the repository.
- **Target:** x86_64. The arm64 track is not started; it waits for x86_64 M9.

## x86_64 milestones
| M | Scope (see PLAN §7) | Status |
|---|---|---|
| M0 | Spec split into `docs/spec/*`, machine-model schema, prelude, repo skeleton, CI | In progress |
| M1 | Lexer, parser (§12 syntax), AST, diagnostics with fix-its, `axp fmt` | Not started |
| M2 | Sema (6 passes), layout, const-eval, `let/var`, interfaces | Not started |
| M3 | AXP-IR, Braun SSA, verifier, interpreter | Not started |
| M4 | x86_64 encoder (base + SSE2 + VEX), relaxation, relocation, ELF writer | Not started |
| M5 | ISel, two-address, linear scan, frame, AXP-ABI, atomics | Not started |
| M6 | Runtime + core std, vDSO, debug allocator | Not started |
| M7 | Core optimizer | Not started |
| M8 | SIMD, EVEX, `.altinstructions`, `@cpu_dispatch` | Not started |
| M9 | Self-host (`axpc2 == axpc3`) | Not started |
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

## M0 checklist
- [x] PLAN.md, RULE.md, PROGRESS.md committed
- [x] CI workflow: x86_64 test job, repro job, commit-message check, benchmark job (placeholder), arm64 job disabled
- [x] `tools/run_tests.py`, `tools/bench.py`, `tools/check_commits.py` skeletons
- [x] `docs/spec/syntax.md` (lexical grammar, EBNF, precedence, patterns, diagnostics)
- [x] The rest of `docs/spec/`: types, semantics, memory, layout, abi, ir, elf, altinstr, determinism, asm, aliasing, attributes, mitigations, bench, machine-model, prelude
- [x] `bootstrap/axpc0/target/x86_64/machine/schema.json` + skeleton files for skylake, icelake, sapphirerapids, zen3, zen4, zen5 (validated by the `machine-model` stage)
- [x] Spec-example extraction into `build/spec_examples/` at test time (`spec-examples` stage). Parsing them is enabled at M1
- [ ] CI green on `main` with all M0 stages
- [ ] User review of `docs/spec/`. **M0 is declared done only after this review.**

## Next steps
1. User reviews `docs/spec/*`. Any change goes through RULE §8.
2. After approval, start M1 (lexer, parser, diagnostics, `axp fmt`) on branch `m1/lexer`. **Do not start before approval.**

## Environment notes
- **Development machine:** Windows 10 IoT Enterprise LTSC 2021, with no Python and no WSL distribution yet.
- **Local Linux:** WSL2 Ubuntu 22.04 with a 50 GB virtual-disk limit. Requested; installation needs administrator rights. `%USERPROFILE%\.wslconfig` already sets `defaultVhdSize=50GB`.
- **CI** is the source of truth for tests and benchmarks.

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

## Open questions
- **AMX hardware for the M13 GEMM gate:** not available. AMX gates stay SKIPPED until one exists.
- **Registering the laptop as `bench-x86_64`:** needs WSL2 Ubuntu 22.04 installed (admin rights), Docker inside WSL, and the GitHub runner set up there. Due before M8.
- **clang 18 vs newer LLVM in rustc/zig:** the Ubuntu 24.04 clang is older than the LLVM inside Rust 1.100 and Zig 0.17. If this skews C results, switch to a pinned apt.llvm.org clang (recorded as a decision).
