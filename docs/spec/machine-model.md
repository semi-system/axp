# Machine Model

Status: **normative** schema, frozen at M0. The data is filled in at M10b. This document derives from PLAN.md §6 and §10.D.

## 1. Purpose
The machine model drives:
- instruction selection costs;
- scheduling;
- vectorization cost models;
- unroll factors;
- peephole choices (macro-fusion, zero idioms, false-dependency breaking);
- alignment.

There is one file per target microarchitecture.

## 2. Files
```
bootstrap/axpc0/target/x86_64/machine/
  schema.json            JSON Schema (draft 2020-12) for the files below
  skylake.json  icelake.json  sapphirerapids.json  zen3.json  zen4.json  zen5.json
```
- **`--target-cpu=<name>`** selects a file. `native` maps the running CPU to the closest file via `cpuid`, and the generic `x86-64-v3` model is used when nothing matches.
- **Data source:** imported from uops.info (measured latencies, throughputs and port usage) by a deterministic import tool, added in M10b. Hand edits are allowed only with a comment citing a measurement.

## 3. Per-target fields
| Field | Type | Meaning |
|---|---|---|
| `name` | string | e.g. `"zen4"` |
| `vendor` | `"intel"` \| `"amd"` | |
| `features` | string[] | ISA features assumed present |
| `decode_width` | int | Instructions decoded per cycle |
| `issue_width` | int | uops renamed/issued per cycle |
| `rob_size` | int | Reorder-buffer entries |
| `ports` | string[] | Execution port names, e.g. `["p0","p1","p5","p6"]` |
| `l1d`, `l2`, `l3` | `{size, latency, line}` | Bytes, cycles, line bytes |
| `uop_cache_size` | int \| null | DSB/op-cache uops |
| `branch_mispredict_penalty` | int | Cycles |
| `avx512_downclock` | `"none"` \| `"light"` \| `"heavy"` | Whether 512-bit code lowers the frequency |
| `jcc_erratum` | bool | Needs JCC-erratum padding (Skylake family) |
| `fusion` | `{macro: bool, cmp_jcc: bool, test_jcc: bool}` | Fusion capabilities |

## 4. Per-instruction-form fields
| Field | Type | Meaning |
|---|---|---|
| `mnemonic` | string | e.g. `"vfmadd231ps"` |
| `operands` | string | Operand form, e.g. `"ymm, ymm, m256"` |
| `uops` | int | Fused-domain uops |
| `ports` | string | Port usage, e.g. `"1*p01+1*p23"` |
| `latency` | number \| null | Cycles, result-ready latency |
| `recip_throughput` | number \| null | Cycles per instruction at steady state |
| `macro_fusible` | bool | Can fuse with a following `jcc` |
| `zero_idiom` | bool | Recognised dependency-breaking idiom (e.g. `xor r,r`) |
| `false_dep` | bool | Has a false output dependency (e.g. `popcnt`, `cvtsi2sd`) |

## 5. Calibration (M10b)
- **Corpus:** 20 benchmark kernels, run on `bench-x86_64`.
- **Check:** for each kernel, the cycle count predicted by the model is compared with the measured count (`perf stat`).
- **Gate:** every kernel within ±15%.
- **On failure:** discrepancies are fixed in the model data, not by special-casing passes.

## 6. M0 skeleton
At M0, every target file exists with:
- all per-target fields present (unknown values `null`);
- an empty `instructions` list.

`tools/run_tests.py` validates every file against `schema.json` with a minimal built-in validator (standard library only).
