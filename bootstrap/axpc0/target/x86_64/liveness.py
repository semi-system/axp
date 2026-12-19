"""SSA-aware liveness and live intervals for `regalloc.py` (PLAN §4's
"Linear Scan RegAlloc (SSA, Wimmer-Franz)").

**What "SSA-aware" buys here, and what it does not.** Liveness is
computed directly on the CFG (ir.md's own block/edge structure, no
mem2reg-style lowering needed first): a branch's own arguments count
as uses at the *predecessor's* exit, and a block's params count as
defs at its *entry* -- precisely Wimmer-Franz's treatment of block
arguments as the SSA equivalent of phi operands. What this module
does *not* do is split a value's live range around "holes" (points
where the SSA value is live again after a gap with no intervening
use) -- each value gets one contiguous `[start, end]` interval,
computed as the outermost bound of every block/position where it is
actually live. That is strictly conservative (a real hole-free
interval is always a *subset* of this one), never unsafe: nothing
else can be allocated the same register anywhere inside `[start,
end]`, so a register holding this value is never at risk of being
reused while the value is still needed, even on the (unexploited)
iterations where it briefly wasn't. The cost is purely one of
quality -- more register pressure than a hole-splitting allocator
would see -- not of correctness.
"""

from bootstrap.axpc0.ir import ir


class Interval:
    __slots__ = ("value", "start", "end", "crosses_call")

    def __init__(self, value, start, end, crosses_call):
        self.value = value
        self.start = start
        self.end = end
        self.crosses_call = crosses_call

    def __repr__(self):
        return "Interval({!r}, {}, {}, call={})".format(self.value, self.start, self.end, self.crosses_call)


_CALL_LIKE = ("call", "call.indirect", "call.err", "syscall", "musttail", "temp_bump", "temp_poison",
              "heap_alloc", "heap_free")
# `call.indirect` (M9 self-host checkpoint: closures/function values)
# clobbers every caller-saved register exactly like a plain `call`
# does -- confirmed to be the real bug (not just a theoretical gap)
# by a native-tier mismatch: a value the register allocator left in a
# caller-saved register across an indirect call got silently
# overwritten by `_emit_call_indirect`'s own internal use of that
# same register for the callee address/arguments.
# `temp_bump` (M6's r14 bump allocator) has a cold path that calls
# `__axp_arena_grow` internally (codegen_ssa.py/codegen.py's own
# emission for it); any value live across it must be just as
# unavailable in the caller-saved pool as it would be across a real
# `call`, even though that internal call never appears as its own IR
# instruction. `temp_poison` (M6 checkpoint 6) always calls
# `__axp_temp_poison` internally, unconditionally (not just on a cold
# path) -- the saved cursor it takes as its operand is also read again
# right after by the `temp_cursor_set` that follows it, so it must
# survive this call too.


def split_critical_edges(func):
    """An edge `(pred, succ)` is critical when `pred` has more than one
    successor *and* `succ` has more than one predecessor: inserting a
    parallel-copy resolution at either end would then also run on the
    other edge(s) that end share, corrupting them. Splits every such
    edge by inserting a fresh block on it (`br`-only, single
    predecessor and successor), so `regalloc_codegen.py` always has a
    safe, edge-private place to put copies. Must run before
    `liveness.py`'s own analysis sees the function, since it changes
    the CFG (and is itself safe to run on `lower.py`'s already-
    verified IR: a new, empty, single-entry single-exit block cannot
    change what's live anywhere)."""
    changed = True
    while changed:
        changed = False
        ir.compute_preds(func)
        pred_count = {b: len(b.preds) for b in func.blocks}
        for b in list(func.blocks):
            succs = ir.successors(b)
            if len(succs) <= 1:
                continue
            for idx, (target, args) in enumerate(succs):
                if pred_count.get(target, 0) <= 1:
                    continue
                _insert_edge_block(func, b, target, args, idx)
                changed = True
                break
            if changed:
                break


def _insert_edge_block(func, pred, target, args, succ_index):
    # A plain pass-through block: it owns no params of its own, so the
    # pred -> edge_block edge trivially needs no copies, and it simply
    # forwards the real `args` on to `target` -- the edge that *does*
    # carry the resolution code codegen later inserts, now safely
    # private to this one edge (edge_block has exactly one
    # predecessor and one successor).
    label = "{}.{}.critedge".format(pred.label, target.label)
    edge_block = ir.BasicBlock(label)
    edge_block.func = func
    func.blocks.append(edge_block)
    edge_block.instrs.append(ir.Instr("br", None, (), {"target": target, "args": list(args)}))

    # `ir.successors()` always yields (t_target, f_target) / (ok_target,
    # err_target) in that fixed order, so `succ_index` alone (0 or 1)
    # says which attrs slot this edge is -- no need to also compare
    # block identity, which would be ambiguous anyway if both slots
    # happened to point at the same block.
    term = pred.terminator()
    if term.op == "cbr":
        if succ_index == 0:
            term.attrs["t_target"], term.attrs["t_args"] = edge_block, []
        else:
            term.attrs["f_target"], term.attrs["f_args"] = edge_block, []
    elif term.op == "call.err":
        if succ_index == 0:
            term.attrs["ok_target"], term.attrs["ok_args"] = edge_block, []
        else:
            term.attrs["err_target"], term.attrs["err_args"] = edge_block, []
    else:
        raise RuntimeError("unexpected multi-successor terminator '{}'".format(term.op))


def number_positions(func):
    """`(positions, block_start, block_end)`: `positions[instr_or_param]`
    is a global position; every block's own params share its
    `block_start`. Deterministic by construction (`func.blocks` is
    already in deterministic order)."""
    positions = {}
    block_start = {}
    block_end = {}
    pos = 0
    for b in func.blocks:
        block_start[b] = pos
        for p in b.params:
            positions[id(p)] = pos
        for instr in b.instrs:
            positions[id(instr)] = pos
            pos += 1
        block_end[b] = pos - 1
    return positions, block_start, block_end


def _block_uses_and_defs(b):
    """`(uses, defs)`: `uses` is every value this block reads before any
    local redefinition of it (a value defined *and* used later in the
    same block does not count as a block-level "use" for the liveness
    equation, matching the standard per-block gen/kill formulation);
    `defs` is every value (including its own params) this block
    defines."""
    defs = set()
    uses = set()
    for p in b.params:
        defs.add(id(p))
    for instr in b.instrs:
        for use in ir.all_operands(instr):
            if isinstance(use, (ir.Const, ir.Global)):
                continue
            if id(use) not in defs:
                uses.add(id(use))
        if instr.ty is not None and instr.ty != "void":
            defs.add(id(instr))
    return uses, defs


def compute_liveness(func):
    """`(live_in, live_out)`, each `{block: set(id(value))}`. Standard
    iterative backward dataflow to a fixed point -- correct for any
    CFG shape, reducible or not, since each set only ever grows and is
    bounded by the number of values in the function."""
    uses = {}
    defs = {}
    for b in func.blocks:
        uses[b], defs[b] = _block_uses_and_defs(b)

    live_in = {b: set() for b in func.blocks}
    live_out = {b: set() for b in func.blocks}
    changed = True
    while changed:
        changed = False
        for b in func.blocks:
            new_out = set()
            for target, args in ir.successors(b):
                new_out |= live_in[target]
                for arg in args:
                    if not isinstance(arg, (ir.Const, ir.Global)):
                        new_out.add(id(arg))
            new_in = uses[b] | (new_out - defs[b])
            if new_in != live_in[b] or new_out != live_out[b]:
                live_in[b] = new_in
                live_out[b] = new_out
                changed = True
    return live_in, live_out


def build_intervals(func):
    """Returns `(intervals, by_id)`: `intervals` is every value's
    `Interval` (deterministic order: definition order, i.e. entry's
    params, then each block's own params and instructions in order);
    `by_id` maps `id(value) -> Interval` for lookups during
    allocation/codegen."""
    positions, block_start, block_end = number_positions(func)
    live_in, live_out = compute_liveness(func)

    value_of = {}  # id(value) -> the value object itself
    start = {}
    end = {}

    def touch(value, pos):
        vid = id(value)
        value_of[vid] = value
        if vid not in start or pos < start[vid]:
            start[vid] = pos
        if vid not in end or pos > end[vid]:
            end[vid] = pos

    def def_of(value):
        return positions[id(value)]

    for b in func.blocks:
        for p in b.params:
            touch(p, def_of(p))
        for instr in b.instrs:
            if instr.ty is not None and instr.ty != "void":
                touch(instr, def_of(instr))
            for use in ir.all_operands(instr):
                if not isinstance(use, (ir.Const, ir.Global)):
                    touch(use, positions[id(instr)])
        for vid in live_in[b]:
            touch(value_of[vid], block_start[b])
        for vid in live_out[b]:
            touch(value_of[vid], block_end[b])

    call_positions = sorted(
        positions[id(instr)] for b in func.blocks for instr in b.instrs if instr.op in _CALL_LIKE)

    def crosses_a_call(s, e):
        lo, hi = 0, len(call_positions)
        while lo < hi:
            mid = (lo + hi) // 2
            if call_positions[mid] < s:
                lo = mid + 1
            else:
                hi = mid
        return lo < len(call_positions) and s <= call_positions[lo] <= e

    intervals = []
    for b in func.blocks:
        for p in b.params:
            vid = id(p)
            intervals.append(Interval(p, start[vid], end[vid], crosses_a_call(start[vid], end[vid])))
        for instr in b.instrs:
            if instr.ty is None or instr.ty == "void":
                continue
            vid = id(instr)
            intervals.append(Interval(instr, start[vid], end[vid], crosses_a_call(start[vid], end[vid])))
    by_id = {id(iv.value): iv for iv in intervals}
    return intervals, by_id
