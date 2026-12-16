# AXP — Working rules

These rules apply to every contributor, human or tool. They are binding. When a rule conflicts with convenience, the rule wins. When a rule must change, follow §8.

## 1. Sources of truth
| What | Where |
|---|---|
| Frozen design and milestones | [PLAN.md](PLAN.md) |
| Normative language/ABI spec (from M0 on) | `docs/spec/*.md` |
| Current status, next steps, decision log | [PROGRESS.md](PROGRESS.md) |
| Test and benchmark results | CI (GitHub Actions) — never a local run alone |

If `docs/spec/` and PLAN.md disagree, `docs/spec/` wins, and PLAN.md is fixed in the same change.

## 2. Language of the repository
- **Everything in the repository is written in English.** That covers code, comments, identifiers, docs, specs, test names, CI config, commit messages, PR titles and PR descriptions.
- Discussion outside the repository may use any language.

## 3. Commits and pull requests
- **No AI names or attribution anywhere** in commit messages, PR titles or PR descriptions. That means no `Co-Authored-By:` lines naming an AI, no "Generated with ...", no tool signatures. CI enforces this with `tools/check_commits.py`.
- **Commit messages** follow Conventional Commits: `<type>(<scope>): <summary>`.
  - **Types:** `feat`, `fix`, `spec`, `test`, `bench`, `ci`, `docs`, `refactor`, `perf`, `chore`.
  - **Scopes:** `lexer`, `parser`, `sema`, `layout`, `ir`, `x86_64`, `arm64`, `elf`, `runtime`, `std`, `tools`, `plan`.
  - The summary is imperative, ≤ 72 characters, with no trailing period.
- **One logical change per commit.** Never mix a spec change with an unrelated code change.
- **Branches:**
  - `main` is always green;
  - work happens on `m<N>/<topic>` branches (e.g. `m1/lexer`) and merges through a PR once CI is green.
- **Never commit secrets**, generated binaries (except `seed/axpc-seed` after M9), or `build/` output.

## 4. Architecture order
- **x86_64 first.** M0–M14 target x86_64 only.
- **arm64 is a separate track** (PLAN §13). It starts after x86_64 M9. Until ARM-0:
  - no arm64 code is written;
  - the arm64 CI job stays disabled.
- **Architecture-specific code** lives only under `target/<arch>/` and `runtime/<arch>/`.
- Frontend, Sema, layout, IR and IR passes must not import anything from `target/<arch>/`.

## 5. Code rules

### 5.1 `bootstrap/axpc0` (Python)
- Python 3.12, **standard library only**. No third-party packages, not even for tests (`unittest`, not `pytest`).
- **Determinism (PLAN §5):**
  - never iterate a `set`/`frozenset` where order can reach output;
  - use `dict` insertion order or `sorted(...)` with explicit keys;
  - no ordering by `id()`;
  - no timestamps in output;
  - always `sorted(os.listdir(...))`;
  - floats are stored as bit patterns.
- Every module has a docstring naming the PLAN/spec section it implements.
- No silent fallbacks. An unsupported construct raises a diagnostic with a code; it never crashes and never guesses.

### 5.2 `compiler/` (self-hosted AXP)
- AXP-core only (PLAN §5). CI enforces this with `axp check --core` once it exists (M9).

### 5.3 `runtime/`
- May use the runtime `asm` subset and `@naked` (PLAN §5).
- Never uses libc.

### 5.4 Syntax
- All AXP code, including examples in docs, uses the canonical syntax of PLAN §12.
- Wrong syntax appears only in the intentional fix-it tables (PLAN §12.7, §12.10) and in `tests/diag/`.

## 6. Tests
- **Every change ships with tests:** a golden test, a unit test, or a `tests/run/` program with expected output.
- **Test layers** (`tools/run_tests.py`): parse → diag → sema → layout → ir-interp → encode → native → repro.
  - Layers become active as their milestone lands.
  - Without Linux (e.g. Windows without WSL), the native stage is skipped with a warning, never silently.
- **Differential testing:** every `tests/run/` program must produce identical output under the IR interpreter and as a native binary.
- **Oracles:** `objdump`, `readelf` and `llvm-mc` are used only to check results. The compiler never shells out to them.
- **Golden files** are updated only when the behaviour change is intended. Explain why in the commit message.

## 7. Benchmarks
- Benchmarks run on CI:
  - on push to `main` and on manual dispatch;
  - on a self-hosted `bench-x86_64` runner once one exists, for absolute numbers.
- **Reporting:** every benchmark reports time, IPC, top-down metrics and **% of its ceiling** (PLAN §11.6).
- **Regression gate:**
  - a commit fails when a benchmark regresses by more than 2% **and** the regression reproduces (median of 5 runs);
  - noise from shared runners alone never fails the build.
- **Stop rule:** a kernel that meets its ceiling threshold is not optimised further. Work moves to the benchmark furthest from its ceiling.
- **Baselines:**
  - every benchmark has a C baseline built with `gcc -O3 -march=native`, a Rust baseline (`rustc -C opt-level=3 -C target-cpu=native`) and a Zig baseline (`zig -O ReleaseFast`, version pinned in `tools/install_zig.sh`) where they exist, plus a reference library where §10.H lists one;
  - function benchmarks (`bench/fn/`) **must** have AXP, C, Rust and Zig versions with matching checksums, following the fairness rules in `docs/spec/bench.md` §4.1.
- **Runners:** no paid cloud runners. Results from different CPU models are never compared.
- **Docker:** benchmarks run only through `tools/bench_docker.sh`, inside the pinned image with identical limits for every language (`docs/spec/bench.md` §10). Numbers measured outside the container are not reported as results.

## 8. Changing a frozen decision
Decisions in PLAN.md and `docs/spec/` are frozen once M0 is done. To change one:
1. Add an entry to the decision log in PROGRESS.md: date, decision, reason, sections affected.
2. Update `docs/spec/` and PLAN.md in the same commit (`spec(<scope>): ...`).
3. Update or add the tests that pin the old behaviour.

A frozen decision is never changed silently in code.

## 9. Progress tracking
- PROGRESS.md is updated in the same PR that changes milestone status.
- A milestone is **done** only when every "Done when" item in PLAN §7 is verified by CI.
- Open questions and blockers are listed in PROGRESS.md, not left in code comments.
