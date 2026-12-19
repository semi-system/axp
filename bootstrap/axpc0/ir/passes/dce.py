"""Dead code elimination (ir.md §8: "Always (M3)"). Two sweeps, run to
a fixed point together since removing one can expose the other:

1. Instructions with no side effect and an unused result (a plain
   mark-sweep from every terminator and every side-effecting op:
   `store`, `call`, `call.intrinsic`, `call.err`).
2. Block parameters nothing reads, together with the matching
   argument at every incoming edge -- the cleanup `builder.py`'s
   simplified trivial-phi removal doesn't attempt (its own docstring
   says as much).

Membership in the `live` id-set is only ever tested, never iterated,
when deciding what survives (determinism.md): the surviving order is
always the original, already-deterministic `block.instrs`/`block.params`
order, filtered, not an order derived from the set itself.
"""

from bootstrap.axpc0.ir import ir

_SIDE_EFFECTS = {"store", "call", "call.indirect", "call.intrinsic", "call.err",
                  "atomic.store", "atomic.rmw.add", "atomic.rmw.sub", "atomic.cas", "fence", "syscall",
                  "temp_bump",  # mutates the arena cursor even when its own result is unused
                  "temp_cursor_set",  # `temp { }`'s own r14 restore on exit; has no result to keep it live
                  "temp_poison",  # fills reset temp memory with 0xDD; has no result to keep it live either
                  "heap_alloc",  # must still run even if its own pointer result goes unused (a leak, not DCE's job to flag)
                  "heap_free",  # mutates the heap side table; has no result to keep it live either
                  "set_mxcsr",  # mutates real CPU state; has no result to keep it live either
                  "scope_enter", "scope_exit"}  # structural markers verify.py's ScopeBalance needs intact


def run(func):
    changed = False
    while True:
        a = _dce_instrs(func)
        b = _dce_params(func)
        if not (a or b):
            break
        changed = True
    return changed


def _dce_instrs(func):
    live = set()
    worklist = []

    def mark(v):
        if id(v) not in live:
            live.add(id(v))
            worklist.append(v)

    edges_into = {b: [] for b in func.blocks}
    param_index = {}
    for b in func.blocks:
        for i, p in enumerate(b.params):
            param_index[id(p)] = i
        for target, args in ir.successors(b):
            edges_into[target].append(args)

    for b in func.blocks:
        for instr in b.instrs:
            if instr.is_terminator() or instr.op in _SIDE_EFFECTS:
                mark(instr)
    while worklist:
        item = worklist.pop()
        if isinstance(item, ir.BlockParam):
            # A live block parameter's value comes from whichever
            # argument every predecessor's edge passes at its index,
            # not from "operands" on the param itself -- those values
            # need to stay live too.
            idx = param_index[id(item)]
            for args in edges_into[item.block]:
                if idx < len(args):
                    mark(args[idx])
            continue
        if not isinstance(item, ir.Instr):
            continue
        for use in ir.all_operands(item):
            if isinstance(use, (ir.Const, ir.Global)):
                continue
            mark(use)

    changed = False
    for b in func.blocks:
        kept = [i for i in b.instrs if i.is_terminator() or id(i) in live]
        if len(kept) != len(b.instrs):
            changed = True
        b.instrs = kept
    return changed


def _dce_params(func):
    live = set()
    for b in func.blocks:
        for instr in b.instrs:
            for use in ir.all_operands(instr):
                if isinstance(use, ir.BlockParam):
                    live.add(id(use))

    edges_into = {b: [] for b in func.blocks}
    # A call.err target's own params[0] is its implicit result (the
    # verifier's `implicit_result_edges`, and codegen.py/interp.py
    # both assume index 0 is always that result, never a regular,
    # reindexable param) -- it must survive even if nothing reads it,
    # or removing it in isolation would shift every *other* param at
    # that target down by one without the targets' own `call.err`
    # knowing to stop treating the new index 0 as a regular value.
    implicit_result_params = set()
    for b in func.blocks:
        term = b.terminator()
        if term is not None and term.op == "call.err":
            for target in (term.attrs["ok_target"], term.attrs["err_target"]):
                if target.params:
                    implicit_result_params.add(id(target.params[0]))
    for b in func.blocks:
        for target, args in ir.successors(b):
            edges_into[target].append(args)

    changed = False
    for b in func.blocks:
        if b is func.entry:
            continue  # the function's own parameters are never pruned
        dead_idx = [i for i, p in enumerate(b.params)
                    if id(p) not in live and id(p) not in implicit_result_params]
        if not dead_idx:
            continue
        changed = True
        for i in reversed(dead_idx):
            del b.params[i]
            for args in edges_into[b]:
                if i < len(args):
                    del args[i]
    return changed
