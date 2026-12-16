# Benchmarking

Status: **normative**, frozen at M0. Benchmarks become runnable at M5. This document derives from PLAN.md §8, §10.H, §11.6 and RULE.md §7.

There are two kinds of benchmarks:
- **Program benchmarks** (`bench/<name>/`): whole workloads with a theoretical ceiling (§3).
- **Function benchmarks** (`bench/fn/<name>/`): one small function implemented identically in **AXP, C, Rust and Zig**, measured per call (§4).

## 1. Layout of a benchmark
```
bench/<name>/                 program benchmark
  main.axp                    AXP implementation
  baseline.c                  C baseline
  baseline.rs                 Rust baseline (optional for program benchmarks)
  baseline.zig                Zig baseline (optional for program benchmarks)
  bench.json                  metadata (below)
  input/                      optional generated inputs (never committed if > 1 MiB)

bench/fn/<name>/              function benchmark (all three implementations are required)
  main.axp  baseline.c  baseline.rs  baseline.zig  bench.json
```
`bench.json`:
```json
{
  "kind": "program",
  "class": "compute-vector",
  "ceiling": { "kind": "fma-peak", "lanes": 16 },
  "reference": "simdjson",
  "requires": ["avx512f"],
  "runs": 5,
  "args": ["--size", "1000000"]
}
```
- **`kind`** is `program` or `function`.
- **`class`** is one of the workload classes in §3; function benchmarks always use `function`.
- **`requires`** lists the CPU features without which the benchmark is SKIPPED (§5).

## 2. Measurement protocol
1. **Build** every implementation in release mode inside the benchmark container (§10), using the baseline flags below.
2. **Warm up** with one run before measuring.
3. **Measure** 5 runs. Report the **median** and min/max.
4. **Collect counters** with `perf stat -e cycles,instructions,branches,branch-misses,cache-misses --topdown` when the PMU is available. That gives time, IPC, top-down level 1 (retiring, frontend, backend, bad speculation) and miss rates. Without PMU access (shared runners, WSL2), only time is reported.
5. **Compute** the ceiling (§3) and report **% of ceiling**, plus the ratio against every baseline.

**Baseline flags**
| Baseline | Flags |
|---|---|
| `gcc-O3` | `gcc -O3 -march=native -fno-plt` |
| `clang-O3` | `clang -O3 -march=native` |
| `rustc-O3` | `rustc -C opt-level=3 -C target-cpu=native -C codegen-units=1 -C panic=abort -C lto=fat`, with no crates beyond `std` |
| `rustc-O3-unchecked` | same flags; the function-benchmark variant using `get_unchecked`/`unsafe` indexing (§4.1) |
| `zig-ReleaseFast` | `zig build-exe -O ReleaseFast -mcpu=native -fsingle-threaded`, Zig **0.17.1** pinned (`tools/install_zig.sh`), `std` only |
| `zig-ReleaseSafe` | same with `-O ReleaseSafe` (bounds and overflow checks on), function benchmarks only |
| `axp` | release mode with `--target-cpu=native` |

## 3. Workload classes and ceilings
| Class | Ceiling | Met when |
|---|---|---|
| compute-vector | `cores × GHz × FMA ports × lanes × 2` FLOP/s | ≥ 90% (1 core), ≥ 85% (all cores) |
| compute-scalar | Best hand-written C/Rust/Zig with `-O3 -march=native` / `ReleaseFast` | ≤ 1.0× its time |
| function | Fastest of the C, Rust and Zig implementations of the same function (§4) | ≤ 1.0× its time per call |
| memory-bandwidth | STREAM triad measured on the same machine | ≥ 90% |
| memory-latency | `accesses × DRAM latency / MLP` of the hand-written version | Matches C; MLP ≥ reference |
| branch | Bad speculation of the best branch-free version | Bad speculation < 5% |
| frontend | uop-cache / DSB hit rate | Frontend bound < 10% |
| io | `fio` on the same device | ≥ 95% |
| multicore | Linear scaling up to physical cores | Efficiency ≥ 90% |
| real-code | Best library (`reference` field) | Within 5% |

**Stop rule:** once a benchmark meets its threshold, stop optimising it. The next work item is the benchmark furthest from its ceiling.

## 4. Function benchmarks: AXP vs C vs Rust vs Zig
**Purpose:** compare code generation for a single function, with no library or runtime differences.

### 4.1 Fairness rules
1. **Same algorithm, same data types, same loop structure** in all three languages. Idiomatic syntax is fine; the algorithm must not differ.
2. **No hand-written SIMD** (intrinsics or `vec<>`) unless all three implementations use the equivalent intrinsics, and the benchmark is then named `<name>-simd`. Plain versions measure what each compiler does on its own.
3. **No unchecked shortcuts in only one language.**
   - Rust uses safe indexing (bounds checks), and Zig `ReleaseSafe` keeps safety checks. The AXP release build (no bounds checks) is compared against both checked and unchecked variants: Rust safe vs `get_unchecked`, and Zig `ReleaseSafe` vs `ReleaseFast`.
   - The report shows every ratio, and the gate uses the fastest variant of each language.
4. **Identical input, generated deterministically:** a fixed seed and a fixed xorshift64 generator, implemented identically in each harness.
5. **Same result:** each implementation prints a checksum, and the three checksums must match, otherwise the benchmark fails.
6. **Dead-code elimination is prevented** in the same way everywhere:
   - Rust: `std::hint::black_box`;
   - Zig: `std.mem.doNotOptimizeAway`;
   - C: an empty `asm volatile("" : : "r"(x) : "memory")`;
   - AXP: `bench.black_box($x)` (`std.bench`, an `asm` barrier).
7. **Same allocation pattern:** inputs are allocated once, outside the timed loop.

### 4.2 Harness
- **Timed loop:** each implementation exposes `run($iters)`, which calls the function under test `iters` times over the input.
- **Timing:** `clock_gettime(CLOCK_MONOTONIC)` (vDSO) around the loop.
- **Iteration count:** chosen by `tools/bench.py` so that one run lasts ≥ 200 ms.
- **Result:** **ns per call** and **cycles per call** (when `cycles` is available).

### 4.3 Initial function set
| Name | Function | Stresses |
|---|---|---|
| `sum-i64` | sum of a 4 KiB `[]int64` | loop vectorization, reductions |
| `dot-f32` | dot product of two `[]float32` (strict IEEE; `-fast` variant with `@fast_math`/`-ffast-math`/`fadd_fast`) | FP reductions, FMA |
| `saxpy-f32` | `y = a*x + y` | vectorization, noalias |
| `memchr` | first index of a byte in 64 KiB | SIMD search idiom |
| `strlen-z` | length of a NUL-terminated string | idiom recognition |
| `utf8-validate` | validate 64 KiB of UTF-8 | branches, table lookups |
| `parse-u64` | decimal string → `uint64`, 1000 numbers | scalar latency, overflow checks |
| `fnv1a-64` | FNV-1a hash of 1 KiB | wrapping arithmetic (`*%`) |
| `crc32c` | CRC32C of 64 KiB (scalar table and `crc32` instruction variants) | intrinsics, `@cpu_dispatch` |
| `popcount-array` | total popcount over 64 KiB | `popcnt`, vectorized popcount |
| `binary-search` | 1M lookups in a sorted `[]int32` | branch vs branchless (`select`) |
| `insertion-sort-32` | sort 32 `int32` | small loops, register allocation |
| `matmul-4x4-f32` | 4×4 matrix multiply | SLP vectorization, register pressure |
| `fib-rec` | recursive fibonacci(30) | call overhead, prologue/epilogue |
| `tail-dispatch` | 1M-step bytecode dispatch | `become` vs C (`musttail` in clang), Rust and Zig (`@call(.always_tail, ...)`) |
| `error-path` | function returning `T\|E`, 1% errors | CF error-union ABI vs Rust `Result<T,E>`, Zig error unions and C error codes |
| `arena-alloc` | 1M small allocations from an arena / temp | `r14` fast path vs a bumpalo-style Rust allocator (std only), Zig `std.heap.ArenaAllocator` and a C bump allocator |

### 4.4 Gates
| Milestone | Function-benchmark gate (median of the per-function ratios; no single function > 1.5×) |
|---|---|
| M5 | runs and checksums match (no performance gate) |
| M7 | ≤ 1.3× the fastest of C, Rust and Zig |
| M10b | ≤ 1.0× the fastest of C, Rust and Zig |

## 5. Benchmark list (program benchmarks)
| Class | Benchmarks |
|---|---|
| compute-scalar | nbody, spectral-norm, fannkuch, binary-trees (arena), self-hosted compiler build time |
| compute-vector | saxpy, dot, 2D stencil, mandelbrot, softmax (`math.fast.exp`) |
| vector math | `exp/log/pow/sin/tanh` throughput over 1M values, both tiers, with ULP error (vs SLEEF, glibc libmvec) |
| memory-bandwidth | STREAM copy/triad, memcpy-nt |
| memory-latency | GUPS, pointer chasing |
| multicore | parallel sort, parallel stencil, histogram |
| allocator contention | N threads × alloc/free mixes (16 B – 4 KiB), producer/consumer cross-thread free, larson-style (vs mimalloc, jemalloc) |
| accelerators | GEMM fp32/bf16 (AMX), AES-GCM, SHA-256 (vs OpenBLAS/oneDNN, OpenSSL) |
| io | sequential and random reads through io_uring (vs fio) |
| real-code | json-parse (simdjson), regex with compile-time DFA (RE2/Hyperscan), interpreter loop via `become` (Lua 5.4, LuaJIT `-joff`), swiss hashmap (abseil), sort (pdqsort/vqsort) |

## 6. Runners
No paid cloud runners are used. Benchmarks run on two kinds of machines:

| Runner | Use | Numbers |
|---|---|---|
| GitHub-hosted `ubuntu-24.04` (in Docker, §10) | Regression gate on every push to `main` | **Relative only.** %-of-peak gates are SKIPPED. The CPU model varies between runs (often without AVX-512) |
| Self-hosted `bench-x86_64` (in Docker, §10) | %-of-peak gates and AVX-512 benchmarks | Authoritative for that machine |

**`bench-x86_64` is the maintainer's own machine, registered as a free self-hosted runner:**
- **Hardware:** Intel Core i5-11400H (Tiger Lake-H). It has AVX-512 (F, BW, VL, DQ, CD, VNNI, VBMI, VBMI2, BITALG, VPOPCNTDQ, VP2INTERSECT, IFMA) and no AMX. The closest machine model is `icelake`.
- **Registration:** a GitHub Actions runner in WSL2 Ubuntu 22.04, labels `[self-hosted, bench-x86_64]`, with `AXP_BENCH_RUNNER=bench-x86_64` set. The CI job `bench-dedicated` stays disabled until the runner is registered.
- **Limitations, recorded in every report:**
  - it is a laptop, so frequency depends on power and thermals (run benchmarks on AC power with the performance power plan);
  - WSL2 gives no or limited PMU access, so top-down metrics may be missing and only time and ratios are reported;
  - `isolcpus` and fixed frequency are not available.

  Its numbers are authoritative *relative to the baselines measured on the same machine in the same run*. Absolute %-of-peak figures carry a "laptop" flag.
- **AMX gates (M13)** stay SKIPPED until an AMX machine is available. That is an open item in PROGRESS.md.

**Feature detection:** `tools/cpu_probe.py` runs in every job. A benchmark whose `requires` lists a feature the runner lacks is **SKIPPED**, never failed and never faked.

## 7. Regression gate
- **When a commit fails:** a benchmark's median regresses by more than 2% versus the last `main` result on the same runner **and** the regression reproduces on a second 5-run sample.
- Noise alone never fails a build.
- Results from different CPU models are never compared with each other.

## 8. Report format (`build/bench/report.json`)
```json
{
  "machine": { "system": "Linux", "arch": "x86_64", "cpu": "...", "runner": "shared",
               "features_known": true, "features": ["avx2", "avx512f"],
               "groups": { "amx": false, "x86-64-v3": true, "x86-64-v4": true } },
  "authoritative": false,
  "runs_per_benchmark": 5,
  "baselines": ["gcc-O3", "clang-O3", "rustc-O3", "zig-ReleaseFast"],
  "results": [
    {
      "name": "fn/dot-f32", "class": "function", "status": "ok",
      "median_ns": 0, "min_ns": 0, "max_ns": 0, "ns_per_call": 0.0, "cycles_per_call": null,
      "ipc": null, "topdown": null,
      "checksum_match": true,
      "baseline_ratio": { "gcc-O3": 0.0, "clang-O3": 0.0, "rustc-O3": 0.0, "rustc-O3-unchecked": 0.0,
                          "zig-ReleaseFast": 0.0, "zig-ReleaseSafe": 0.0 },
      "peak_gate": "skipped (shared runner: relative numbers only)"
    }
  ]
}
```
`status` is one of `ok`, `regressed`, `checksum-mismatch`, `skipped (<reason>)`, `pending (<reason>)`.

## 9. Reading results in GitHub Actions
- **Where the report appears:** the CI step after the benchmarks appends `build/bench/report.md` to `$GITHUB_STEP_SUMMARY` (outside Docker, `tools/bench.py --summary` does the same), so it renders on the **Summary** tab of the workflow run. No artifact download is needed.
- **What it contains:**
  1. **Header:** runner, CPU model, AVX-512/AMX availability, and whether the numbers are authoritative (dedicated runner) or relative only.
  2. **Toolchains:** the exact versions of gcc, clang, rustc and zig. A missing toolchain is shown in bold.
  3. **Function benchmarks:** one row per function, with ns per call for AXP and every baseline variant (C gcc/clang, Rust safe/unchecked, Zig ReleaseFast/ReleaseSafe), the ratio **AXP / best**, and the status.
  4. **Program benchmarks:** class, AXP time, ratio to the best baseline, % of ceiling, status.
  5. **Summary:** counts per status, plus the gate rules.
- **Copies:** the same Markdown is written to `build/bench/report.md` and uploaded with `report.json` as the run artifact.

## 10. Docker: identical resources for every language
All benchmarks run **inside one pinned Docker image** (`docker/bench.Dockerfile`), started by `tools/bench_docker.sh`. AXP, C, Rust and Zig are built and measured in the same container, with the same limits and libraries.

| Pinned item | Value |
|---|---|
| Base image | `ubuntu:24.04` by digest |
| C | gcc 14, clang 18 (Ubuntu 24.04 packages; exact versions printed in every report) |
| Rust | 1.100.1 standalone release, SHA-256 verified, `std` only |
| Zig | 0.17.1, SHA-256 verified (`tools/install_zig.sh`) |
| Python | 3.12 (drivers only) |

**Container limits** (the same for every language in a run):

| Limit | Default | Why |
|---|---|---|
| `--cpuset-cpus` | `1` (one dedicated core) | Pins every implementation to the same core. A CFS quota (`--cpus`) is **not** used, because quota throttling adds noise |
| `--memory` = `--memory-swap` | `4g` (8g on `bench-x86_64`) | Same memory cap, swap disabled |
| `--pids-limit` | `256` | Bounds a broken harness |
| `--network` | `none` | No network during measurement |
| `--read-only` + `tmpfs /tmp` | — | Immutable image; scratch space in RAM |
| `--cap-add PERFMON` | — | Hardware counters when the host allows them |

**Inside the container:**
- every implementation is started with `taskset` on the same CPU of the cpuset, one after another, never in parallel;
- inputs are generated once per run and shared.

**Multicore benchmarks** override `AXP_BENCH_CPUSET` with a multi-core set, and the report records it.

**What Docker does and does not equalise:** containers equalise the toolchains, the libraries, the visible CPUs, memory and isolation from other processes. They do **not** change CPU frequency or microarchitecture. That is why results from different machines are still never compared (§7), and why the report header always shows the CPU model together with the container limits.

**Local runs:** `sh tools/bench_docker.sh` works anywhere Docker runs, including WSL2 on the `bench-x86_64` laptop. Docker must be installed inside WSL.
