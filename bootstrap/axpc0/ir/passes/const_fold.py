"""Constant folding (ir.md §8: "Always (M3)"). Folds an instruction
whose operands are all `Const` by running it through the interpreter's
own `_execute` -- one definition of "what this op computes" shared by
both, instead of a second, divergent copy of the same arithmetic.

Folding is skipped, not approximated, whenever evaluation itself
raises (division by zero, mainly): that case is a trap
(semantics.md §7), and a trap must still happen at the point the
program reaches it at runtime, not disappear at compile time.
"""

from bootstrap.axpc0.ir import ir
from bootstrap.axpc0.ir import interp as _interp

_NOT_FOLDABLE = {
    "alloca", "global_addr", "load", "store", "gep", "call", "call.indirect", "call.intrinsic", "call.err",
    "br", "cbr", "switch", "ret", "ret.err", "unreachable", "select", "musttail",
    "atomic.load", "atomic.store", "atomic.rmw.add", "atomic.rmw.sub", "atomic.cas", "fence", "syscall",
    "temp_bump", "temp_cursor_get", "temp_cursor_set", "temp_poison", "scope_enter", "scope_exit",
    "heap_alloc", "heap_free", "str_addr", "get_mxcsr", "set_mxcsr",
}


def run(func):
    changed = False
    for b in func.blocks:
        for instr in list(b.instrs):
            if instr.op in _NOT_FOLDABLE or instr.ty is None or instr.ty == "void":
                continue
            if not instr.operands or not all(isinstance(o, ir.Const) for o in instr.operands):
                continue
            try:
                value = _interp._execute(None, instr, {})
            except Exception:
                continue
            folded = ir.Const(instr.ty, value)
            ir.replace_all_uses(func, instr, folded)
            instr.block.instrs.remove(instr)
            changed = True
    return changed
