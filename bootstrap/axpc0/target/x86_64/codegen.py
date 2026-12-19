"""Naive x86-64 codegen for M3's AXP-IR subset (PLAN §4, M4 scope).

Real instruction selection, register allocation and the full
AXP-ABI calling convention land in M5 (PROGRESS.md) -- this is a
deliberately naive "every SSA value and every `alloca` lives on the
stack" tier, the same kind of thing `gcc -O0`/an unoptimising JIT's
tier 0 does, needed only to prove the encoder and ELF writer are
correct end to end (M4's own gate: "hello world runs native",
PLAN §7) before real codegen exists. Calls still follow AXP-ABI v1
for real (abi.md §1: integer args in rdi,rsi,rdx,rcx,r8,r9,r10,r11,
return in rax, r14/r15 never touched), since that is the one part of
this tier M5 does not get to redo from scratch.

**Two memory regions, one convention.** Every basic block's SSA
value and block parameter, *and* the backing bytes of every `alloca`,
live in the current function's stack frame, addressed `[rbp+disp]`.
A value's own slot is always read and written at exactly
`size_of(its IR type)` bytes (never "load/store 8 bytes and hope the
rest is zero") -- the stack is not a register file, so there is no
hardware guarantee that unused high bytes of a slot are zero the way
there is for a 32-bit register write; only the *read* ever decides
how a value is (zero/sign-)extended, which is exactly the
interpreter's own "canonical bits, reinterpret on demand" convention
(`interp.py`'s module docstring) carried over to real machine code.

**Why one encoding pass is enough per function.** Every instruction
form this file emits has a size that depends only on which concrete
registers/widths were chosen (already decided here), never on the
*value* of a branch displacement -- this tier does not implement
branch relaxation (ir.md/PLAN §4.4's rel8-then-widen algorithm):
every `jmp`/`jcc` is unconditionally `rel32`, always correct, just
not space-optimal (a real optimisation, deferred like the rest of
code quality to M7/M10). So assembling a function is: encode once
with every label target temporarily 0 to learn where each label
lands (`_label_offsets_pass`), then encode again for real
(`_encode_ops`) now that every label's offset is known, including
ones only defined *after* a forward jump to them.
"""

import struct

from bootstrap.axpc0.ir import ir
from bootstrap.axpc0.target.x86_64 import encode as E
from bootstrap.axpc0.target.x86_64 import regs as R

_WIDTH = {"i8": 1, "i16": 2, "i32": 4, "i64": 8, "ptr": 8, "f32": 4, "f64": 8}


class CodegenError(Exception):
    pass


def _width(ty):
    if ty not in _WIDTH:
        raise CodegenError("type '{}' is not lowered to native code in M4".format(ty))
    return _WIDTH[ty]


def global_label(name):
    """The symbol a `static $name` global's `lea_rip` fixup resolves
    against -- shared with `link.py`, which builds the `.data`/`.bss`
    segment these labels point into (elf.md §2, M6)."""
    return "__axp_global${}".format(name)


# M6's temp arena (memory.md §1.2): `r15` points at a small, hidden,
# compiler-internal block (never a `static` global, never visible to
# AXP source) that `link.py` reserves and `_start` initializes.
# `COMMIT_END_OFFSET` is the only field `temp_bump`'s own codegen
# needs to read/write; a `RESERVE_END` field is reserved for the OOM
# check this round does not implement yet (see the M6 checklist).
TEMP_CTX_SIZE = 16
TEMP_CTX_COMMIT_END_OFFSET = 0
ARENA_GROW_NAME = "__axp_arena_grow"
TEMP_POISON_NAME = "__axp_temp_poison"
HEAP_ALLOC_NAME = "__axp_heap_alloc"
HEAP_FREE_NAME = "__axp_heap_free"
PANIC_NAME = "__axp_panic"  # semantics.md §9; placed in link.py like _start/__axp_arena_grow


# --------------------------------------------------------------- frame --
class Frame:
    """Stack layout for one function: `cursor` grows as bytes below
    `rbp` are claimed; every offset handed out is `-cursor` at the
    moment it is claimed, which keeps every claimed region correctly
    aligned relative to `rbp` as long as `rbp` itself is (true here:
    the prologue always rounds the final frame size up to 16)."""

    def __init__(self):
        self.cursor = 0
        self.alloca_offset = {}  # id(alloca instr) -> rbp-relative offset
        self.slot_offset = {}    # id(value) -> rbp-relative offset
        self.float_slot_offset = {}  # id(value) -> rbp-relative offset, f32/f64 values only (M6 checkpoint 14)

    def _bump(self, size, align):
        self.cursor += size
        self.cursor = (self.cursor + align - 1) // align * align
        return -self.cursor

    def alloc_value_slot(self, value):
        self.slot_offset[id(value)] = self._bump(8, 8)

    def alloc_float_slot(self, value):
        self.float_slot_offset[id(value)] = self._bump(8, 8)

    def alloc_alloca(self, instr):
        self.alloca_offset[id(instr)] = self._bump(max(1, instr.attrs["size"]), max(1, instr.attrs["align"]))

    def frame_size(self):
        return (self.cursor + 15) // 16 * 16


def _is_float_scalar(value):
    return value.ty in ir.FLOAT_TYPES


def _build_frame(func):
    frame = Frame()
    for p in func.entry.params:
        frame.alloc_float_slot(p) if _is_float_scalar(p) else frame.alloc_value_slot(p)
    for b in func.blocks:
        if b is not func.entry:
            for p in b.params:
                frame.alloc_float_slot(p) if _is_float_scalar(p) else frame.alloc_value_slot(p)
        for instr in b.instrs:
            if instr.op == "alloca":
                frame.alloc_alloca(instr)
            if instr.ty is not None and instr.ty != "void":
                frame.alloc_float_slot(instr) if _is_float_scalar(instr) else frame.alloc_value_slot(instr)
    return frame


# ------------------------------------------------------- IR -> abstract ops --
class FuncCodegen:
    def __init__(self, func, mangled_name, frame, rodata, name_map):
        self.func = func
        self.mangled_name = mangled_name
        self.frame = frame
        self.rodata = rodata  # shared Rodata (see module below)
        self.name_map = name_map  # bare IR function name -> mangled name (elf.md §6)
        self.ops = []
        self._label_n = 0

    def fresh_label(self, base):
        self._label_n += 1
        return "{}.{}.L{}".format(self.mangled_name, base, self._label_n)

    # -- loading/storing values --------------------------------------
    def load_into(self, reg, value, signed=False):
        """The one place that resolves "get this IR value's bits into
        `reg`" -- overridden whole by `codegen_ssa.SSAFuncCodegen` to
        consult register allocation instead of a value slot, which is
        exactly why nothing else in this class is allowed to reach
        into `self.frame.slot_offset` directly (see `_emit_convert`,
        which needs `signed` for exactly this reason: `sext` must
        sign-extend from the source's own declared width, a `mov_imm`
        Const needs no such distinction, already being a correct
        64-bit two's-complement value)."""
        if isinstance(value, ir.Const):
            self.ops.append(("mov_imm", reg, value.value))
            return
        if isinstance(value, ir.Global):
            # A function used as a value (M9 self-host checkpoint:
            # closures/function values) -- its own address, loaded
            # the same way any other `.text`/`.rodata` label already
            # is (`lea_rip`), just resolved against `self.name_map`
            # first since a `call`'s own callee already is too.
            self.ops.append(("lea_rip", reg, self.name_map[value.name]))
            return
        off = self.frame.slot_offset[id(value)]
        self.ops.append(("load", _width(value.ty), reg, R.RBP, off, signed))

    def store_from(self, reg, dest_value):
        off = self.frame.slot_offset[id(dest_value)]
        self.ops.append(("store", _width(dest_value.ty), R.RBP, off, reg))

    # -- loading/storing float (f32/f64) values -----------------------
    def load_float_into(self, xmm_reg, value):
        """`load_into`'s float counterpart (M6 checkpoint 14): every
        `f32`/`f64` value always lives in its own dedicated stack slot
        (`self.frame.float_slot_offset`), never in a persistently-
        allocated register -- the same deliberate simplification M4's
        naive integer tier used before M5's real RegAlloc, just never
        upgraded for floats, since nothing needs it to be yet. This
        single method covers *both* codegen tiers unchanged (neither
        overrides it the way `load_into` is overridden), because a
        float value is never a candidate for `regalloc.py`'s GP pools
        in the first place -- there is no "consult the allocator
        instead" to delegate to."""
        w = _width(value.ty)
        if isinstance(value, ir.Const):
            data = struct.pack("<f" if w == 4 else "<d", value.value)
            label = self.rodata.intern(data)
            self.ops.append(("movs_load_rip", w, xmm_reg, label))
            return
        off = self.frame.float_slot_offset[id(value)]
        self.ops.append(("movs_load_rbp", w, xmm_reg, R.RBP, off))

    def store_float_from(self, xmm_reg, dest_value):
        w = _width(dest_value.ty)
        off = self.frame.float_slot_offset[id(dest_value)]
        self.ops.append(("movs_store_rbp", w, R.RBP, off, xmm_reg))

    # -- per-instruction translation -----------------------------------
    def emit_function_body(self):
        for b in self.func.blocks:
            self.ops.append(("label", b.label))
            for instr in b.instrs[:-1]:
                self._emit_instr(instr)
            self._emit_terminator(b.instrs[-1])

    def _emit_instr(self, instr):
        op = instr.op
        if op == "alloca":
            off = self.frame.alloca_offset[id(instr)]
            self.ops.append(("lea_mem", R.RAX, R.RBP, off))
            self.store_from(R.RAX, instr)
            return
        if op == "global_addr":
            # A `static $name: T` global's address -- same RIP-relative
            # `lea` + "rip" fixup `lea_rip` already uses for `.rodata`
            # string literals; `link.py` just also resolves this label
            # against the `.data`/`.bss` segment it builds for M6.
            label = global_label(instr.attrs["name"])
            self.ops.append(("lea_rip", R.RAX, label))
            self.store_from(R.RAX, instr)
            return
        if op == "temp_bump":
            self._emit_temp_bump(instr)
            return
        if op == "temp_cursor_get":
            # `temp { }`'s own r14 snapshot (lower.py's `_lower_temp`)
            # -- an ordinary register read, not call-like: nothing
            # internal to this instruction calls anything, so it needs
            # no entry in liveness.py's `_CALL_LIKE`.
            self.ops.append(("mov_rr", 8, R.RAX, R.R14))
            self.store_from(R.RAX, instr)
            return
        if op == "temp_cursor_set":
            self.load_into(R.RAX, instr.operands[0])
            self.ops.append(("mov_rr", 8, R.R14, R.RAX))
            return
        if op == "temp_poison":
            self._emit_temp_poison(instr)
            return
        if op == "heap_alloc":
            self.load_into(R.RDI, instr.operands[0])
            self.ops.append(("call", HEAP_ALLOC_NAME))
            self.store_from(R.RETURN_REG, instr)
            return
        if op == "heap_free":
            self.load_into(R.RDI, instr.operands[0])
            self.ops.append(("call", HEAP_FREE_NAME))
            return
        if op == "str_addr":
            # A bare string literal used as an ordinary expression
            # (lower.py's own `str_addr`) -- the exact same
            # intern-then-`lea_rip` mechanism `_emit_intrinsic`'s
            # `print`/`println` already use, just producing a value
            # instead of writing it to stdout. No copy, ever: the
            # pointer handed back always points directly into
            # `.rodata`.
            label = self.rodata.intern(instr.attrs["bytes"])
            self.ops.append(("lea_rip", R.RAX, label))
            self.store_from(R.RAX, instr)
            return
        if op in ("scope_enter", "scope_exit"):
            return  # pure compile-time bookkeeping for ir/verify.py's ScopeBalance check; no native effect
        if op == "load":
            # A real, previously-unexercised gap found during M9's
            # payload-enum work (checkpoint 23): `load_into` (both
            # tiers) only ever handles a GP value, so a float-typed
            # `load` through an arbitrary address -- never attempted
            # before since every prior float value came straight from
            # a parameter/arithmetic result, never a generic memory
            # load -- crashed. `movs_load_rbp` already takes an
            # arbitrary base register despite its name (its only
            # caller so far happened to always pass `R.RBP`), so no
            # new encoder op is needed, only this dispatch split.
            w = _width(instr.ty)
            self.load_into(R.RAX, instr.operands[0])
            if instr.ty in ir.FLOAT_TYPES:
                self.ops.append(("movs_load_rbp", w, R.XMM_SCRATCH_A, R.RAX, 0))
                self.store_float_from(R.XMM_SCRATCH_A, instr)
            else:
                self.ops.append(("load", w, R.RCX, R.RAX, 0, False))
                self.store_from(R.RCX, instr)
            return
        if op == "store":
            addr, value = instr.operands
            self.load_into(R.RAX, addr)
            if value.ty in ir.FLOAT_TYPES:
                self.load_float_into(R.XMM_SCRATCH_A, value)
                self.ops.append(("movs_store_rbp", _width(value.ty), R.RAX, 0, R.XMM_SCRATCH_A))
            else:
                self.load_into(R.RCX, value)
                w = _width(value.ty)
                self.ops.append(("store", w, R.RAX, 0, R.RCX))
            return
        if op == "gep":
            # ir.md §5's full "gep base, index, scale, offset" -- M9's
            # array indexing is the first caller to pass the dynamic
            # `index` operand (always pre-multiplied by the element
            # size already, so there is no separate scale to apply
            # here); every pre-existing 1-operand call site is
            # unaffected (`len(instr.operands) > 1` is false for them).
            self.load_into(R.RAX, instr.operands[0])
            if len(instr.operands) > 1:
                self.load_into(R.RCX, instr.operands[1])
                self.ops.append(("alu", "add", 8, R.RAX, R.RCX))
            off = instr.attrs["offset"]
            if off:
                self.ops.append(("alu_imm", "add", 8, R.RAX, off))
            self.store_from(R.RAX, instr)
            return
        if op in ("add", "sub", "and", "or", "xor", "mul"):
            w = _width(instr.ty)
            self.load_into(R.RAX, instr.operands[0])
            self.load_into(R.RCX, instr.operands[1])
            aop = "imul" if op == "mul" else op  # ir.md's "mul" is signedness-agnostic; imul's low bits match either way
            self.ops.append(("alu", aop, w, R.RAX, R.RCX))
            self.store_from(R.RAX, instr)
            return
        if op in ("sdiv", "udiv", "srem", "urem"):
            self._emit_div(instr, op)
            return
        if op in ("shl", "lshr", "ashr"):
            w = _width(instr.ty)
            self.load_into(R.RAX, instr.operands[0])
            self.load_into(R.RCX, instr.operands[1])
            sop = {"shl": "shl", "lshr": "shr", "ashr": "sar"}[op]
            self.ops.append(("shift", sop, w, R.RAX))
            self.store_from(R.RAX, instr)
            return
        if op in ("neg", "not"):
            w = _width(instr.ty)
            self.load_into(R.RAX, instr.operands[0])
            self.ops.append(("neg_not", op, w, R.RAX))
            self.store_from(R.RAX, instr)
            return
        if op in ("fadd", "fsub", "fmul", "fdiv"):
            w = _width(instr.ty)
            sop = op[1:]  # "add"/"sub"/"mul"/"div"
            self.load_float_into(R.XMM_SCRATCH_A, instr.operands[0])
            self.load_float_into(R.XMM_SCRATCH_B, instr.operands[1])
            self.ops.append(("s_binop", sop, w, R.XMM_SCRATCH_A, R.XMM_SCRATCH_B))
            self.store_float_from(R.XMM_SCRATCH_A, instr)
            return
        if op == "fneg":
            w = _width(instr.ty)
            self.load_float_into(R.XMM_SCRATCH_A, instr.operands[0])
            # The sign-bit mask is loaded into a scratch XMM register
            # via `movs_load` (no alignment requirement) rather than
            # used directly as `xorp*`'s own memory operand: that form
            # needs a 16-byte-*aligned* address, which an arbitrary
            # `.rodata` offset is not guaranteed to be, and violating
            # it raises `#GP` -- a real `SIGSEGV`, found by actually
            # running this path, not by reasoning about the encoding
            # alone (see `encode.py`'s `xorp_rr` for the full story).
            mask = struct.pack("<I", 0x80000000) if w == 4 else struct.pack("<Q", 0x8000000000000000)
            label = self.rodata.intern(mask)
            self.ops.append(("movs_load_rip", w, R.XMM_SCRATCH_B, label))
            self.ops.append(("xorp_rr", w, R.XMM_SCRATCH_A, R.XMM_SCRATCH_B))
            self.store_float_from(R.XMM_SCRATCH_A, instr)
            return
        if op == "sqrt":
            w = _width(instr.ty)
            self.load_float_into(R.XMM_SCRATCH_A, instr.operands[0])
            self.ops.append(("sqrts", w, R.XMM_SCRATCH_A, R.XMM_SCRATCH_A))
            self.store_float_from(R.XMM_SCRATCH_A, instr)
            return
        if op == "fabs":
            w = _width(instr.ty)
            self.load_float_into(R.XMM_SCRATCH_A, instr.operands[0])
            mask = struct.pack("<I", 0x7FFFFFFF) if w == 4 else struct.pack("<Q", 0x7FFFFFFFFFFFFFFF)
            label = self.rodata.intern(mask)
            self.ops.append(("movs_load_rip", w, R.XMM_SCRATCH_B, label))
            self.ops.append(("andp", w, R.XMM_SCRATCH_A, R.XMM_SCRATCH_B))
            self.store_float_from(R.XMM_SCRATCH_A, instr)
            return
        if op in ("ffloor", "fceil"):
            w = _width(instr.ty)
            mode = "floor" if op == "ffloor" else "ceil"
            self.load_float_into(R.XMM_SCRATCH_A, instr.operands[0])
            self.ops.append(("rounds", mode, w, R.XMM_SCRATCH_A, R.XMM_SCRATCH_A))
            self.store_float_from(R.XMM_SCRATCH_A, instr)
            return
        if op == "get_mxcsr":
            # `stmxcsr` needs a memory operand; a value's own home may
            # be a register on the real SSA tier (unlike floats,
            # `get_mxcsr`'s `i32` result is an ordinary GP value, free
            # to be register-allocated), so this always uses a
            # throwaway `rsp`-relative scratch slot rather than
            # `instr`'s own destination directly, then lets the usual
            # `store_from` resolve wherever that destination actually
            # is -- the same reasoning checkpoint 7's `heap_alloc`
            # cold path already used for a syscall's own stack scratch.
            self.ops.append(("alu_imm", "sub", 8, R.RSP, 16))
            self.ops.append(("stmxcsr_mem", R.RSP, 0))
            self.ops.append(("load", 4, R.RAX, R.RSP, 0, False))
            self.ops.append(("alu_imm", "add", 8, R.RSP, 16))
            self.store_from(R.RAX, instr)
            return
        if op == "set_mxcsr":
            self.load_into(R.RAX, instr.operands[0])
            self.ops.append(("alu_imm", "sub", 8, R.RSP, 16))
            self.ops.append(("store", 4, R.RSP, 0, R.RAX))
            self.ops.append(("ldmxcsr_mem", R.RSP, 0))
            self.ops.append(("alu_imm", "add", 8, R.RSP, 16))
            return
        if op in ("fmin", "fmax"):
            w = _width(instr.ty)
            sop = "min" if op == "fmin" else "max"
            self.load_float_into(R.XMM_SCRATCH_A, instr.operands[0])
            self.load_float_into(R.XMM_SCRATCH_B, instr.operands[1])
            self.ops.append(("s_binop", sop, w, R.XMM_SCRATCH_A, R.XMM_SCRATCH_B))
            self.store_float_from(R.XMM_SCRATCH_A, instr)
            return
        if op.startswith("icmp."):
            self._emit_icmp(instr, op[5:])
            return
        if op.startswith("fcmp."):
            self._emit_fcmp(instr, op[5:])
            return
        if op in ("sitofp", "fptosi", "fpext", "fptrunc"):
            self._emit_float_convert(instr, op)
            return
        if op in ("trunc", "zext", "sext", "bitcast", "ptrtoint", "inttoptr"):
            self._emit_convert(instr, op)
            return
        if op == "call":
            self._emit_call(instr)
            return
        if op == "call.indirect":
            self._emit_call_indirect(instr)
            return
        if op == "call.intrinsic":
            self._emit_intrinsic(instr)
            return
        if op == "select":
            cond, a, b = instr.operands
            self.load_into(R.RAX, cond)
            self.ops.append(("alu_imm", "cmp", _width(cond.ty), R.RAX, 0))
            self.load_into(R.RCX, b)
            else_lbl = self.fresh_label("select_else")
            end_lbl = self.fresh_label("select_end")
            self.ops.append(("jcc", "e", else_lbl))
            self.load_into(R.RCX, a)
            self.ops.append(("jmp", end_lbl))
            self.ops.append(("label", else_lbl))
            self.ops.append(("label", end_lbl))
            self.store_from(R.RCX, instr)
            return
        if op == "atomic.load":
            # A naturally-aligned load/store up to 8 bytes is already
            # atomic on x86-64 (its strong TSO memory model) -- no
            # special instruction is needed, matching PLAN §1.8's own
            # x86 lowering table.
            w = _width(instr.ty)
            self.load_into(R.RAX, instr.operands[0])
            self.ops.append(("load", w, R.RCX, R.RAX, 0, False))
            self.store_from(R.RCX, instr)
            return
        if op == "atomic.store":
            addr, value = instr.operands
            w = _width(value.ty)
            self.load_into(R.RAX, addr)
            self.load_into(R.RCX, value)
            # SeqCst store needs the full fence `xchg` gives (PLAN §1.8:
            # "store SeqCst dung xchg"); every M5 atomic op is SeqCst.
            self.ops.append(("xchg", w, R.RAX, R.RCX))
            return
        if op in ("atomic.rmw.add", "atomic.rmw.sub"):
            addr, value = instr.operands
            w = _width(value.ty)
            self.load_into(R.RAX, addr)
            self.load_into(R.RCX, value)
            if op == "atomic.rmw.sub":
                self.ops.append(("neg_not", "neg", w, R.RCX))
            self.ops.append(("lock_xadd", w, R.RAX, R.RCX))  # old value ends up in RCX
            self.store_from(R.RCX, instr)
            return
        if op == "atomic.cas":
            addr, expected, new = instr.operands
            w = _width(expected.ty)
            # `cmpxchg`'s comparison operand is *architecturally* rax --
            # the address has to live somewhere else (rdx), or loading
            # `expected` into rax would stomp it first.
            self.load_into(R.RDX, addr)
            self.load_into(R.RAX, expected)
            self.load_into(R.RCX, new)
            self.ops.append(("lock_cmpxchg", w, R.RDX, R.RCX))
            self.store_from(R.RAX, instr)  # rax now holds the memory's actual old value either way
            return
        if op == "fence":
            self.ops.append(("mfence",))
            return
        if op == "syscall":
            self._emit_syscall(instr)
            return
        raise CodegenError("instruction '{}' is not lowered to native code in M5".format(op))

    _SYSCALL_REGS = (R.RDI, R.RSI, R.RDX, R.R10, R.R8, R.R9)  # abi.md §5: the 4th arg goes in r10, not rcx

    def _emit_syscall(self, instr):
        nr, a, b, c, d, e, f = instr.operands
        self.load_into(R.RAX, nr)
        for reg, value in zip(self._SYSCALL_REGS, (a, b, c, d, e, f)):
            self.load_into(reg, value)
        self.ops.append(("syscall",))
        self.store_from(R.RAX, instr)

    def _emit_temp_bump(self, instr):
        """`temp_alloc($n)` (memory.md §1.2): bump `r14` by `n` bytes
        (already checked by `lower.py` to be a compile-time constant,
        a multiple of 16) and return the *old* cursor. The fast path
        is 5 register-only instructions (mirroring memory.md's own
        asm sketch); the cold path -- taken only when the bump would
        cross the arena's currently-committed end -- calls
        `__axp_arena_grow` (a hand-written, non-AXP function `link.py`
        places like `_start`) to `mprotect` more of it in, 2 MiB at a
        time. `rax`/`rcx`/`rdx`/`rdi` are all safe to clobber freely
        here with no save/restore of their own: `temp_bump` is in
        `liveness.py`'s `_CALL_LIKE`, so the allocator never lets a
        general-pool value's live range cross this instruction at all
        (exactly the same reasoning that already makes a real `call`
        safe to clobber caller-saved registers around). The *old*
        cursor is the one value that does need to survive the cold
        call -- stashed on the stack (`sub rsp,16` keeps 16-byte
        alignment at the nested `call`, not a pushed odd register),
        since it is not a value this tier's regalloc knows about at
        all, only this one instruction's own hand-written sequence."""
        n = instr.operands[0].value
        resume_lbl = self.fresh_label("tempbump_resume")
        self.ops.append(("mov_rr", 8, R.RAX, R.R14))                 # rax = old cursor (the result)
        self.ops.append(("mov_rr", 8, R.RDX, R.RAX))
        self.ops.append(("alu_imm", "add", 8, R.RDX, n))              # rdx = new cursor
        self.ops.append(("load", 8, R.RCX, R.R15, TEMP_CTX_COMMIT_END_OFFSET, False))
        self.ops.append(("alu", "cmp", 8, R.RDX, R.RCX))
        self.ops.append(("jcc", "be", resume_lbl))                    # fast path: new cursor already committed
        self.ops.append(("alu_imm", "sub", 8, R.RSP, 16))
        self.ops.append(("store", 8, R.RSP, 0, R.RAX))
        self.ops.append(("mov_rr", 8, R.RDI, R.RDX))                  # arg: the cursor value that must become committed
        self.ops.append(("call", ARENA_GROW_NAME))
        self.ops.append(("load", 8, R.RAX, R.RSP, 0, False))
        self.ops.append(("alu_imm", "add", 8, R.RSP, 16))
        self.ops.append(("mov_rr", 8, R.RDX, R.RAX))
        self.ops.append(("alu_imm", "add", 8, R.RDX, n))
        self.ops.append(("label", resume_lbl))
        self.ops.append(("mov_rr", 8, R.R14, R.RDX))
        self.store_from(R.RAX, instr)

    def _emit_temp_poison(self, instr):
        """`temp { }`'s own exit-time `0xDD` fill (memory.md §8,
        lower.py's `_emit_cleanup`): a real `call` to `__axp_temp_poison`
        (`link.py`), not inlined here, since `temp_poison` is in
        `liveness.py`'s `_CALL_LIKE` precisely so the allocator keeps the
        saved-cursor operand (read again right after by the
        `temp_cursor_set` that follows) out of the caller-saved pool
        across it -- the same reasoning `temp_bump`'s own cold-path call
        already relies on, just unconditional here instead of behind a
        fast-path check."""
        self.load_into(R.RDI, instr.operands[0])       # start = the saved cursor
        self.ops.append(("mov_rr", 8, R.RSI, R.R14))     # end = the current (not yet restored) cursor
        self.ops.append(("call", TEMP_POISON_NAME))

    def _emit_div(self, instr, op):
        w = _width(instr.ty)
        if w not in (4, 8):
            raise CodegenError("{}-bit division is not lowered to native code in M4".format(w * 8))
        self.load_into(R.RAX, instr.operands[0])
        self.load_into(R.RCX, instr.operands[1])
        if op in ("sdiv", "srem"):
            self.ops.append(("cdq", w))
            self.ops.append(("div", "idiv", w, R.RCX))
        else:
            self.ops.append(("mov_imm", R.RDX, 0))
            self.ops.append(("div", "div", w, R.RCX))
        self.store_from(R.RAX if op in ("sdiv", "udiv") else R.RDX, instr)

    _ICMP_CC = {"eq": "e", "ne": "ne", "slt": "l", "sle": "le", "sgt": "g", "sge": "ge",
                "ult": "b", "ule": "be", "ugt": "a", "uge": "ae"}

    def _emit_icmp(self, instr, suffix):
        left, right = instr.operands
        w = _width(left.ty)
        self.load_into(R.RAX, left)
        self.load_into(R.RCX, right)
        self.ops.append(("alu", "cmp", w, R.RAX, R.RCX))
        self.ops.append(("setcc", self._ICMP_CC[suffix], R.RAX))
        self.store_from(R.RAX, instr)

    def _emit_convert(self, instr, op):
        """`store_from` already truncates to `instr.ty`'s own width, so
        the only thing this needs to get right is how the *source* is
        widened: `sext` must sign-extend from its actual declared
        width, never just reuse `load_into`'s always-unsigned load."""
        src = instr.operands[0]
        if op in ("bitcast", "ptrtoint", "inttoptr") or isinstance(src, ir.Const):
            self.load_into(R.RAX, src)  # a Const is already a correct 64-bit two's-complement value
        else:
            self.load_into(R.RAX, src, signed=(op == "sext"))
        self.store_from(R.RAX, instr)

    def _emit_fcmp(self, instr, cc):
        """`fcmp.{oeq,one,olt,ole,ogt,oge}` (ir.md's ordered float
        compares, M6 checkpoint 14): `ucomisd`/`ucomiss` sets ZF/PF/CF
        as if computing `a - b`, with *unordered* (either operand NaN)
        setting all three -- so `ogt`/`oge` map directly onto `seta`/
        `setae` (CF=0 is exactly "ordered and >="), and `olt`/`ole`
        get the same mapping by reversing the operand order (standard
        practice: `olt(a,b) == ogt(b,a)`, and reversing still reports
        `false` on NaN as it must). `oeq`/`one` need a *second* flag
        (PF) ANDed/ORed in -- `sete`+`setnp` / `setne`+`setp` -- since
        no single x86 condition code alone expresses "equal AND
        ordered" or "not-equal OR unordered"."""
        left, right = instr.operands
        w = _width(left.ty)
        self.load_float_into(R.XMM_SCRATCH_A, left)
        self.load_float_into(R.XMM_SCRATCH_B, right)
        if cc in ("ogt", "oge"):
            self.ops.append(("ucomis", w, R.XMM_SCRATCH_A, R.XMM_SCRATCH_B))
            self.ops.append(("setcc", "a" if cc == "ogt" else "ae", R.RAX))
        elif cc in ("olt", "ole"):
            self.ops.append(("ucomis", w, R.XMM_SCRATCH_B, R.XMM_SCRATCH_A))  # reversed -- see docstring
            self.ops.append(("setcc", "a" if cc == "olt" else "ae", R.RAX))
        elif cc in ("oeq", "one"):
            self.ops.append(("ucomis", w, R.XMM_SCRATCH_A, R.XMM_SCRATCH_B))
            if cc == "oeq":
                self.ops.append(("setcc", "e", R.RAX))
                self.ops.append(("setcc", "np", R.RCX))
                self.ops.append(("alu", "and", 1, R.RAX, R.RCX))
            else:
                self.ops.append(("setcc", "ne", R.RAX))
                self.ops.append(("setcc", "p", R.RCX))
                self.ops.append(("alu", "or", 1, R.RAX, R.RCX))
        else:
            raise CodegenError("float comparison 'fcmp.{}' is not lowered in M6".format(cc))
        self.store_from(R.RAX, instr)

    def _emit_float_convert(self, instr, op):
        """`sitofp`/`fptosi`/`fpext`/`fptrunc` (M6 checkpoint 14).
        `uitofp`/`fptoui` (unsigned int <-> float) are carried
        forward: x86-64 has no single-instruction unsigned form before
        AVX-512's `cvtusi2sd`, and the signed-comparison-and-branch
        workaround is not worth building before anything needs it."""
        src = instr.operands[0]
        if op == "sitofp":
            w = _width(instr.ty)
            self.load_into(R.RAX, src)
            self.ops.append(("cvtsi2s", w, R.XMM_SCRATCH_A, R.RAX))
            self.store_float_from(R.XMM_SCRATCH_A, instr)
        elif op == "fptosi":
            w = _width(src.ty)
            self.load_float_into(R.XMM_SCRATCH_A, src)
            self.ops.append(("cvttsi2s", w, R.RAX, R.XMM_SCRATCH_A))
            self.store_from(R.RAX, instr)
        else:  # fpext (f32 -> f64) / fptrunc (f64 -> f32)
            src_w = _width(src.ty)
            self.load_float_into(R.XMM_SCRATCH_A, src)
            self.ops.append(("cvts2s", src_w, R.XMM_SCRATCH_A, R.XMM_SCRATCH_A))
            self.store_float_from(R.XMM_SCRATCH_A, instr)

    def _load_args_into_regs(self, args):
        """Move every call argument into its ABI register. On this
        (naive) tier a plain sequential loop is always safe: every
        value lives in its own, never-aliased stack slot, so writing
        one ABI register can never clobber another argument's source.
        `SSAFuncCodegen` overrides this: once two values can share a
        location (a register, or a spill slot another value also
        uses), the same sequential loop becomes a parallel-copy
        hazard (argument i's source can itself be the very register
        argument j < i just got overwritten with) and needs real
        `parallel_copy.sequentialize` resolution instead. Float
        arguments (M6 checkpoint 14) go in their own, separate
        `XMM_ARG_REGS` sequence -- an int and a float argument never
        compete for the same physical register, so they need no
        parallel-copy treatment even on the real SSA tier (see
        `SSAFuncCodegen`'s own override)."""
        int_args = [a for a in args if a.ty not in ir.FLOAT_TYPES]
        float_args = [a for a in args if a.ty in ir.FLOAT_TYPES]
        for reg, arg in zip(R.ARG_REGS, int_args):
            self.load_into(reg, arg)
        for reg, arg in zip(R.XMM_ARG_REGS, float_args):
            self.load_float_into(reg, arg)

    def _emit_call(self, instr):
        callee = self.name_map[instr.attrs["callee"]]
        args = instr.operands[1:]
        int_n = sum(1 for a in args if a.ty not in ir.FLOAT_TYPES)
        float_n = len(args) - int_n
        if int_n > len(R.ARG_REGS) or float_n > len(R.XMM_ARG_REGS):
            raise CodegenError("more than {} integer or {} float call arguments are not lowered in M6".format(
                len(R.ARG_REGS), len(R.XMM_ARG_REGS)))
        self._load_args_into_regs(args)
        self.ops.append(("call", callee))
        if instr.ty is not None and instr.ty != "void":
            if instr.ty in ir.FLOAT_TYPES:
                self.store_float_from(R.XMM_RETURN_REG, instr)
            else:
                self.store_from(R.RETURN_REG, instr)

    def _emit_call_indirect(self, instr):
        """`call.indirect` (M9 self-host checkpoint: closures/function
        values) -- the callee is a runtime *value* (`instr.operands[0]`,
        loaded the same way any other pointer-typed value is via
        `load_into`'s new `ir.Global` case, or a value read back out
        of a variable that held one), never a fixed symbol name, so
        this cannot reuse `_emit_call`'s own `self.name_map[...]`
        lookup at all. The callee address is pushed onto the stack
        before `_load_args_into_regs` runs and popped right before the
        `call` itself -- `_load_args_into_regs` (either tier) never
        touches the stack pointer on its own, confirmed by reading
        both, so this push/pop pair is never disturbed by anything in
        between, and nets zero change to `rsp`'s own 16-byte alignment
        at the call."""
        self.load_into(R.RAX, instr.operands[0])
        self.ops.append(("push", R.RAX))
        args = instr.operands[1:]
        int_n = sum(1 for a in args if a.ty not in ir.FLOAT_TYPES)
        float_n = len(args) - int_n
        if int_n > len(R.ARG_REGS) or float_n > len(R.XMM_ARG_REGS):
            raise CodegenError("more than {} integer or {} float call arguments are not lowered in M9".format(
                len(R.ARG_REGS), len(R.XMM_ARG_REGS)))
        self._load_args_into_regs(args)
        self.ops.append(("pop", R.RAX))
        self.ops.append(("call_reg", R.RAX))
        if instr.ty is not None and instr.ty != "void":
            if instr.ty in ir.FLOAT_TYPES:
                self.store_float_from(R.XMM_RETURN_REG, instr)
            else:
                self.store_from(R.RETURN_REG, instr)

    def _emit_intrinsic(self, instr):
        if instr.attrs["name"] != "print":
            raise CodegenError("intrinsic '{}' is not lowered to native code in M4".format(instr.attrs["name"]))
        data = instr.attrs["bytes"]
        label = self.rodata.intern(data)
        self.ops.append(("mov_imm", R.RAX, 1))      # sys_write
        self.ops.append(("mov_imm", R.RDI, 1))       # fd 1
        self.ops.append(("lea_rip", R.RSI, label))
        self.ops.append(("mov_imm", R.RDX, len(data)))
        self.ops.append(("syscall",))

    def _emit_terminator(self, term):
        op = term.op
        if op == "br":
            self._emit_edge_copy(term.attrs["target"], term.attrs["args"])
            self.ops.append(("jmp", term.attrs["target"].label))
            return
        if op == "cbr":
            self.load_into(R.RAX, term.operands[0])
            self.ops.append(("alu_imm", "cmp", 1, R.RAX, 0))
            true_lbl = self.fresh_label("cbr_true")
            self.ops.append(("jcc", "ne", true_lbl))
            self._emit_edge_copy(term.attrs["f_target"], term.attrs["f_args"])
            self.ops.append(("jmp", term.attrs["f_target"].label))
            self.ops.append(("label", true_lbl))
            self._emit_edge_copy(term.attrs["t_target"], term.attrs["t_args"])
            self.ops.append(("jmp", term.attrs["t_target"].label))
            return
        if op == "ret":
            if term.operands:
                v = term.operands[0]
                if v.ty in ir.FLOAT_TYPES:
                    self.load_float_into(R.XMM_RETURN_REG, v)
                else:
                    self.load_into(R.RETURN_REG, v)
            if self.func.attrs.get("err_type") is not None:
                self.ops.append(("clc",))  # abi.md §3: CF=0 signals success
            self.ops.append(("leave",))
            self.ops.append(("ret",))
            return
        if op == "ret.err":
            self.load_into(R.RETURN_REG, term.operands[0])
            self.ops.append(("stc",))  # abi.md §3: CF=1 signals an error, E in rax
            self.ops.append(("leave",))
            self.ops.append(("ret",))
            return
        if op == "call.err":
            self._emit_call_err(term)
            return
        if op == "musttail":
            self._emit_musttail(term)
            return
        if op == "unreachable":
            self.ops.append(("int3",))
            return
        if op == "panic":
            self._emit_panic(term)
            return
        raise CodegenError("terminator '{}' is not lowered to native code in M5".format(op))

    def _emit_panic(self, term):
        """`panic($msg)` (semantics.md §9): the message is a compile-
        time constant (`lower.py` requires a string literal), interned
        into `.rodata` with a `"panic: "` prefix and a trailing
        newline added here -- `__axp_panic` (`link.py`, placed like
        `_start`/`__axp_arena_grow`) just writes whatever `(ptr, len)`
        it is handed to stderr, prints its own return address in hex,
        and calls `exit_group(134)`; it never returns, so nothing
        needs to follow this `call` in the block."""
        data = b"panic: " + term.attrs["bytes"] + b"\n"
        label = self.rodata.intern(data)
        self.ops.append(("lea_rip", R.RDI, label))
        self.ops.append(("mov_imm", R.RSI, len(data)))
        self.ops.append(("call", PANIC_NAME))

    def _emit_musttail(self, term):
        """A guaranteed tail call: restore *our* frame first (`leave`,
        exactly as an ordinary `ret` would), then `jmp` into the callee
        instead of `call`-ing it, so the callee's own eventual `ret`
        returns straight to whoever called *us* -- no new return
        address is ever pushed."""
        callee = self.name_map[term.operands[0].name]
        args = term.operands[1:]
        if len(args) > len(R.ARG_REGS):
            raise CodegenError("more than {} call arguments are not lowered in M5".format(len(R.ARG_REGS)))
        self._load_args_into_regs(args)
        self.ops.append(("leave",))
        self.ops.append(("tailjmp", callee))

    def _emit_call_err(self, term):
        """abi.md §3-4: `call` then `jc` *immediately* after it, with
        nothing else emitted in between (the result -- T on the
        success path, E on the error path -- is already in `rax` per
        §2/§3, exactly where each arm's edge copy below reads it from)."""
        callee = self.name_map[term.operands[0].name]
        args = term.operands[1:]
        if len(args) > len(R.ARG_REGS):
            raise CodegenError("more than {} call arguments are not lowered in M5".format(len(R.ARG_REGS)))
        self._load_args_into_regs(args)
        self.ops.append(("call", callee))
        err_lbl = self.fresh_label("callerr_err")
        self.ops.append(("jcc", "b", err_lbl))  # JC/JB share one opcode: CF=1
        self._emit_edge_copy_with_result(term.attrs["ok_target"], term.attrs["ok_args"])
        self.ops.append(("jmp", term.attrs["ok_target"].label))
        self.ops.append(("label", err_lbl))
        self._emit_edge_copy_with_result(term.attrs["err_target"], term.attrs["err_args"])
        self.ops.append(("jmp", term.attrs["err_target"].label))

    def _emit_edge_copy_with_result(self, target, extra_args):
        self.store_from(R.RETURN_REG, target.params[0])
        for value, param in zip(extra_args, target.params[1:]):
            if param.ty in ir.FLOAT_TYPES:
                self.load_float_into(R.XMM_SCRATCH_A, value)
                self.store_float_from(R.XMM_SCRATCH_A, param)
            else:
                self.load_into(R.RAX, value)
                self.store_from(R.RAX, param)

    def _emit_edge_copy(self, target, args):
        for value, param in zip(args, target.params):
            if param.ty in ir.FLOAT_TYPES:
                self.load_float_into(R.XMM_SCRATCH_A, value)
                self.store_float_from(R.XMM_SCRATCH_A, param)
            else:
                self.load_into(R.RAX, value)
                self.store_from(R.RAX, param)


# --------------------------------------------------------------- rodata --
class Rodata:
    """String-literal pool (elf.md §4): one copy per distinct byte
    string, in first-occurrence order, named `__axp_str$<n>`."""

    def __init__(self):
        self._label_of = {}
        self.entries = []  # [(label, bytes)], in first-occurrence order

    def intern(self, data):
        if data in self._label_of:
            return self._label_of[data]
        label = "__axp_str${}".format(len(self.entries))
        self._label_of[data] = label
        self.entries.append((label, data))
        return label


# --------------------------------------------------- assembling one function --
def _patch_rel32(data, offset, value):
    data = bytearray(data)
    data[offset:offset + 4] = struct.pack("<i", value)
    return bytes(data)


def _encode_one(op, local_offset, label_offsets, fixups_out):
    kind = op[0]
    if kind == "mov_imm":
        return E.mov_imm64(op[1], op[2])
    if kind == "mov_rr":
        return E.mov_rr(op[1], op[2], op[3])
    if kind == "load":
        _, w, dst, base, disp, signed = op
        return E.mov_load(w, dst, E.Mem(base, disp), signed=signed)
    if kind == "store":
        _, w, base, disp, src = op
        return E.mov_store(w, E.Mem(base, disp), src)
    if kind == "lea_mem":
        _, dst, base, disp = op
        data, _patch = E.lea(8, dst, E.Mem(base, disp))
        return data
    if kind == "lea_rip":
        _, dst, label = op
        data, patch = E.lea(8, dst, E.RipMem(0))
        fixups_out.append((local_offset + patch, "rip", label))
        return data
    if kind == "ldmxcsr":
        _, label = op
        data, patch = E.ldmxcsr(E.RipMem(0))
        fixups_out.append((local_offset + patch, "rip", label))
        return data
    if kind == "ldmxcsr_mem":
        _, base, disp = op
        data, _patch = E.ldmxcsr(E.Mem(base, disp))
        return data
    if kind == "stmxcsr_mem":
        _, base, disp = op
        data, _patch = E.stmxcsr(E.Mem(base, disp))
        return data
    if kind == "movs_load_rbp":
        _, w, xmm_dst, base, disp = op
        data, _patch = E.movs_load(w, xmm_dst, E.Mem(base, disp))
        return data
    if kind == "movs_load_rip":
        _, w, xmm_dst, label = op
        data, patch = E.movs_load(w, xmm_dst, E.RipMem(0))
        fixups_out.append((local_offset + patch, "rip", label))
        return data
    if kind == "movs_store_rbp":
        _, w, base, disp, xmm_src = op
        data, _patch = E.movs_store(w, E.Mem(base, disp), xmm_src)
        return data
    if kind == "s_binop":
        _, sop, w, xmm_dst, xmm_src = op
        return E.s_binop_rr(sop, w, xmm_dst, xmm_src)
    if kind == "sqrts":
        _, w, xmm_dst, xmm_src = op
        return E.sqrts_rr(w, xmm_dst, xmm_src)
    if kind == "andp":
        _, w, xmm_dst, xmm_src = op
        return E.andp_rr(w, xmm_dst, xmm_src)
    if kind == "rounds":
        _, mode, w, xmm_dst, xmm_src = op
        return E.rounds_rr(mode, w, xmm_dst, xmm_src)
    if kind == "ucomis":
        _, w, xmm_a, xmm_b = op
        return E.ucomis_rr(w, xmm_a, xmm_b)
    if kind == "xorp_rr":
        _, w, xmm_dst, xmm_src = op
        return E.xorp_rr(w, xmm_dst, xmm_src)
    if kind == "cvtsi2s":
        _, w, xmm_dst, gpr_src = op
        return E.cvtsi2s_rr(w, xmm_dst, gpr_src)
    if kind == "cvttsi2s":
        _, w, gpr_dst, xmm_src = op
        return E.cvttsi2s_rr(w, gpr_dst, xmm_src)
    if kind == "cvts2s":
        _, src_w, xmm_dst, xmm_src = op
        return E.cvts2s_rr(src_w, xmm_dst, xmm_src)
    if kind == "alu":
        _, aop, w, dst, src = op
        return E.alu_rr(aop, w, dst, src)
    if kind == "alu_imm":
        _, aop, w, dst, imm = op
        return E.alu_imm32(aop, w, dst, imm)
    if kind == "neg_not":
        _, nop, w, dst = op
        return E.neg_or_not(nop, w, dst)
    if kind == "cdq":
        return E.cqo_cdq(op[1])
    if kind == "div":
        _, dop, w, divisor = op
        return E.div_or_idiv(dop, w, divisor)
    if kind == "shift":
        _, sop, w, dst = op
        return E.shift(sop, w, dst)
    if kind == "setcc":
        _, cc, dst8 = op
        return E.setcc(cc, dst8)
    if kind == "jmp":
        data, patch = E.jmp_rel32(0)
        rel = label_offsets.get(op[1], 0) - (local_offset + len(data))
        return _patch_rel32(data, patch, rel)
    if kind == "jcc":
        _, cc, target = op
        data, patch = E.jcc_rel32(cc, 0)
        rel = label_offsets.get(target, 0) - (local_offset + len(data))
        return _patch_rel32(data, patch, rel)
    if kind == "call":
        data, patch = E.call_rel32(0)
        fixups_out.append((local_offset + patch, "call", op[1]))
        return data
    if kind == "call_reg":
        # Near indirect call (M9 self-host checkpoint: closures/
        # function values) -- the register already holds the absolute
        # target address, so unlike plain "call" this needs no fixup
        # at all, the same way any other register-operand instruction
        # doesn't.
        return E.call_r64(op[1])
    if kind == "tailjmp":
        # Resolved exactly like "call" (both need the target function's
        # text address, via the same `link.py` fixup machinery) -- only
        # the opcode differs (`jmp`, not `call`, see _emit_musttail).
        data, patch = E.jmp_rel32(0)
        fixups_out.append((local_offset + patch, "call", op[1]))
        return data
    if kind == "leave":
        return E.leave()
    if kind == "ret":
        return E.ret()
    if kind == "push":
        return E.push(op[1])
    if kind == "pop":
        return E.pop(op[1])
    if kind == "syscall":
        return E.syscall()
    if kind == "int3":
        return E.int3()
    if kind == "clc":
        return E.clc()
    if kind == "stc":
        return E.stc()
    if kind == "mfence":
        return E.mfence()
    if kind == "xchg":
        _, w, addr_reg, value_reg = op
        return E.xchg(w, E.Mem(addr_reg, 0), value_reg)
    if kind == "lock_xadd":
        _, w, addr_reg, value_reg = op
        return E.lock_xadd(w, E.Mem(addr_reg, 0), value_reg)
    if kind == "lock_cmpxchg":
        _, w, addr_reg, value_reg = op
        return E.lock_cmpxchg(w, E.Mem(addr_reg, 0), value_reg)
    raise CodegenError("unknown abstract op '{}'".format(kind))


def _label_offsets_pass(ops):
    offsets = {}
    length = 0
    for op in ops:
        if op[0] == "label":
            offsets[op[1]] = length
            continue
        length += len(_encode_one(op, length, {}, []))
    return offsets


def assemble_function(ops):
    """Returns `(bytes, fixups)`; `fixups` is `[(local_offset, kind,
    target)]` for `call`/`lea_rip` ops, which need addresses outside
    this function to resolve (see module docstring)."""
    label_offsets = _label_offsets_pass(ops)
    buf = bytearray()
    fixups = []
    for op in ops:
        if op[0] == "label":
            continue
        buf += _encode_one(op, len(buf), label_offsets, fixups)
    return bytes(buf), fixups


PROLOGUE_RBP_PUSH = ("push", R.RBP)


def compile_function(func, mangled_name, rodata, name_map):
    """IR `Function` -> `(bytes, fixups)`, fixups relative to the
    start of this function's own bytes. `name_map` resolves a `call`
    instruction's bare IR callee name to its mangled symbol."""
    if func.attrs.get("denormal_mode") is not None:
        raise CodegenError("'@denormal' is not lowered by the naive tier in M6 yet "
                            "(--naive-regalloc; the real SSA tier supports it)")
    frame = _build_frame(func)
    cg = FuncCodegen(func, mangled_name, frame, rodata, name_map)
    prologue = [
        ("push", R.RBP),
        ("mov_rr", 8, R.RBP, R.RSP),
    ]
    frame_size = frame.frame_size()
    if frame_size:
        prologue.append(("alu_imm", "sub", 8, R.RSP, frame_size))
    int_params = [p for p in func.entry.params if p.ty not in ir.FLOAT_TYPES]
    float_params = [p for p in func.entry.params if p.ty in ir.FLOAT_TYPES]
    for reg, param in zip(R.ARG_REGS, int_params):
        prologue.append(("store", _width(param.ty), R.RBP, frame.slot_offset[id(param)], reg))
    for reg, param in zip(R.XMM_ARG_REGS, float_params):
        prologue.append(("movs_store_rbp", _width(param.ty), R.RBP, frame.float_slot_offset[id(param)], reg))
    cg.ops = prologue
    cg.emit_function_body()
    return assemble_function(cg.ops)
