# Determinism

Status: **normative**, frozen at M0. This document derives from PLAN.md §5. It applies to `bootstrap/axpc0` and to the self-hosted compiler in `compiler/`.

**Requirement:** the same source tree, compiled with the same compiler binary and flags, produces byte-identical output on any machine. Self-hosting relies on this: `axpc2 == axpc3`.

## 1. Rules for compiler code
1. **No hash-order leaks:**
   - Never iterate a `set` or `frozenset` (Python), or an unordered hash container (AXP `std.collections`), where the order can reach output, symbol order, register allocation or diagnostics order.
   - Use insertion-ordered `dict`/`OrderedMap`, or sort with an explicit key.
2. **No identity ordering:** never sort or hash by `id()`, by object address or by pointer value.
3. **No environment leaks:**
   - no timestamps or random numbers;
   - no absolute host paths;
   - no user or host names;
   - no environment variables in the output.
4. **Sorted file system access:** always `sorted(os.listdir(...))` / a sorted directory walk.
5. **Exact floats:**
   - float constants are stored and compared as bit patterns (`struct.pack`), never through decimal strings;
   - constant folding uses exact IEEE operations on those bits (`semantics.md` §3).
6. **Bounded parallelism:** parallel compilation (if added) must merge results in a fixed order.
7. **Deterministic diagnostics:** errors are sorted by (file, line, column, code).

## 2. Checks
| Check | Where | Since |
|---|---|---|
| Lint for `for ... in set(...)` / `frozenset(...)` in `bootstrap/` | `tools/run_tests.py` stage `determinism` | M0 |
| Build every `tests/run` program with `PYTHONHASHSEED=1` and `=2`, and compare outputs byte for byte | CI job `repro-x86_64`, stage `repro` | M4 |
| `axpc2 == axpc3` (sha256) | CI self-host job | M9 |
| Build in two different directories and compare | CI self-host job | M9 |

## 3. Profiles
`.axprof` files (M11) use a canonical, sorted text form, so a profile-guided build is just as reproducible as a normal one.
