# Benchmarking

Status: **normative**, frozen at M0. Benchmarks become runnable at M5. This document derives from PLAN.md §8, §10.H, §11.6 and RULE.md §7.

## 1. Layout of a benchmark
```
bench/<name>/
  main.axp        AXP implementation
  baseline.c      C baseline (gcc and clang, -O3 -march=native)
  bench.json      metadata (below)
  input/          optional generated or fetched inputs (never committed if > 1 MiB)
```
`bench.json`:
```json
{
  "class": "compute-vector",
  "ceiling": { "kind": "fma-peak", "lanes": 16 },
  "reference": "simdjson",
  "runs": 5,
  "args": ["--size", "1000000"]
}
```
`class` is one of the workload classes in §3.

## 2. Measurement protocol
1. **Build:** the AXP benchmark and the C baselines are built in release mode.
2. **Warm-up:** one run before measuring.
3. **Runs:** 5 measured runs; report the **median** and min/max.
4. **Collection:** `perf stat -e cycles,instructions,branches,branch-misses,cache-misses --topdown`, which yields time, IPC, top-down level-1 metrics (retiring, frontend bound, backend bound, bad speculation) and miss rates.
5. **Ceiling:** compute the class ceiling (§3) and report **% of ceiling**.

## 3. Workload classes and ceilings
| Class | Ceiling | Met when |
|---|---|---|
| compute-vector | `cores × GHz × FMA ports × lanes × 2` FLOP/s | ≥ 90% (1 core), ≥ 85% (all cores) |
| compute-scalar | Best hand-written C with `gcc/clang -O3 -march=native` | ≤ 1.0× its time |
| memory-bandwidth | STREAM triad measured on the same machine | ≥ 90% |
| memory-latency | `accesses × DRAM latency / MLP` of the hand-written version | Matches C; MLP ≥ reference |
| branch | Bad speculation of the best branch-free version | Bad speculation < 5% |
| frontend | uop-cache / DSB hit rate | Frontend bound < 10% |
| io | `fio` on the same device | ≥ 95% |
| multicore | Linear scaling up to physical cores | Efficiency ≥ 90% |
| real-code | Best library (`reference` field) | Within 5% |

**Stop rule:** once a benchmark meets its threshold, stop optimising it. The next work item is the benchmark furthest from its ceiling.

## 4. Benchmark list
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

## 5. Runners
| Runner | Use | Numbers |
|---|---|---|
| GitHub-hosted `ubuntu-24.04` | Regression gate on every push to `main` | **Relative only.** %-of-peak gates are SKIPPED |
| Self-hosted `bench-x86_64` | Absolute %-of-peak gates | Authoritative |

**`bench-x86_64` requirements:**
- **CPU:** AVX-512, Sapphire Rapids or newer (AMX is required by M13; Zen 4/5 is acceptable before M13).
- **OS setup:**
  - `performance` governor, turbo and deep C-states off;
  - SMT off for single-thread benchmarks;
  - `isolcpus`/`nohz_full` on the measurement cores;
  - no other jobs on the machine.
- **Recording:** every report includes the CPU model, microcode, kernel, fixed frequency, RAM configuration and the detected `cpuid` features.
- **Deadline:** online before M8 starts.

**Feature detection:** a benchmark whose gate needs a feature the runner lacks (AVX-512, AMX) is **SKIPPED**, never failed and never faked.

## 6. Regression gate
- **When a commit fails:** a benchmark's median regresses by more than 2% versus the last `main` result **and** the regression reproduces on a second 5-run sample.
- Noise alone never fails a build.

## 7. Report format (`build/bench/report.json`)
```json
{
  "machine": { "system": "Linux", "arch": "x86_64", "cpu": "...", "features": ["avx2", "avx512f"] },
  "runs_per_benchmark": 5,
  "baselines": ["gcc-O3", "clang-O3"],
  "results": [
    {
      "name": "saxpy", "class": "compute-vector", "status": "ok",
      "median_ns": 0, "min_ns": 0, "max_ns": 0, "ipc": 0.0,
      "topdown": { "retiring": 0.0, "frontend": 0.0, "backend": 0.0, "bad_spec": 0.0 },
      "ceiling_pct": 0.0, "baseline_ratio": { "gcc-O3": 0.0 }
    }
  ]
}
```
`status` is one of `ok`, `regressed`, `skipped (<reason>)`, `pending (<reason>)`.
