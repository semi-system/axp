"""Whole-program linking: turns every function's already-encoded
bytes plus the shared string-literal pool into one `.text` blob and
resolves the fixups the per-function codegen could not (calls to
other functions, RIP-relative loads of `.rodata` data) now that every
function's address within `.text` -- and, once `.text`'s total size
is known, `.rodata`'s own base address -- is fixed (elf.md §3:
"addresses are assigned... internal relocations are applied only
after").

No external linker is involved (elf.md §1): this *is* the linker,
just one that only ever has to resolve references within a single
whole-program compilation (PLAN §4.1: "whole program is one
compilation unit").

**M4's naive tier vs. M5's real RegAlloc tier.** `codegen_ssa.py`'s
register-allocated `compile_function` is the real backend from here
on (`regalloc_limit=None`); `codegen.py`'s one-stack-slot-per-value
tier survives only as `--regalloc-limit`'s and the fuzzer's
reference/comparison path, since both tiers implement the same
`compile_function(func, mangled_name, rodata, name_map) -> (bytes,
fixups)` contract and `assemble_function`/`Rodata`/fixup resolution
below are tier-agnostic either way."""

import struct

from bootstrap.axpc0.elf import mangle, writer
from bootstrap.axpc0.target.x86_64 import codegen, codegen_ssa, regs as R

START_NAME = "_start"
TEMP_ARENA_RESERVE_SIZE = 0x40000000  # 1 GiB; PROT_NONE reservation costs no real memory (memory.md §1.2)
_MAP_PRIVATE_ANON_NORESERVE = 0x02 | 0x20 | 0x4000  # MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE


MXCSR_DEFAULT = 0x1F80  # abi.md §1.8: round-to-nearest, all exceptions masked, FTZ/DAZ off (strict IEEE)


def _start_prefix_ops(rodata):
    """Everything before `r15` is known: reserve the temp arena
    (`mmap(PROT_NONE)`, memory.md §1.2's `reserve`), seed `r14` at its
    base (0 bytes committed yet), and set MXCSR to its default (PLAN
    §4.6's own `_start` step 3). `r15`'s own value -- the hidden
    Context block's address -- is not known until `link_module` has
    computed the whole `.data`/`.bss` layout, which itself needs to
    know `_start`'s total byte length first; `link_module` assembles
    this, a one-instruction placeholder `mov r15, 0`, and the suffix
    below separately, then patches the placeholder's immediate once
    the real address is known (exactly the same "layout first, patch
    the bytes after" shape every other fixup already uses, just an
    absolute 8-byte patch instead of a relative 4-byte one, and done
    locally here rather than through `codegen.py`'s general fixup
    list since nothing else ever needs an absolute 64-bit patch)."""
    mxcsr_label = rodata.intern(struct.pack("<I", MXCSR_DEFAULT))
    return [
        # The kernel hands `_start` control with rsp%16==8 (as if it
        # had itself just been `call`ed), one byte short of the
        # alignment `call` requires -- abi.md §1.
        ("alu_imm", "sub", 8, R.RSP, 8),
        ("mov_imm", R.RAX, 9),                              # SYS_mmap
        ("mov_imm", R.RDI, 0),                               # addr = NULL
        ("mov_imm", R.RSI, TEMP_ARENA_RESERVE_SIZE),
        ("mov_imm", R.RDX, 0),                               # PROT_NONE
        ("mov_imm", R.R10, _MAP_PRIVATE_ANON_NORESERVE),
        ("mov_imm", R.R8, 0xFFFFFFFFFFFFFFFF),                # fd = -1
        ("mov_imm", R.R9, 0),                                 # offset = 0
        ("syscall",),
        ("mov_rr", 8, R.R14, R.RAX),                          # r14 = cursor = arena base (nothing committed yet)
        ("ldmxcsr", mxcsr_label),
    ]


def _start_suffix_ops(main_mangled, ctor_mangled, dtor_mangled):
    """`_start`'s own steps 5-8 (PLAN §4.6): run `@constructor`
    functions, call `main`, run `@destructor` functions, `exit_group`.
    `ctor_mangled`/`dtor_mangled` are already sorted (ascending
    `(prio, mangled name)`, reversed for destructors -- attributes.md
    §6) by the caller. When there are no destructors at all (the
    overwhelming common case, and every one of M6's existing fixtures)
    this is byte-for-byte the original, simpler sequence -- the extra
    stack traffic to keep `main`'s own return value alive across the
    destructor calls is only ever emitted when it is actually needed."""
    ops = [("store", 8, R.R15, codegen.TEMP_CTX_COMMIT_END_OFFSET, R.R14)]  # Context.commit_end = arena base
    for name in ctor_mangled:
        ops.append(("call", name))
    ops.append(("call", main_mangled))
    if dtor_mangled:
        ops.append(("alu_imm", "sub", 8, R.RSP, 16))  # keeps 16-byte alignment at each destructor's own `call`
        ops.append(("store", 8, R.RSP, 0, R.RETURN_REG))  # stash main()'s return value across them
        for name in dtor_mangled:
            ops.append(("call", name))
        ops.append(("load", 8, R.RDI, R.RSP, 0, False))
        ops.append(("alu_imm", "add", 8, R.RSP, 16))
    else:
        ops.append(("mov_rr", 4, R.RDI, R.RETURN_REG))  # exit status = main()'s own return value
    ops += [
        ("mov_imm", R.RAX, 231),  # sys_exit_group
        ("syscall",),
    ]
    return ops


ARENA_GROW_NAME = codegen.ARENA_GROW_NAME
_HUGEPAGE = 0x200000  # 2 MiB (memory.md §1.2: commit grows in 2 MiB steps)


def _arena_grow_ops():
    """`__axp_arena_grow(needed: rdi) -> void`: extends the temp
    arena's committed range up to the next 2 MiB boundary at or above
    `needed`, in one `mprotect` call, then updates the hidden
    Context's `COMMIT_END` field -- the cold path `codegen.py`'s
    `_emit_temp_bump` calls into. No stack frame (it calls nothing
    and uses no stack-relative addressing): `r8`/`r10` hold the two
    values that must survive the `mprotect` syscall, since `syscall`
    itself always clobbers `rax`/`rcx`/`r11` (abi.md §5), never
    `r8`/`r10`."""
    return [
        ("mov_rr", 8, R.RAX, R.RDI),
        ("alu_imm", "add", 8, R.RAX, _HUGEPAGE - 1),
        ("alu_imm", "and", 8, R.RAX, -_HUGEPAGE),              # rax = grow_to, rounded up to 2 MiB
        ("mov_rr", 8, R.R10, R.RAX),                            # stash grow_to (survives `syscall`)
        ("load", 8, R.R8, R.R15, codegen.TEMP_CTX_COMMIT_END_OFFSET, False),  # r8 = current commit_end
        ("mov_rr", 8, R.RDI, R.R8),
        ("mov_rr", 8, R.RSI, R.R10),
        ("alu", "sub", 8, R.RSI, R.R8),                          # rsi = len = grow_to - commit_end
        ("mov_imm", R.RDX, 3),                                   # PROT_READ | PROT_WRITE
        ("mov_imm", R.RAX, 10),                                  # SYS_mprotect
        ("syscall",),
        ("store", 8, R.R15, codegen.TEMP_CTX_COMMIT_END_OFFSET, R.R10),
        ("ret",),
    ]


TEMP_POISON_NAME = codegen.TEMP_POISON_NAME


def _temp_poison_ops():
    """`__axp_temp_poison(rdi=start, rsi=end) -> void` (memory.md §8:
    "reset temp memory is filled with 0xDD"): a tight byte loop, not
    `rep stosb` -- `encode.py` has no string-instruction support yet,
    and a plain compare/store/increment loop needs none. No stack
    frame (calls nothing, touches no stack-relative memory), same
    shape as `__axp_arena_grow`."""
    loop_lbl = "__axp_temp_poison$loop"
    done_lbl = "__axp_temp_poison$done"
    return [
        ("label", loop_lbl),
        ("alu", "cmp", 8, R.RDI, R.RSI),
        ("jcc", "ae", done_lbl),
        ("mov_imm", R.RCX, 0xDD),
        ("store", 1, R.RDI, 0, R.RCX),
        ("alu_imm", "add", 8, R.RDI, 1),
        ("jmp", loop_lbl),
        ("label", done_lbl),
        ("ret",),
    ]


HEAP_ALLOC_NAME = codegen.HEAP_ALLOC_NAME
HEAP_FREE_NAME = codegen.HEAP_FREE_NAME
HEAP_TABLE_NAME = "__heap_table"  # contains "__", so no user static global can ever collide with it (PLAN §4.4b)
HEAP_TABLE_SLOTS = 64
HEAP_SLOT_SIZE = 24  # ptr(8) + size(8) + alive(8), scanned linearly -- see the M6 checkpoint 7 decision log
HEAP_TABLE_BYTES = HEAP_TABLE_SLOTS * HEAP_SLOT_SIZE
_MAP_PRIVATE_ANON = 0x02 | 0x20  # MAP_PRIVATE | MAP_ANONYMOUS (no NORESERVE: these pages are meant to be used)


def _heap_alloc_ops(rodata):
    """`__axp_heap_alloc(rdi=size) -> rax=ptr` (memory.md §6/§7): the
    M6 single-thread `Heap`'s backing allocator for `alloc(...)` --
    scoped all the way down to a raw per-request `mmap`, rounded up to
    a whole page, with no size classes yet (PLAN §2's own ~48-class
    design is carried forward to a later checkpoint). The linear scan
    for a free slot in `__heap_table` is this checkpoint's debug-
    allocator side table (memory.md §8), not a performance path --
    `HEAP_TABLE_SLOTS` is a small, fixed, honestly-scoped cap, not a
    growable/hashed table."""
    scan_lbl = "__axp_heap_alloc$scan"
    found_lbl = "__axp_heap_alloc$found"
    full_lbl = "__axp_heap_alloc$full"
    msg = b"heap: allocation table exhausted\n"
    msg_label = rodata.intern(msg)
    table_label = codegen.global_label(HEAP_TABLE_NAME)
    return [
        ("mov_rr", 8, R.RAX, R.RDI),
        ("alu_imm", "add", 8, R.RAX, 4095),
        ("alu_imm", "and", 8, R.RAX, -4096),          # rax = size rounded up to a page
        ("alu_imm", "sub", 8, R.RSP, 16),
        ("store", 8, R.RSP, 0, R.RAX),                  # stash the rounded size -- `syscall` leaves no
                                                           # caller-saved register free to hold it otherwise
        ("mov_rr", 8, R.RSI, R.RAX),
        ("mov_imm", R.RDI, 0),
        ("mov_imm", R.RDX, 3),                             # PROT_READ | PROT_WRITE
        ("mov_imm", R.R10, _MAP_PRIVATE_ANON),
        ("mov_imm", R.R8, 0xFFFFFFFFFFFFFFFF),                # fd = -1
        ("mov_imm", R.R9, 0),
        ("mov_imm", R.RAX, 9),                                  # SYS_mmap
        ("syscall",),                                             # rax = base (mmap failure is a carry-forward:
                                                                      # not checked here, see the decision log)
        ("load", 8, R.RCX, R.RSP, 0, False),
        ("alu_imm", "add", 8, R.RSP, 16),
        ("lea_rip", R.R11, table_label),
        ("mov_imm", R.R8, 0),
        ("label", scan_lbl),
        ("alu_imm", "cmp", 8, R.R8, HEAP_TABLE_BYTES),
        ("jcc", "ae", full_lbl),
        ("mov_rr", 8, R.R9, R.R11),
        ("alu", "add", 8, R.R9, R.R8),
        ("load", 8, R.RDX, R.R9, 16, False),              # this slot's own "alive" field
        ("alu_imm", "cmp", 8, R.RDX, 0),
        ("jcc", "e", found_lbl),
        ("alu_imm", "add", 8, R.R8, HEAP_SLOT_SIZE),
        ("jmp", scan_lbl),
        ("label", found_lbl),
        ("store", 8, R.R9, 0, R.RAX),                        # slot.ptr = the mmap'd base (the result)
        ("store", 8, R.R9, 8, R.RCX),                          # slot.size = rounded size (`free` needs it for munmap)
        ("mov_imm", R.RDX, 1),
        ("store", 8, R.R9, 16, R.RDX),                          # slot.alive = 1
        ("ret",),
        ("label", full_lbl),
        # `call` requires 16-byte alignment (abi.md §3); entry rsp%16
        # is 8 here (an ordinary callee's own, untouched by the
        # sub/add rsp,16 pair above, which nets to zero) -- no `push
        # rbp` prologue exists in this leaf helper to fix it the way
        # an ordinary AXP function body's frame already does.
        ("alu_imm", "sub", 8, R.RSP, 8),
        ("lea_rip", R.RDI, msg_label),
        ("mov_imm", R.RSI, len(msg)),
        ("call", codegen.PANIC_NAME),
    ]


def _heap_free_ops(rodata):
    """`__axp_heap_free(rdi=ptr) -> void` (memory.md §8): the other
    half of checkpoint 7's debug allocator -- a linear scan of
    `__heap_table` for a slot whose own `ptr` field matches exactly.
    Not found at all, or found but already `alive == 0`, are both
    "a stale or duplicate pointer" (memory.md §8's own wording covers
    both; this round does not need two different messages to satisfy
    it) and both trap via `__axp_panic` rather than return."""
    scan_lbl = "__axp_heap_free$scan"
    next_lbl = "__axp_heap_free$next"
    bad_lbl = "__axp_heap_free$invalid"
    msg = b"heap: invalid or double free\n"
    msg_label = rodata.intern(msg)
    table_label = codegen.global_label(HEAP_TABLE_NAME)
    return [
        ("lea_rip", R.R11, table_label),
        ("mov_imm", R.R8, 0),
        ("label", scan_lbl),
        ("alu_imm", "cmp", 8, R.R8, HEAP_TABLE_BYTES),
        ("jcc", "ae", bad_lbl),
        ("mov_rr", 8, R.R9, R.R11),
        ("alu", "add", 8, R.R9, R.R8),
        ("load", 8, R.RDX, R.R9, 0, False),
        ("alu", "cmp", 8, R.RDX, R.RDI),
        ("jcc", "ne", next_lbl),
        ("load", 8, R.RDX, R.R9, 16, False),
        ("alu_imm", "cmp", 8, R.RDX, 0),
        ("jcc", "e", bad_lbl),                            # matched but already dead -- double free
        ("mov_imm", R.RDX, 0),
        ("store", 8, R.R9, 16, R.RDX),                      # slot.alive = 0
        ("load", 8, R.RSI, R.R9, 8, False),                   # rsi = this block's own size, for munmap
        ("mov_imm", R.RAX, 11),                                 # SYS_munmap
        ("syscall",),
        ("ret",),
        ("label", next_lbl),
        ("alu_imm", "add", 8, R.R8, HEAP_SLOT_SIZE),
        ("jmp", scan_lbl),
        ("label", bad_lbl),
        ("alu_imm", "sub", 8, R.RSP, 8),  # see _heap_alloc_ops's matching comment: fixes `call`'s 16-byte alignment
        ("lea_rip", R.RDI, msg_label),
        ("mov_imm", R.RSI, len(msg)),
        ("call", codegen.PANIC_NAME),
    ]


PANIC_NAME = codegen.PANIC_NAME
_PANIC_ADDR_PREFIX = b"  at 0x"


def _panic_ops():
    """`__axp_panic(rdi=msg_ptr, rsi=msg_len) -> never` (semantics.md
    §9): writes the already-formatted `(ptr, len)` message to stderr,
    then `"  at 0x"` plus the 16 hex digits of *this function's own
    return address* (i.e. exactly where `panic(...)` was called from
    -- a real `call`, not an inlined sequence, is what makes that
    address available at `[rsp]` on entry at all) plus a newline, then
    `exit_group(134)`. Never returns, so needs no epilogue and no
    saved registers: `r12` (callee-saved, but nothing here is ever
    returned to) holds the return address across the first `syscall`,
    since `syscall` itself always clobbers `rax`/`rcx`/`r11`.

    Not yet *symbolised* (semantics.md's own word) -- resolving an
    address to a function name needs a real symbol-table walk at
    runtime, DWARF/M14 territory; printing the raw address is this
    checkpoint's honest subset, not a silent shortcut."""
    ops = [("load", 8, R.R12, R.RSP, 0, False)]  # save the return address before touching rsp at all
    ops += [
        ("mov_rr", 8, R.RDX, R.RSI),
        ("mov_rr", 8, R.RSI, R.RDI),
        ("mov_imm", R.RDI, 2),  # fd = stderr
        ("mov_imm", R.RAX, 1),  # SYS_write
        ("syscall",),
    ]
    ops.append(("alu_imm", "sub", 8, R.RSP, 32))
    for i, c in enumerate(_PANIC_ADDR_PREFIX):
        ops.append(("mov_imm", R.RCX, c))
        ops.append(("store", 1, R.RSP, i, R.RCX))
    base = len(_PANIC_ADDR_PREFIX)
    for i in range(16):
        shift_amt = (15 - i) * 4
        ops.append(("mov_rr", 8, R.RAX, R.R12))
        if shift_amt:
            ops.append(("mov_imm", R.RCX, shift_amt))
            ops.append(("shift", "shr", 8, R.RAX))
        ops.append(("alu_imm", "and", 8, R.RAX, 0xF))
        low_lbl = "__axp_panic$hexlow${}".format(i)
        done_lbl = "__axp_panic$hexdone${}".format(i)
        ops.append(("alu_imm", "cmp", 8, R.RAX, 10))
        ops.append(("jcc", "b", low_lbl))
        ops.append(("alu_imm", "add", 8, R.RAX, ord("a") - 10))
        ops.append(("jmp", done_lbl))
        ops.append(("label", low_lbl))
        ops.append(("alu_imm", "add", 8, R.RAX, ord("0")))
        ops.append(("label", done_lbl))
        ops.append(("store", 1, R.RSP, base + i, R.RAX))
    ops.append(("mov_imm", R.RCX, ord("\n")))
    ops.append(("store", 1, R.RSP, base + 16, R.RCX))
    total_len = base + 17
    ops += [
        ("mov_rr", 8, R.RSI, R.RSP),
        ("mov_imm", R.RDX, total_len),
        ("mov_imm", R.RDI, 2),
        ("mov_imm", R.RAX, 1),
        ("syscall",),
        ("mov_imm", R.RDI, 134),
        ("mov_imm", R.RAX, 231),  # SYS_exit_group
        ("syscall",),
    ]
    return ops


def link_module(ir_module, module_path, regalloc_limit=None, naive=False):
    """Returns the finished ELF file as `bytes`. `regalloc_limit`
    forces the real tier's register pools down to N entries each
    (`axp build --regalloc-limit=N`, `tools/regalloc_stress.py`);
    `naive=True` instead builds with M4's old tier entirely (the
    `repro`/differential-fuzzing reference path -- the two tiers must
    agree on every program, since both are checked against the same
    `ir/interp.py` oracle)."""
    rodata = codegen.Rodata()
    mangled = {f.name: mangle.mangle_function(module_path, f.name) for f in ir_module.functions}
    if any(name in (START_NAME, ARENA_GROW_NAME, PANIC_NAME, TEMP_POISON_NAME, HEAP_ALLOC_NAME, HEAP_FREE_NAME)
           for name in mangled.values()):
        raise codegen.CodegenError("a user function mangled to a reserved runtime name")
    if ir_module.function("main") is None:
        # Collect's own qualified-name scheme is not module-prefixed
        # yet (PROGRESS.md's M3 notes), so "main" is still the bare
        # IR function name to look for.
        raise codegen.CodegenError("no 'main' function to call from _start")
    main_mangled = mangled["main"]
    # `@constructor(prio)`/`@destructor(prio)` (attributes.md §6):
    # ascending `(prio, mangled name)` for constructors, the reverse
    # for destructors -- `lower.py`'s `_check_lifecycle_attrs` already
    # validated the signature and that the priority is a plain int.
    ctor_mangled = [mangled[f.name] for f in
                     sorted((f for f in ir_module.functions if "constructor_prio" in f.attrs),
                            key=lambda f: (f.attrs["constructor_prio"], mangled[f.name]))]
    dtor_mangled = [mangled[f.name] for f in
                     sorted((f for f in ir_module.functions if "destructor_prio" in f.attrs),
                            key=lambda f: (f.attrs["destructor_prio"], mangled[f.name]), reverse=True)]

    if naive:
        compiled = {mangled[f.name]: codegen.compile_function(f, mangled[f.name], rodata, mangled)
                    for f in ir_module.functions}
    else:
        compiled = {mangled[f.name]: codegen_ssa.compile_function(
                        f, mangled[f.name], rodata, mangled, regalloc_limit=regalloc_limit)
                    for f in ir_module.functions}

    # `_start` is built in three pieces so the `r15` Context-address
    # immediate can be left as a known-length placeholder (any 64-bit
    # immediate encodes to the same 10 bytes) until the address itself
    # is known, further down -- see `_start_prefix_ops`'s docstring.
    prefix_bytes, prefix_fixups = codegen.assemble_function(_start_prefix_ops(rodata))
    r15_mov_bytes, _r15_fixups = codegen.assemble_function([("mov_imm", R.R15, 0)])
    suffix_bytes, suffix_fixups = codegen.assemble_function(
        _start_suffix_ops(main_mangled, ctor_mangled, dtor_mangled))
    r15_imm_offset = len(prefix_bytes) + 2  # REX(1) + opcode(1) precede a mov_imm64's own imm64
    start_bytes = bytearray(prefix_bytes + r15_mov_bytes + suffix_bytes)
    suffix_shift = len(prefix_bytes) + len(r15_mov_bytes)
    start_fixups = (list(prefix_fixups)
                     + [(off + suffix_shift, kind, target) for off, kind, target in suffix_fixups])
    arena_grow_bytes, arena_grow_fixups = codegen.assemble_function(_arena_grow_ops())
    panic_bytes, panic_fixups = codegen.assemble_function(_panic_ops())
    temp_poison_bytes, temp_poison_fixups = codegen.assemble_function(_temp_poison_ops())
    heap_alloc_bytes, heap_alloc_fixups = codegen.assemble_function(_heap_alloc_ops(rodata))
    heap_free_bytes, heap_free_fixups = codegen.assemble_function(_heap_free_ops(rodata))

    text = bytearray(start_bytes)
    func_offset = {START_NAME: 0}
    global_fixups = [(off, kind, target) for off, kind, target in start_fixups]
    func_offset[ARENA_GROW_NAME] = len(text)
    for local_off, kind, target in arena_grow_fixups:
        global_fixups.append((len(text) + local_off, kind, target))
    text += arena_grow_bytes
    func_offset[PANIC_NAME] = len(text)
    for local_off, kind, target in panic_fixups:
        global_fixups.append((len(text) + local_off, kind, target))
    text += panic_bytes
    func_offset[TEMP_POISON_NAME] = len(text)
    for local_off, kind, target in temp_poison_fixups:
        global_fixups.append((len(text) + local_off, kind, target))
    text += temp_poison_bytes
    func_offset[HEAP_ALLOC_NAME] = len(text)
    for local_off, kind, target in heap_alloc_fixups:
        global_fixups.append((len(text) + local_off, kind, target))
    text += heap_alloc_bytes
    func_offset[HEAP_FREE_NAME] = len(text)
    for local_off, kind, target in heap_free_fixups:
        global_fixups.append((len(text) + local_off, kind, target))
    text += heap_free_bytes
    for name in sorted(compiled):  # elf.md §3: sorted mangled-name order
        func_offset[name] = len(text)
        body, fixups = compiled[name]
        for local_off, kind, target in fixups:
            global_fixups.append((len(text) + local_off, kind, target))
        text += body

    text_vaddr = writer.TEXT_VADDR
    rodata_vaddr = writer.align_up(text_vaddr + len(text), writer.PAGE)
    rodata_offset = {}
    cursor = 0
    rodata_entries = []
    for label, data in rodata.entries:
        rodata_offset[label] = cursor
        terminated = data + b"\x00"  # elf.md §4: one literal, one trailing NUL
        rodata_entries.append((label, terminated))
        cursor += len(terminated)
    rodata_size = writer.rodata_segment_size(rodata_entries)

    # M6: `.data` (non-zero `static` globals, real bytes) + `.bss`
    # (zero ones, address space only) start right after `.rodata`,
    # one page-aligned RW segment (elf.md §2). Every entry is padded
    # up to a multiple of 8 bytes before being placed, which is enough
    # to satisfy any alignment this scope ever hands out (scalars,
    # <=8 bytes) without `writer.py` needing to know per-global
    # alignment at all -- see `codegen.global_label` for the matching
    # `lea_rip` fixup label each `global_addr` instruction emits.
    data_vaddr = writer.align_up(rodata_vaddr + rodata_size, writer.PAGE)
    global_addr = {}
    data_entries = []
    data_cursor = 0
    for g in ir_module.globals:
        if g.init is None:
            continue
        label = codegen.global_label(g.name)
        padded = g.init + b"\x00" * ((-len(g.init)) % 8)
        global_addr[g.name] = data_vaddr + data_cursor
        data_entries.append((label, padded))
        data_cursor += len(padded)
    # The hidden Context block (M6, codegen.TEMP_CTX_SIZE bytes) is
    # always-zero-initialized, so it lives at the very start of `.bss`
    # -- ahead of any user `static` global, placed the same way, just
    # never visible to a `global_addr` lookup since AXP source can
    # never reference it.
    ctx_vaddr = data_vaddr + data_cursor
    bss_cursor = codegen.TEMP_CTX_SIZE
    for g in ir_module.globals:
        if g.init is not None:
            continue
        padded_size = g.size + ((-g.size) % 8)
        global_addr[g.name] = data_vaddr + data_cursor + bss_cursor
        bss_cursor += padded_size
    # The heap side table (checkpoint 7's debug allocator, memory.md
    # §8) is reserved the same way: always-zero-initialized, so it
    # lives in `.bss` too, referenced by `__axp_heap_alloc`/
    # `__axp_heap_free` through the ordinary `__axp_global$` `lea_rip`
    # mechanism static globals already use -- `HEAP_TABLE_NAME`
    # contains "__", which no user identifier may (PLAN §4.4b), so
    # this can never collide with a real `static` global.
    global_addr[HEAP_TABLE_NAME] = data_vaddr + data_cursor + bss_cursor
    bss_cursor += HEAP_TABLE_BYTES
    bss_size = bss_cursor
    # `_start` sits at text offset 0 (`func_offset[START_NAME] == 0`),
    # so `r15_imm_offset` is already the right offset into `text`
    # itself, not just the standalone `start_bytes` this was sliced
    # from -- `text` is the buffer every fixup below, and the final
    # ELF, actually uses.
    text[r15_imm_offset:r15_imm_offset + 8] = struct.pack("<Q", ctx_vaddr)

    for patch_off, kind, target in global_fixups:
        if kind == "call":
            if target not in func_offset:
                raise codegen.CodegenError("call to undefined function '{}'".format(target))
            target_addr = text_vaddr + func_offset[target]
        elif kind == "rip":
            if target in rodata_offset:
                target_addr = rodata_vaddr + rodata_offset[target]
            elif target.startswith("__axp_global$") and target[len("__axp_global$"):] in global_addr:
                target_addr = global_addr[target[len("__axp_global$"):]]
            else:
                raise codegen.CodegenError("reference to undefined rodata/global label '{}'".format(target))
        else:
            raise codegen.CodegenError("unknown fixup kind '{}'".format(kind))
        insn_end = text_vaddr + patch_off + 4
        rel = target_addr - insn_end
        text[patch_off:patch_off + 4] = struct.pack("<i", rel)

    symbols = [(START_NAME, func_offset[START_NAME], len(start_bytes), True),
               (ARENA_GROW_NAME, func_offset[ARENA_GROW_NAME], len(arena_grow_bytes), False),
               (PANIC_NAME, func_offset[PANIC_NAME], len(panic_bytes), False),
               (TEMP_POISON_NAME, func_offset[TEMP_POISON_NAME], len(temp_poison_bytes), False),
               (HEAP_ALLOC_NAME, func_offset[HEAP_ALLOC_NAME], len(heap_alloc_bytes), False),
               (HEAP_FREE_NAME, func_offset[HEAP_FREE_NAME], len(heap_free_bytes), False)]
    for name, (body, _fixups) in compiled.items():
        symbols.append((name, func_offset[name], len(body), False))

    return writer.build_elf(bytes(text), symbols, rodata_entries, text_vaddr + func_offset[START_NAME],
                             data_entries=data_entries, bss_size=bss_size)
