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


_MADV_HUGEPAGE = 14


def _arena_grow_ops():
    """`__axp_arena_grow(needed: rdi) -> void`: extends the temp
    arena's committed range up to the next 2 MiB boundary at or above
    `needed`, in one `mprotect` call followed by one `madvise(...,
    MADV_HUGEPAGE)` over that exact same newly-committed range
    (memory.md §5's own "grow = mprotect(RW) in 2 MiB steps, plus
    madvise(MADV_HUGEPAGE)") -- a hint, not a requirement, so its
    return value is never checked (a kernel without transparent
    hugepage support, or with it disabled, just gets an ordinary
    ignored `ENOSYS`/`EINVAL`), then updates the hidden Context's
    `COMMIT_END` field -- the cold path `codegen.py`'s `_emit_temp_bump`
    calls into. No stack frame (it calls nothing and uses no stack-
    relative addressing): `r8`/`r10` hold the two values that must
    survive both syscalls, since `syscall` itself always clobbers
    `rax`/`rcx`/`r11` (abi.md §5), never `r8`/`r10`/`rdi`/`rsi`."""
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
        ("mov_imm", R.RDX, _MADV_HUGEPAGE),
        ("mov_imm", R.RAX, 28),                                   # SYS_madvise -- rdi/rsi unchanged, same range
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

# M6 checkpoint 10 (free-list mechanism) + checkpoint 12 (the real
# class table): the size-classed front end over checkpoint 7's raw
# page allocator (now the *large-request fallback* memory.md §6 always
# said it would be). `CLASS_SIZES` is PLAN §2's own "~48 classes up to
# 32 KiB" -- a standard doubling-with-quarter-steps progression (each
# power-of-two range [2^k, 2^(k+1)) split into 4 linearly-spaced
# classes), 44 entries, close enough to "~48" that a different exact
# count is not a different design. `HEAP_CHUNK_SIZE`'s own fixed
# 64 KiB (memory.md §6's "pages of 64 KiB") is not scaled per class:
# the very largest classes (whose own block size approaches or exceeds
# 64 KiB once the header is added) only fit one block per chunk, so
# every allocation there refills -- correct, just not amortized the
# way mimalloc's own per-class segment sizing would be; a documented
# carry-forward, not a correctness gap.
CLASS_SIZES = (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256,
                320, 384, 448, 512, 640, 768, 896, 1024, 1280, 1536, 1792, 2048,
                2560, 3072, 3584, 4096, 5120, 6144, 7168, 8192, 10240, 12288,
                14336, 16384, 20480, 24576, 28672, 32768)
NUM_CLASSES = len(CLASS_SIZES)
HEAP_HEADER_SIZE = 16  # [0]=class index while alive / HEAP_FREED_MARK once freed, [8]=next-free-block pointer
HEAP_CHUNK_SIZE = 0x10000  # 64 KiB -- memory.md §6's own "pages of 64 KiB"
HEAP_FREED_MARK = NUM_CLASSES  # any header value >= this is "not a live small-class block"
HEAP_LARGE_SENTINEL = 0xFFFFFFFFFFFFFFFF
FREE_LIST_NAME = "__free_list"  # NUM_CLASSES * 8 bytes in .bss, one head pointer per class


def _heap_alloc_ops(rodata):
    """`__axp_heap_alloc(rdi=size) -> rax=ptr` (memory.md §6/§7): a
    classic free-list allocator for `CLASS_SIZES`'s few small classes
    (no syscall on the fast path -- pop the class's own free list),
    falling through to checkpoint 7's raw per-request `mmap` for
    anything larger. Every block, small or large, carries a
    `HEAP_HEADER_SIZE`-byte header right before the pointer handed
    back to AXP source, which is what lets `free` tell the two kinds
    apart without guessing."""
    free_list_label = codegen.global_label(FREE_LIST_NAME)
    table_label = codegen.global_label(HEAP_TABLE_NAME)
    full_msg = b"heap: allocation table exhausted\n"
    full_msg_label = rodata.intern(full_msg)

    ops = [("mov_rr", 8, R.RAX, R.RDI)]
    class_labels = []
    for size in CLASS_SIZES:
        lbl = "__axp_heap_alloc$class{}".format(size)
        class_labels.append(lbl)
        ops.append(("alu_imm", "cmp", 8, R.RAX, size))
        ops.append(("jcc", "be", lbl))
    ops.append(("jmp", "__axp_heap_alloc$large"))
    for i, (size, lbl) in enumerate(zip(CLASS_SIZES, class_labels)):
        ops.append(("label", lbl))
        ops.append(("mov_imm", R.R9, i))                         # r9 = class index
        ops.append(("mov_imm", R.R8, HEAP_HEADER_SIZE + size))    # r8 = this class's own block size
        ops.append(("jmp", "__axp_heap_alloc$common"))

    ops += [
        # r9 = class index, r8 = block size (both set by whichever
        # class-N branch above jumped here; both survive the `refill`
        # path below via the stack, so jumping back here after a
        # refill still has them correct).
        ("label", "__axp_heap_alloc$common"),
        ("lea_rip", R.R11, free_list_label),
        ("mov_rr", 8, R.RDX, R.R9),
        ("mov_imm", R.RCX, 3),
        ("shift", "shl", 8, R.RDX),                                 # rdx = class index * 8 (pointer size)
        ("alu", "add", 8, R.R11, R.RDX),                              # r11 = &free_list[class]
        ("load", 8, R.RAX, R.R11, 0, False),
        ("alu_imm", "cmp", 8, R.RAX, 0),
        ("jcc", "e", "__axp_heap_alloc$refill"),
        ("load", 8, R.RDX, R.RAX, 8, False),                           # this block's own "next free" field
        ("store", 8, R.R11, 0, R.RDX),                                   # free_list[class] = next
        ("jmp", "__axp_heap_alloc$got"),

        ("label", "__axp_heap_alloc$refill"),
        # `mmap` clobbers rax/rcx/r11; r8/r9/r11 must all survive it.
        ("alu_imm", "sub", 8, R.RSP, 32),
        ("store", 8, R.RSP, 0, R.R8),
        ("store", 8, R.RSP, 8, R.R9),
        ("store", 8, R.RSP, 16, R.R11),
        ("mov_imm", R.RDI, 0),
        ("mov_imm", R.RSI, HEAP_CHUNK_SIZE),
        ("mov_imm", R.RDX, 3),
        ("mov_imm", R.R10, _MAP_PRIVATE_ANON),
        ("mov_imm", R.R8, 0xFFFFFFFFFFFFFFFF),
        ("mov_imm", R.R9, 0),
        ("mov_imm", R.RAX, 9),
        ("syscall",),
        ("load", 8, R.R8, R.RSP, 0, False),
        ("load", 8, R.R9, R.RSP, 8, False),
        ("load", 8, R.R11, R.RSP, 16, False),
        ("alu_imm", "add", 8, R.RSP, 32),
        ("mov_rr", 8, R.RCX, R.RAX),               # rcx = carve cursor, starts at the new chunk's base
        ("mov_imm", R.RDX, HEAP_CHUNK_SIZE),         # rdx = bytes remaining to carve
        ("label", "__axp_heap_alloc$carve"),
        ("alu", "cmp", 8, R.RDX, R.R8),
        ("jcc", "b", "__axp_heap_alloc$common"),       # not enough left for another block -- retry the pop above
        ("load", 8, R.RAX, R.R11, 0, False),             # rax = current free_list[class] head
        ("store", 8, R.RCX, 8, R.RAX),                     # this new block's "next free" field = old head
        ("store", 8, R.R11, 0, R.RCX),                       # free_list[class] = this new block
        ("alu", "sub", 8, R.RDX, R.R8),
        ("alu", "add", 8, R.RCX, R.R8),
        ("jmp", "__axp_heap_alloc$carve"),

        ("label", "__axp_heap_alloc$got"),
        ("store", 8, R.RAX, 0, R.R9),                 # header = this class's own index (marks it alive)
        ("alu_imm", "add", 8, R.RAX, HEAP_HEADER_SIZE),
        ("ret",),

        ("label", "__axp_heap_alloc$large"),
        # rax still holds the original `size` argument -- the classify
        # chain above only ever reads it (`cmp`), never writes it.
        ("alu_imm", "add", 8, R.RAX, HEAP_HEADER_SIZE),
        ("alu_imm", "add", 8, R.RAX, 4095),
        ("alu_imm", "and", 8, R.RAX, -4096),              # rax = (header + size) rounded up to a page
        ("alu_imm", "sub", 8, R.RSP, 16),
        ("store", 8, R.RSP, 0, R.RAX),
        ("mov_rr", 8, R.RSI, R.RAX),
        ("mov_imm", R.RDI, 0),
        ("mov_imm", R.RDX, 3),
        ("mov_imm", R.R10, _MAP_PRIVATE_ANON),
        ("mov_imm", R.R8, 0xFFFFFFFFFFFFFFFF),
        ("mov_imm", R.R9, 0),
        ("mov_imm", R.RAX, 9),
        ("syscall",),                                        # rax = mmap base (mmap failure is a carry-forward)
        ("load", 8, R.RCX, R.RSP, 0, False),
        ("alu_imm", "add", 8, R.RSP, 16),
        ("lea_rip", R.R11, table_label),
        ("mov_imm", R.R8, 0),
        ("label", "__axp_heap_alloc$scan"),
        ("alu_imm", "cmp", 8, R.R8, HEAP_TABLE_BYTES),
        ("jcc", "ae", "__axp_heap_alloc$full"),
        ("mov_rr", 8, R.R9, R.R11),
        ("alu", "add", 8, R.R9, R.R8),
        ("load", 8, R.RDX, R.R9, 16, False),
        ("alu_imm", "cmp", 8, R.RDX, 0),
        ("jcc", "e", "__axp_heap_alloc$found"),
        ("alu_imm", "add", 8, R.R8, HEAP_SLOT_SIZE),
        ("jmp", "__axp_heap_alloc$scan"),
        ("label", "__axp_heap_alloc$found"),
        ("store", 8, R.R9, 0, R.RAX),                   # slot.ptr = the mmap'd base
        ("store", 8, R.R9, 8, R.RCX),                     # slot.size = rounded (header + size)
        ("mov_imm", R.RDX, 1),
        ("store", 8, R.R9, 16, R.RDX),                     # slot.alive = 1
        ("mov_imm", R.RDX, HEAP_LARGE_SENTINEL),
        ("store", 8, R.RAX, 0, R.RDX),                       # header = "this is a large block"
        ("alu_imm", "add", 8, R.RAX, HEAP_HEADER_SIZE),
        ("ret",),
        ("label", "__axp_heap_alloc$full"),
        ("alu_imm", "sub", 8, R.RSP, 8),  # restores 16-byte alignment for `call` (abi.md §3), as in checkpoint 7
        ("lea_rip", R.RDI, full_msg_label),
        ("mov_imm", R.RSI, len(full_msg)),
        ("call", codegen.PANIC_NAME),
    ]
    return ops


def _heap_free_ops(rodata):
    """`__axp_heap_free(rdi=ptr) -> void` (memory.md §8): checks the
    `__heap_table` *first*, by address value only (never dereferencing
    `ptr` itself) -- safe even when `ptr` names a large block already
    `munmap`'d, which checkpoint 7's own double-free trap always
    relied on (comparing addresses in `__heap_table`, itself always-
    mapped `.bss`, never needed to touch the freed memory). Only once
    nothing in the table matches does it fall through to reading the
    small-class header at `ptr - HEAP_HEADER_SIZE` -- safe precisely
    because a small block is never `munmap`'d, so that memory is
    always valid to read. A header value that is neither a live
    small-class index nor a match in the table is "a stale or
    duplicate pointer" (memory.md §8's own wording covers both one
    message's worth)."""
    free_list_label = codegen.global_label(FREE_LIST_NAME)
    table_label = codegen.global_label(HEAP_TABLE_NAME)
    msg = b"heap: invalid or double free\n"
    msg_label = rodata.intern(msg)
    return [
        ("mov_rr", 8, R.R10, R.RDI),
        ("alu_imm", "sub", 8, R.R10, HEAP_HEADER_SIZE),  # r10 = block base (works for either kind)
        ("lea_rip", R.R11, table_label),
        ("mov_imm", R.R8, 0),
        ("label", "__axp_heap_free$scan"),
        ("alu_imm", "cmp", 8, R.R8, HEAP_TABLE_BYTES),
        ("jcc", "ae", "__axp_heap_free$notfound"),
        ("mov_rr", 8, R.R9, R.R11),
        ("alu", "add", 8, R.R9, R.R8),
        ("load", 8, R.RDX, R.R9, 0, False),
        ("alu", "cmp", 8, R.RDX, R.R10),
        ("jcc", "ne", "__axp_heap_free$next"),
        # found in the table -- this is, or was, a large block
        ("load", 8, R.RDX, R.R9, 16, False),
        ("alu_imm", "cmp", 8, R.RDX, 0),
        ("jcc", "e", "__axp_heap_free$bad"),               # found but already dead -- double free
        ("mov_imm", R.RDX, 0),
        ("store", 8, R.R9, 16, R.RDX),                       # slot.alive = 0
        ("load", 8, R.RSI, R.R9, 8, False),                    # rsi = this block's own (rounded) size
        ("mov_rr", 8, R.RDI, R.R10),
        ("mov_imm", R.RAX, 11),                                  # SYS_munmap
        ("syscall",),
        ("ret",),
        ("label", "__axp_heap_free$next"),
        ("alu_imm", "add", 8, R.R8, HEAP_SLOT_SIZE),
        ("jmp", "__axp_heap_free$scan"),
        ("label", "__axp_heap_free$notfound"),
        # not a large block at all -- safe to read its header, since a
        # small-class block is never `munmap`'d
        ("load", 8, R.RAX, R.R10, 0, False),
        ("alu_imm", "cmp", 8, R.RAX, NUM_CLASSES),
        ("jcc", "ae", "__axp_heap_free$bad"),             # not a live class index (covers HEAP_FREED_MARK too)
        ("mov_rr", 8, R.R9, R.RAX),                          # r9 = class index
        ("lea_rip", R.R11, free_list_label),
        ("mov_rr", 8, R.RDX, R.R9),
        ("mov_imm", R.RCX, 3),
        ("shift", "shl", 8, R.RDX),
        ("alu", "add", 8, R.R11, R.RDX),                       # r11 = &free_list[class]
        ("load", 8, R.RDX, R.R11, 0, False),                     # rdx = current head
        ("store", 8, R.R10, 8, R.RDX),                             # this block's "next free" field = old head
        ("mov_imm", R.RDX, HEAP_FREED_MARK),
        ("store", 8, R.R10, 0, R.RDX),                               # header = "freed" (a second free is now caught)
        ("store", 8, R.R11, 0, R.R10),                                 # free_list[class] = this block
        ("ret",),
        ("label", "__axp_heap_free$bad"),
        ("alu_imm", "sub", 8, R.RSP, 8),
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
    # The free-list heads (checkpoint 10's size-classed front end) are
    # reserved the same way -- one 8-byte, always-NULL-initialized
    # pointer per class, `NUM_CLASSES * 8` bytes total.
    global_addr[FREE_LIST_NAME] = data_vaddr + data_cursor + bss_cursor
    bss_cursor += NUM_CLASSES * 8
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
            elif target in func_offset:
                # A function used as a value (M9 self-host checkpoint:
                # closures/function values) -- `lea_rip` loading a
                # function's own `.text` address, same fixup kind as
                # any other RIP-relative reference, just resolved
                # against the function table instead of rodata/data.
                target_addr = text_vaddr + func_offset[target]
            else:
                raise codegen.CodegenError(
                    "reference to undefined rodata/global/function label '{}'".format(target))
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
