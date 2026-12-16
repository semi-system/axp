# Inline Assembly

Status: **normative**, frozen at M0. Parsing lands in M1–M2, IR in M3, lowering in M5 (the runtime subset), and the full form by M8. This document derives from PLAN.md §11.1.

## 1. Form
```axp
var $hi: uint32 = 0;
let $lo = asm("rdtscp", out("eax") uint32, out("edx") $hi, clobber("ecx"), options(nomem, nostack));
asm("lock xadd [{p}], {v}", p: in(reg) $ptr, v: inout(reg) $delta);
asm("vpdpbusd {acc}, {a}, {b}", acc: inout(zmm) $acc, a: in(zmm) $x, b: in(zmm) $y,
    options(pure, nomem, preserves_flags));
```
- **Template:**
  - the first argument is a string literal in **Intel syntax**, with lines separated by `\n` or `;`;
  - `{name}` and `{0}` refer to operands;
  - `{name:e}` selects the 32-bit name of a register operand, `{name:x}` the xmm name of a vector operand.
- **Value:** an `asm` expression yields the value of its single unnamed `out` operand whose second part is a type (`out("eax") uint32`). Otherwise it yields nothing.
- **The grammar** is in `syntax.md` §7.4.
- **Assembler:** the compiler assembles the template itself with the same instruction table as the encoder (`target/x86_64/opcodes.py`). An unknown mnemonic or a bad operand form is a compile error pointing into the template.

## 2. Operands
| Operand | Meaning |
|---|---|
| `in(class) expr` | input in a register of `class` |
| `out(class) $var` / `out(class) T` | output written to a `var`, or returned as a value of type `T` |
| `lateout(class) ...` | output written only after all inputs are consumed (it may share a register with an input) |
| `inout(class) $var` | read and written; `$var` must be a `var` |
| `inlateout(class) $var` | inout that may share a register with an unrelated input |
| `const expr` | compile-time immediate |
| `sym path` | address of a function or static (relocated through `elf.md` §3) |

- **Register classes:** `reg` (64-bit general), `reg32`, `reg8`, `xmm`, `ymm`, `zmm`, `kreg`, or an explicit register name such as `"rax"`.
- **Forbidden registers:** `rsp`, `r14`, `r15` (§4), and `rbp` when frame pointers are on.

## 3. Options and defaults
| Option | Promise |
|---|---|
| `pure` | no side effects; may be removed or merged if outputs are unused or equal |
| `nomem` | does not read or write memory |
| `readonly` | reads but never writes memory |
| `preserves_flags` | does not modify RFLAGS |
| `nostack` | does not push, pop or touch the stack |
| `noreturn` | does not fall through; the expression has type `never` |
| `clobbers_ctx` | may modify r14/r15; the compiler saves and restores them around the block |

**Without options**, an `asm` block is treated as volatile (never removed or reordered with other volatile operations), as reading and writing all memory, and as clobbering flags.

## 4. Interaction with code generation
- **Register binding:** operands are bound like fixed-register constraints (PLAN §4.2), and no live value is kept in a clobbered register across the block.
- **Reserved registers:** `r14` and `r15` may not appear as operands or in `clobber`; use `options(clobbers_ctx)` instead.
- **Stack:** without `nostack`, `rsp` is 16-byte aligned on entry. Since there is no red zone, `push`/`pop` are safe.
- **Placement:** an `asm` block never sits between a `call` and its `jc` (error-union check). The MIR verifier enforces this.
- **altinstr:** an `asm` block used as an altinstr replacement must not contain relative branches or `[rip+disp]` (`altinstr.md` §4).
- **Naked functions:** `@naked function` bodies consist only of `asm` statements; no prologue or epilogue is generated.
- **Module-level asm:** `global_asm("...")` emits module-level code into `.text` at a deterministic position (after all functions of the module).

## 5. Architecture
- An `asm` template is architecture-specific, so outside `runtime/<arch>/` it must sit under `@when(arch: "x86_64")` (PLAN §13.1).
- The arm64 operand classes (`reg`, `vreg`, `preg`) are specified at ARM-0.

## 6. The runtime subset (`axpc0`, M5)
- **Instructions:** `syscall`, `cpuid`, `xgetbv`, `rdtsc`, `rdtscp`, `mov` (register/memory/immediate), `lea`, `jmp`, `call`, `ret`, `push`, `pop`, `xor`, `and`, `or`, `add`, `sub`, `ldmxcsr`, `stmxcsr`, `pause`, `ud2`.
- **Operands:** `in`, `out` and `inout` with explicit registers, plus `options`.
- **Status of the rest:** the full instruction table and the class-based allocation of operands arrive with the full encoder (M4/M8).
