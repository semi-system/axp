"""The real register-allocated x86-64 codegen tier (PLAN §4's ISel +
linear-scan RegAlloc), built directly on top of `codegen.py`'s naive
tier rather than beside it: `SSAFuncCodegen` *subclasses*
`codegen.FuncCodegen` and overrides exactly the two hooks that decide
where a value's bits live (`load_into`/`store_from`) plus the two
that resolve a branch's block arguments (`_emit_edge_copy`/
`_emit_edge_copy_with_result`) -- every per-instruction translation
method in `codegen.py` (`add`, `icmp.*`, `call`, `atomic.*`, ...) is
inherited completely unchanged. That is deliberate: this tier's own
job is *only* "where does each value live", not "what instructions
does each IR op need" -- ISel already exists, this only adds RegAlloc
underneath it. See `liveness.py` and `regalloc.py` for the analysis
this consumes, and `parallel_copy.py` for why block-argument
resolution cannot just copy each argument one at a time the way the
naive tier's `_emit_edge_copy` does (two values can share a register
or a spill slot here; the naive tier's one-slot-per-value scheme
never could).

**Register-to-scratch, never register-in-place.** Every inherited
`codegen.py` method reads an operand via `load_into(SCRATCH, value)`
and writes a result via `store_from(SCRATCH, value)`, always through
`rax`/`rcx`/`rdx` (never a value's own allocated register) -- which
is exactly why those three registers (and `r10`, needed by
`syscall6`) are permanently excluded from `regalloc.py`'s pools
instead of being treated as allocatable-when-free: an operand that
still has uses *after* the current instruction must never be
overwritten in place, and routing every read/write through registers
the allocator never hands out sidesteps that question entirely rather
than having to answer it per instruction.
"""

from bootstrap.axpc0.ir import ir
from bootstrap.axpc0.target.x86_64 import codegen as naive
from bootstrap.axpc0.target.x86_64 import liveness
from bootstrap.axpc0.target.x86_64 import parallel_copy
from bootstrap.axpc0.target.x86_64 import regalloc
from bootstrap.axpc0.target.x86_64 import regs as R
from bootstrap.axpc0.target.x86_64.codegen import CodegenError, _width

COPY_SCRATCH = R.RAX
"""The scratch register `parallel_copy.sequentialize` uses as its
`temp_loc` to break parallel-copy cycles. It must be a register no
value can ever be *allocated*, or a value still live across the copy
(not itself one of the values being moved) could get silently
clobbered -- `R.RAX` (like `RCX`/`RDX`/`R10`) is permanently excluded
from both of `regalloc.py`'s pools for exactly this reason, and by the
time any edge copy, call-argument marshalling, or prologue placement
runs, nothing in this tier is relying on `RAX` still holding an
earlier result (every terminator that puts something meaningful in
`RAX` -- `call.err`'s result, a branch's own condition -- has already
consumed it via `store_from`/`cmp` before any copy resolution
starts)."""

SPILL_RELAY_SCRATCH = R.RCX
"""The scratch register an ordinary spill-to-spill move shuttles its
value through. This must be a register DIFFERENT from `COPY_SCRATCH`:
a cycle-break sequence is `temp := old_dst_1; dst_1 := src_1; ...;
dst_n := temp`, and `dst_1 := src_1` (one of the cycle's own middle
links, not some unrelated move) can itself be a plain spill-to-spill
transfer. If that transfer relayed through `COPY_SCRATCH` too, it
would silently overwrite the very value the cycle just saved there,
before the cycle's last move gets to read it back out -- caught via
`tests/run/regalloc_torture.axp`'s `swap_cycle` under
`--regalloc-limit=1` (where both cycle values are spilled), which
produced a wrong answer only at that limit, and nowhere else: with
either value in a register the cycle resolves as plain register moves
with no relay register involved at all."""


class _ImmediateLoc:
    """A move source that is a compile-time constant rather than a
    value with a home location -- see `_value_location`."""
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value


class SSAFrame:
    """Like `codegen.Frame`, but the per-value "slot" concept becomes
    spill slots (one per `regalloc.Spilled`, not one per SSA value --
    most values live in a register and need no stack space at all)
    sharing the same cursor-growing-downward-from-`rbp` scheme as
    `alloca`'s backing store."""

    def __init__(self):
        self.cursor = 0
        self.alloca_offset = {}
        self.spill_offset = {}
        self.float_slot_offset = {}  # id(value) -> rbp-relative offset, f32/f64 only (M6 checkpoint 14):
        # floats never enter regalloc.allocate's interval computation at all (see
        # SSAFuncCodegen's module docstring addendum), so they need their own slots here,
        # parallel to spill_offset rather than sharing it.
        self.mxcsr_offset = None  # rbp-relative offset of an 8-byte [saved | scratch] pair,
        # only when @denormal(fast|ieee) is present (M6 checkpoint 16) -- not tied to any
        # one SSA value, so it is its own field rather than living in one of the dicts above.

    def _bump(self, size, align):
        self.cursor += size
        self.cursor = (self.cursor + align - 1) // align * align
        return -self.cursor

    def alloc_alloca(self, instr):
        self.alloca_offset[id(instr)] = self._bump(max(1, instr.attrs["size"]), max(1, instr.attrs["align"]))

    def alloc_spill_slots(self, n):
        for i in range(n):
            self.spill_offset[i] = self._bump(8, 8)

    def alloc_float_slot(self, value):
        self.float_slot_offset[id(value)] = self._bump(8, 8)

    def alloc_mxcsr_slot(self):
        self.mxcsr_offset = self._bump(8, 8)

    def frame_size(self):
        return (self.cursor + 15) // 16 * 16


def _is_float_scalar(value):
    return value.ty in ir.FLOAT_TYPES


def _build_frame(func, num_slots):
    frame = SSAFrame()
    frame.alloc_spill_slots(num_slots)
    for p in func.entry.params:
        if _is_float_scalar(p):
            frame.alloc_float_slot(p)
    for b in func.blocks:
        if b is not func.entry:
            for p in b.params:
                if _is_float_scalar(p):
                    frame.alloc_float_slot(p)
        for instr in b.instrs:
            if instr.op == "alloca":
                frame.alloc_alloca(instr)
            elif instr.ty is not None and instr.ty != "void" and _is_float_scalar(instr):
                frame.alloc_float_slot(instr)
    if func.attrs.get("denormal_mode") is not None:
        frame.alloc_mxcsr_slot()
    return frame


class SSAFuncCodegen(naive.FuncCodegen):
    def __init__(self, func, mangled_name, frame, rodata, name_map, alloc, callee_saved_used):
        super().__init__(func, mangled_name, frame, rodata, name_map)
        self.alloc = alloc  # id(value) -> regalloc.InReg | regalloc.Spilled
        self.callee_saved_used = callee_saved_used  # sorted list of physical regs to save/restore

    # -- the only two value-location hooks ---------------------------
    def load_into(self, reg, value, signed=False):
        if isinstance(value, ir.Const):
            self.ops.append(("mov_imm", reg, value.value))
            return
        if isinstance(value, ir.Global):
            # Same as the naive tier's own `load_into` (M9 self-host
            # checkpoint: closures/function values) -- a function
            # value is never a candidate for `regalloc.py`'s pools in
            # the first place (there is no SSA *instruction* that
            # produces it to run liveness on), so it never reaches
            # `self.alloc` below at all.
            self.ops.append(("lea_rip", reg, self.name_map[value.name]))
            return
        loc = self.alloc[id(value)]
        if isinstance(loc, regalloc.InReg):
            if loc.reg != reg:
                self.ops.append(("mov_rr", 8, reg, loc.reg))
            return
        off = self.frame.spill_offset[loc.slot]
        self.ops.append(("load", _width(value.ty), reg, R.RBP, off, signed))

    def store_from(self, reg, dest_value):
        loc = self.alloc[id(dest_value)]
        if isinstance(loc, regalloc.InReg):
            if loc.reg != reg:
                self.ops.append(("mov_rr", 8, loc.reg, reg))
            return
        off = self.frame.spill_offset[loc.slot]
        self.ops.append(("store", _width(dest_value.ty), R.RBP, off, reg))

    # -- block-argument resolution: a real parallel copy -------------
    def _location_moves(self, args, params):
        """Integer/pointer block-argument moves only -- a float
        param/arg pair is skipped here and handled by the caller via
        a direct `load_float_into`/`store_float_from` pair instead
        (M6 checkpoint 14): a float value is never a candidate for
        `regalloc.py`'s pools (`self.alloc` has no entry for one), and
        since every float value owns its own never-reused stack slot,
        a plain sequential copy can never collide the way GP register
        reuse can -- exactly the reasoning the naive tier's own
        sequential argument loop already relies on."""
        moves = []
        for value, param in zip(args, params):
            if _is_float_scalar(param):
                continue
            dst_loc = self.alloc[id(param)]
            src_loc = self._value_location(value)
            moves.append((dst_loc, src_loc, _width(param.ty)))
        return moves

    def _copy_float_args(self, args, params):
        for value, param in zip(args, params):
            if _is_float_scalar(param):
                self.load_float_into(R.XMM_SCRATCH_A, value)
                self.store_float_from(R.XMM_SCRATCH_A, param)

    def _value_location(self, value):
        """A location for *any* operand. A `Const` gets a fresh
        `_ImmediateLoc` (never materialised into a real register up
        front): two different constant arguments in the very same
        parallel copy must never be confused with one another, which
        eagerly writing both into one shared scratch register would
        do (the second overwrites the first before the first's move
        actually runs) -- `parallel_copy.loc_key`'s identity fallback
        keeps every `_ImmediateLoc` distinct from every other one and
        from every real location."""
        if isinstance(value, ir.Const):
            return _ImmediateLoc(value.value)
        if isinstance(value, ir.Global):
            raise CodegenError("function values are not lowered to native code in M5")
        return self.alloc[id(value)]

    def _emit_moves(self, moves):
        temp = regalloc.InReg(COPY_SCRATCH)
        for dst, src, width in parallel_copy.sequentialize(moves, temp):
            self._emit_one_move(dst, src, width)

    def _emit_one_move(self, dst, src, width):
        if isinstance(src, _ImmediateLoc):
            if isinstance(dst, regalloc.InReg):
                self.ops.append(("mov_imm", dst.reg, src.value))
            else:
                self.ops.append(("mov_imm", COPY_SCRATCH, src.value))
                off = self.frame.spill_offset[dst.slot]
                self.ops.append(("store", width, R.RBP, off, COPY_SCRATCH))
            return
        if isinstance(dst, regalloc.InReg) and isinstance(src, regalloc.InReg):
            if dst.reg != src.reg:
                self.ops.append(("mov_rr", 8, dst.reg, src.reg))
            return
        if isinstance(dst, regalloc.InReg):
            off = self.frame.spill_offset[src.slot]
            self.ops.append(("load", width, dst.reg, R.RBP, off, False))
            return
        if isinstance(src, regalloc.InReg):
            off = self.frame.spill_offset[dst.slot]
            self.ops.append(("store", width, R.RBP, off, src.reg))
            return
        # spill -> spill: relay through SPILL_RELAY_SCRATCH, never
        # COPY_SCRATCH -- see SPILL_RELAY_SCRATCH's own docstring for
        # why those must be two different registers.
        src_off = self.frame.spill_offset[src.slot]
        dst_off = self.frame.spill_offset[dst.slot]
        self.ops.append(("load", width, SPILL_RELAY_SCRATCH, R.RBP, src_off, False))
        self.ops.append(("store", width, R.RBP, dst_off, SPILL_RELAY_SCRATCH))

    def _emit_edge_copy(self, target, args):
        self._copy_float_args(args, target.params)
        self._emit_moves(self._location_moves(args, target.params))

    def _emit_edge_copy_with_result(self, target, extra_args):
        # params[0] is call.err's own implicit result, already placed
        # in rax/eax by the call itself (abi.md §2/§3) -- commit it
        # through the normal store_from hook, then resolve the rest
        # (if any) as an ordinary parallel copy. (A float ok-arm is a
        # carry-forward, same as the naive tier's "ret.err": nothing
        # exercises that combination yet.)
        self.store_from(R.RETURN_REG, target.params[0])
        self._copy_float_args(extra_args, target.params[1:])
        self._emit_moves(self._location_moves(extra_args, target.params[1:]))

    # -- call-argument marshalling: also a parallel copy -------------
    def _load_args_into_regs(self, args):
        """Overrides `codegen.FuncCodegen`'s naive per-argument loop
        (safe there only because every value owns a never-aliased
        stack slot): here argument `i`'s source can itself be the ABI
        register argument `j < i` was just written into (e.g. two
        values swapped between `rdi`/`rsi` for a call), so this must
        go through the same `parallel_copy.sequentialize` resolution
        as a block-argument edge, with fixed ABI registers as the
        destinations instead of allocated locations. Float arguments
        (M6 checkpoint 14) go through `XMM_ARG_REGS` directly instead
        -- they are never a candidate for a GP location in the first
        place, so there is no register to collide with and no
        parallel-copy hazard to resolve."""
        int_args = [a for a in args if a.ty not in ir.FLOAT_TYPES]
        float_args = [a for a in args if a.ty in ir.FLOAT_TYPES]
        for reg, arg in zip(R.XMM_ARG_REGS, float_args):
            self.load_float_into(reg, arg)
        moves = []
        for reg, arg in zip(R.ARG_REGS, int_args):
            moves.append((regalloc.InReg(reg), self._value_location(arg), 8))
        self._emit_moves(moves)


def compile_function(func, mangled_name, rodata, name_map, regalloc_limit=None):
    """IR `Function` -> `(bytes, fixups)`, same contract as
    `codegen.compile_function`, built via real register allocation
    instead of the naive one-stack-slot-per-value tier.

    `regalloc_limit`, when given, shrinks both register pools down to
    their first N entries before allocating (`tools/regalloc_stress.py`
    / `driver.py`'s `--regalloc-limit`): real test fixtures rarely have
    more than 5-6 values live at once, so without this, spilling, the
    cycle-break path in `parallel_copy.py`, and fixed-register
    contention around `div`/`shift`/`syscall`/`call` would go almost
    entirely unexercised by the normal suite."""
    liveness.split_critical_edges(func)
    intervals, _by_id = liveness.build_intervals(func)
    general_pool, callee_pool = regalloc.GENERAL_POOL, regalloc.CALLEE_SAVED_POOL
    if regalloc_limit is not None:
        # Keep at least 1 register in each pool (an interval that
        # cannot be spilled -- there is none here, every interval is
        # spillable -- would need one; this just keeps the sweep from
        # degenerating into "every single value spills", which is
        # legal but not what a *targeted* stress run wants).
        general_pool = general_pool[:max(1, regalloc_limit)]
        callee_pool = callee_pool[:max(1, min(regalloc_limit, len(callee_pool)))]
    alloc, num_slots = regalloc.allocate(intervals, general_pool, callee_pool)
    frame = _build_frame(func, num_slots)

    callee_saved_used = sorted({loc.reg for loc in alloc.values()
                                 if isinstance(loc, regalloc.InReg) and loc.reg in regalloc.CALLEE_SAVED_POOL})

    cg = SSAFuncCodegen(func, mangled_name, frame, rodata, name_map, alloc, callee_saved_used)
    prologue = [("push", R.RBP), ("mov_rr", 8, R.RBP, R.RSP)]
    frame_size = frame.frame_size()
    if frame_size:
        prologue.append(("alu_imm", "sub", 8, R.RSP, frame_size))
    for reg in callee_saved_used:
        prologue.append(("push", reg))

    cg.ops = prologue
    # Incoming parameters arrive pinned to R.ARG_REGS; placing each
    # into its allocated home is exactly the same parallel-copy
    # problem as a call site's outgoing arguments (param i's home can
    # be the very ABI register param j < i just got moved out of), so
    # it goes through the same resolution rather than a naive
    # sequential `store_from` loop. Float params (M6 checkpoint 14)
    # arrive pinned to XMM_ARG_REGS instead and go straight to their
    # own dedicated stack slot -- never a candidate for `alloc`, so
    # never part of this parallel copy at all.
    int_params = [p for p in func.entry.params if p.ty not in ir.FLOAT_TYPES]
    float_params = [p for p in func.entry.params if p.ty in ir.FLOAT_TYPES]
    for reg, p in zip(R.XMM_ARG_REGS, float_params):
        cg.store_float_from(reg, p)
    param_moves = [(alloc[id(p)], regalloc.InReg(reg), 8)
                   for reg, p in zip(R.ARG_REGS, int_params)]
    cg._emit_moves(param_moves)
    # `@denormal(fast|ieee)` (M6 checkpoint 16, attributes.md §4): save
    # the caller's MXCSR, then set (`fast`) or clear (`ieee`) FTZ
    # (bit 15) + DAZ (bit 6) -- `0x8040` -- in a scratch copy, loaded
    # back via `ldmxcsr`. Placed after every parameter is already in
    # its own home, since this also uses `rax` as scratch (free again
    # by this point) and must run before the function body's own
    # first instruction either way.
    denormal_mode = func.attrs.get("denormal_mode")
    if denormal_mode is not None:
        off = frame.mxcsr_offset
        cg.ops.append(("stmxcsr_mem", R.RBP, off))
        cg.ops.append(("load", 4, R.RAX, R.RBP, off, False))
        if denormal_mode == "fast":
            cg.ops.append(("alu_imm", "or", 4, R.RAX, 0x8040))
        else:  # "ieee"
            cg.ops.append(("alu_imm", "and", 4, R.RAX, 0xFFFF7FBF))
        cg.ops.append(("store", 4, R.RBP, off + 4, R.RAX))
        cg.ops.append(("ldmxcsr_mem", R.RBP, off + 4))
    cg.epilogue_prefix = _epilogue_prefix_ops(callee_saved_used, frame.mxcsr_offset)
    _patch_terminators_for_epilogue(cg)
    cg.emit_function_body()
    return naive.assemble_function(cg.ops)


def _epilogue_prefix_ops(callee_saved_used, mxcsr_offset=None):
    """Spliced in before every `leave` (`_EpilogueOpsProxy`, below):
    callee-saved register restores, plus (M6 checkpoint 16) restoring
    the caller's own MXCSR when `@denormal` changed it on entry.
    `ldmxcsr` touches no GP register and no flag, so its position
    relative to the `pop`s is not load-bearing -- it only has to run
    before `leave` tears down the frame `mxcsr_offset` is relative to."""
    ops = []
    if mxcsr_offset is not None:
        ops.append(("ldmxcsr_mem", R.RBP, mxcsr_offset))
    ops += [("pop", reg) for reg in reversed(callee_saved_used)]
    return ops


class _EpilogueOpsProxy(list):
    """`codegen.FuncCodegen._emit_terminator` emits `leave`/`ret`
    directly; callee-saved registers this function actually used must
    be popped *before* `leave` (ir.md/abi.md's epilogue rule still
    allows `pop` after `clc`/`stc`, it just has to happen before the
    frame itself is torn down). Rather than duplicate
    `_emit_terminator`, this stands in for `cg.ops` and splices the
    pops in right before every `leave` (ordinary `ret`, `ret.err`, and
    `musttail` alike -- all three go through `leave`) -- every
    `append` lands on `self`, never on some other, now-detached list,
    so nothing emitted afterwards gets silently lost."""

    def __init__(self, initial, epilogue_prefix):
        super().__init__(initial)
        self.epilogue_prefix = epilogue_prefix

    def append(self, op):
        if op[0] == "leave" and self.epilogue_prefix:
            for prefix_op in self.epilogue_prefix:
                list.append(self, prefix_op)
        list.append(self, op)


def _patch_terminators_for_epilogue(cg):
    cg.ops = _EpilogueOpsProxy(cg.ops, cg.epilogue_prefix)
