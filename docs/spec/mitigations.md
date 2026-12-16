# Security Mitigations

Status: **normative**, frozen at M0. This document derives from PLAN.md §11.5.

## 1. CET (Control-flow Enforcement Technology)
- **How Linux enforces it:** Linux enables IBT or shadow stacks for a user process only when the ELF **opts in** through `GNU_PROPERTY_X86_FEATURE_1_AND` in `.note.gnu.property`.
  - Shadow stacks are opt-in since kernel 6.6.
  - Userspace IBT is not in mainline as of this writing.
  - A static ELF without the note runs normally on CET-capable kernels.
- **v1 (M0–M9): no CET support.**
  - No `endbr64`, no `.note.gnu.property`.
  - The README states this.
  - `.note.axp.abi` flag bit 0 is 0.
- **`--cet` (M10b):**
  - `endbr64` at every indirect-branch target: functions whose address is taken, `@export_c` functions, FFI trampolines, and jump-table targets (or the `notrack` prefix on the table jump);
  - a `.note.gnu.property` declaring `IBT | SHSTK`;
  - `.note.axp.abi` flag bit 0 = 1.
- **Shadow-stack compatibility:**
  - `call`/`ret` pairs are always balanced, and `become` uses `jmp` without a return-address mismatch;
  - context switching (M12 threads, any future coroutines) must create and switch shadow-stack tokens (`rstorssp`/`saveprevssp`).

## 2. Spectre v2: indirect branches
- **Default:** no retpolines, because they cost too much on hot indirect calls.
- **`--retpoline`:** every indirect `call`/`jmp` goes through `__axp_retpoline_<reg>` thunks.
- **`--lfence-indirect`:** an `lfence` before each indirect branch, a cheaper partial mitigation.
- Both options are recorded in the build report. Neither changes the ABI.

## 3. W^X and runtime patching
- Code is mapped `R+X`, never `W+X`.
- Code patching (`altinstr.md`) switches pages to `R+W` and back before any thread runs.
- When that `mprotect` is refused, the runtime falls back to dispatch tables in `.data` (`altinstr.md` §7).

## 4. Stack
- `PT_GNU_STACK` is non-executable.
- Large frames are probed page by page (`abi.md` §6).
- There are no stack canaries in v1. Debug builds rely on bounds checking instead (`semantics.md` §7).
