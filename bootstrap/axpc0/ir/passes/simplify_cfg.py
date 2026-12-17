"""Basic CFG simplification (ir.md §8: "Always (M3)"). Two transforms
only -- the heavier ones (jump threading, CFG simplification with a
`cmov` cost model) are explicitly M7 work in the same table:

1. Drop blocks unreachable from the entry block.
2. Merge a block into its one and only predecessor when that
   predecessor's only successor is this block -- substituting the
   block's own parameters with the `br`'s arguments and splicing its
   instructions straight into the predecessor, removing the `br`.

`lower.py`'s control-flow lowering always creates a dedicated
header/merge/exit block per construct, so even the most ordinary
program is full of these single-predecessor, single-successor hops;
this pass is what turns that back into the shape a human (or the
`ir-interp` test stage's printed output) would actually write by
hand.
"""

from bootstrap.axpc0.ir import ir


def run(func):
    changed = False
    changed |= _remove_unreachable(func)
    changed |= _merge_blocks(func)
    return changed


def _remove_unreachable(func):
    reachable = {func.entry}
    worklist = [func.entry]
    while worklist:
        b = worklist.pop()
        for target, _args in ir.successors(b):
            if target not in reachable:
                reachable.add(target)
                worklist.append(target)
    kept = [b for b in func.blocks if b in reachable]
    changed = len(kept) != len(func.blocks)
    func.blocks = kept
    return changed


def _merge_blocks(func):
    changed = False
    progress = True
    while progress:
        progress = False
        ir.compute_preds(func)
        for b in func.blocks:
            if b is func.entry or len(b.preds) != 1:
                continue
            pred = b.preds[0]
            succs = ir.successors(pred)
            term = pred.terminator()
            if term is None or term.op != "br" or len(succs) != 1 or succs[0][0] is not b:
                continue
            args = term.attrs["args"]
            subst = {id(p): a for p, a in zip(b.params, args)}
            pred.instrs.remove(term)
            for instr in b.instrs:
                instr.operands = [subst.get(id(o), o) for o in instr.operands]
                for key in ("args", "t_args", "f_args", "default_args", "ok_args", "err_args"):
                    if key in instr.attrs:
                        instr.attrs[key] = [subst.get(id(a), a) for a in instr.attrs[key]]
                if "cases" in instr.attrs:
                    instr.attrs["cases"] = [
                        (v, tgt, [subst.get(id(a), a) for a in a2]) for v, tgt, a2 in instr.attrs["cases"]]
                instr.block = pred
                pred.instrs.append(instr)
            func.blocks.remove(b)
            changed = True
            progress = True
            break
    return changed
