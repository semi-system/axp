# AXP Executable Format (ELF64)

Status: **normative**, frozen at M0. This document derives from PLAN.md §4.4 and §4.4b. The compiler writes the executable itself; no external linker is involved.

## 1. File kind
- **Type:** `ET_EXEC`, static, with no `PT_INTERP` and no dynamic section. The exception is M13 programs with `@gpu`, which need minimal dynamic linking.
- **Header fields:**
  - `e_machine`: `EM_X86_64` (62), or `EM_AARCH64` (183) on the arm64 track;
  - `EI_OSABI`: `ELFOSABI_NONE`;
  - `e_entry`: the address of `_start`.

## 2. Segments and sections
| Segment | Flags | Sections | Base |
|---|---|---|---|
| PT_LOAD #1 | R X | `.text`, `.text.cold`, `.altinstr_replacement` | `0x401000` |
| PT_LOAD #2 | R | `.rodata`, `.axp_init`, `.axp_fini`, `.altinstructions` | next 4 KiB boundary |
| PT_LOAD #3 | R W | `.data`, `.bss` (memsz > filesz) | next 4 KiB boundary |
| PT_NOTE | R | `.note.axp.abi` | inside PT_LOAD #2 |
| PT_GNU_STACK | R W (no X) | — | — |

- **Placement:** each section starts at an offset and address congruent modulo 4 KiB, so file offset ≡ virtual address (mod page size).
- **Non-loaded sections:** `.symtab`, `.strtab` and `.shstrtab` are present but not loaded. `.debug_line` is added in M14.

## 3. Address assignment and relocation
1. **Code** is emitted per function in deterministic order: hot functions first, then the rest in call-graph (C3) order once M10 lands, and before that in sorted mangled-name order.
2. **Branch relaxation:** every jump starts as `rel8` and grows to `rel32` when out of range, repeated to a fixpoint.
3. **Addresses** are assigned to every section (§2).
4. **Internal relocations** are applied only after step 3:
   | Kind | Formula |
   |---|---|
   | `call/jmp rel32` | `target − (insn_addr + insn_len)` |
   | `[rip + disp32]` | `target − (insn_addr + insn_len)` |
   | `imm64` absolute | `target` |
   | `.altinstructions` offsets | `target − field_addr` |
   | `.axp_init/.axp_fini` entries | absolute 8-byte function address |

   No relocation changes an instruction's size.

## 4. String literals and constants
- **Literals:** each string literal is stored once in `.rodata`, followed by one `0x00`, in first-occurrence order.
- **Symbols:** literals are named `__axp_str$<n>`, where `n` counts from 0 in that order.
- **Floats and vector constants** go to `.rodata`, aligned to their size and deduplicated by bit pattern.

## 5. `.note.axp.abi`
| Field | Value |
|---|---|
| namesz / name | 4 / `"AXP\0"` |
| type | 1 (`NT_AXP_ABI`) |
| desc | `uint16 major = 1, uint16 minor = 0, uint32 flags` (bit 0: CET enabled, bit 1: frame pointers) |

## 6. Symbols and mangling
- **Joining:** module, type and member names are joined with `__`. Examples: `app__main`, `std__mem__Arena__reserve`.
- **Aliases are normalised:** `int → int64`, `uint → uint64`, `float → float64`, `byte → uint8`.
- **Generic instances:** the name is followed by `$` and each type argument, written canonically:
  - `ptr(T)`, `slice(T)`, `arr(N,T)`, `vec(T,N)`, `mask(N)`, `opt(T)`, `res(T,E)`;
  - `fn(A,B:R)` for function pointers;
  - named types by their mangled name.

  Examples: `std__math__max$int64`, `std__mem__alloc_slice$app__Particle`.
- **Import aliases** (`use ... as`) never appear in symbols.
- **Reserved names:** `_start`, `__axp_cold_commit`, `__axp_alt$<fn>$<feature>`, `__axp_str$<n>`, `__axp_retpoline_<reg>`.
- **Uniqueness:** the compiler checks every symbol for uniqueness before writing. User identifiers cannot contain `__` (`syntax.md` §2.3).

## 7. Symbol table
- **Content:** every function (`STT_FUNC`, with size) and every global and literal (`STT_OBJECT`).
- **Binding:** local first (`STB_LOCAL`), then global (`_start` and `@used`/`@export_c` symbols).
- **Order:** within each binding group, symbols are sorted by address, then by name.
- **Who reads it:** `perf`, `gdb` and the runtime panic handler.

## 8. Determinism
Two builds of the same input produce byte-identical files (`determinism.md`). There are no timestamps, no build IDs derived from time or paths, and no absolute host paths in the output.
