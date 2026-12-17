"""The AXP-IR verifier (ir.md §6). Runs after construction and after
every pass (ir.md §8: "Every pass must be deterministic" and the
verifier gates every stage in debug/CI builds).

Verifier failures are internal compiler bugs, not user-facing
diagnostics (a well-typed AXP program can never produce invalid IR,
same as a well-typed LLVM frontend never emits invalid LLVM IR) -- so
this raises `VerifyError` rather than going through diag.py.

Implements ir.md §6's checks 1-4, 6 and 8. Checks 5 (volatile ordering
across passes) and 7 (`musttail` scope placement) have nothing to
verify yet: M3 lowers neither `volatile`-reordering passes beyond
`simplify-cfg`/`const-fold`/`dce` (which are all volatile-safe by
construction, see passes/*.py) nor `musttail` (M9+). Both checks are
listed here as a reminder for when that lands.
"""

from bootstrap.axpc0.ir import ir


class VerifyError(Exception):
    pass


_ARITY = {
    "add": 2, "sub": 2, "mul": 2, "sdiv": 2, "udiv": 2, "srem": 2, "urem": 2,
    "and": 2, "or": 2, "xor": 2, "shl": 2, "lshr": 2, "ashr": 2, "neg": 1, "not": 1,
    "fadd": 2, "fsub": 2, "fmul": 2, "fdiv": 2, "fneg": 1,
    "trunc": 1, "zext": 1, "sext": 1, "fptrunc": 1, "fpext": 1,
    "sitofp": 1, "uitofp": 1, "fptosi": 1, "fptoui": 1, "bitcast": 1,
    "ptrtoint": 1, "inttoptr": 1,
    "load": 1, "store": 2, "gep": 2, "select": 3,
}


def verify_module(module):
    problems = []
    for func in module.functions:
        problems.extend(_verify_function(func))
    if problems:
        raise VerifyError("\n".join(problems))


def verify_function(func):
    problems = _verify_function(func)
    if problems:
        raise VerifyError("\n".join(problems))


def _verify_function(func):
    problems = []
    if not func.blocks:
        return ["@{}: function has no blocks".format(func.name)]
    ir.compute_preds(func)

    for b in func.blocks:
        problems.extend(_verify_block_shape(func, b))

    dominators = _compute_dominators(func)
    problems.extend(_verify_dominance(func, dominators))
    problems.extend(_verify_alloca_placement(func))
    problems.extend(_verify_branch_args(func))
    problems.extend(_verify_scope_balance(func))
    return problems


def _verify_block_shape(func, b):
    problems = []
    if not b.instrs:
        problems.append("@{}:{}: empty block (no terminator)".format(func.name, b.label))
        return problems
    for instr in b.instrs[:-1]:
        if instr.is_terminator():
            problems.append("@{}:{}: terminator '{}' is not the last instruction".format(
                func.name, b.label, instr.op))
    if not b.instrs[-1].is_terminator():
        problems.append("@{}:{}: block does not end in a terminator".format(func.name, b.label))
    return problems


def _verify_alloca_placement(func):
    problems = []
    for b in func.blocks:
        if b is func.entry:
            continue
        for instr in b.instrs:
            if instr.op == "alloca":
                problems.append("@{}:{}: 'alloca' outside the entry block".format(func.name, b.label))
    return problems


def _verify_branch_args(func):
    problems = []
    for b in func.blocks:
        term = b.terminator()
        if term is None:
            continue
        # call.err's own result (T on the ok edge, E on the err edge) is
        # delivered through each target's *own* params[0], set up directly
        # by the lowering that built it (lower.py), never through this
        # edge's `args` list -- so the arity/type check below only applies
        # to params[1:] for those two edges (ir.md §3's own carve-out for
        # how error-union results reach their successor blocks).
        implicit_result_edges = set()
        if term.op == "call.err":
            implicit_result_edges = {id(term.attrs["ok_target"]), id(term.attrs["err_target"])}
        for target, args in ir.successors(b):
            params = target.params
            if id(target) in implicit_result_edges:
                params = params[1:]
            if len(args) != len(params):
                problems.append(
                    "@{}:{} -> {}: {} argument(s) passed, block expects {}".format(
                        func.name, b.label, target.label, len(args), len(params)))
                continue
            for arg, param in zip(args, params):
                if _value_type(arg) != param.ty:
                    problems.append(
                        "@{}:{} -> {}: argument type {} does not match param type {}".format(
                            func.name, b.label, target.label, _value_type(arg), param.ty))
        if term.op == "call.err":
            if "ok_target" not in term.attrs or "err_target" not in term.attrs:
                problems.append("@{}:{}: call.err missing a successor edge".format(func.name, b.label))
            # Note: a target's params[0] (the call's own result -- see
            # the implicit_result_edges handling above) can legitimately
            # be *absent* once DCE removes a result nothing ever reads
            # (e.g. `f() catch $e { ... }` used only for its side
            # effect); that is not a verification failure, just an
            # empty params list, which codegen.py and interp.py both
            # have to check for too.
    return problems


def _value_type(v):
    return v.ty


def _compute_dominators(func):
    """Standard iterative dominator algorithm (Cooper/Harvey/Kennedy),
    correct for both reducible and irreducible CFGs, which a fixed-
    point iteration always is regardless of block visitation order --
    the only determinism requirement (determinism.md) is that this
    function itself never depends on hash-container order, and it does
    not: `func.blocks` is already in deterministic construction order."""
    blocks = func.blocks
    entry = func.entry
    index = {b: i for i, b in enumerate(blocks)}
    doms = {entry: {entry}}
    all_set = set(blocks)
    for b in blocks:
        if b is not entry:
            doms[b] = set(all_set)
    changed = True
    while changed:
        changed = False
        for b in blocks:
            if b is entry:
                continue
            if not b.preds:
                new = {b}
            else:
                new = None
                for p in b.preds:
                    new = set(doms[p]) if new is None else (new & doms[p])
                new = (new or set()) | {b}
            if new != doms[b]:
                doms[b] = new
                changed = True
    return doms


def _verify_dominance(func, doms):
    problems = []
    # def_block[value] = block that defines it (BlockParam or Instr).
    def_block = {}
    for b in func.blocks:
        for p in b.params:
            def_block[id(p)] = b
        for instr in b.instrs:
            if instr.ty is not None:
                def_block[id(instr)] = b

    reachable = {b for b in func.blocks if b is func.entry or b.preds}
    for b in func.blocks:
        if b not in reachable:
            continue
        for instr in b.instrs:
            for use in ir.all_operands(instr):
                if isinstance(use, (ir.Const, ir.Global)):
                    continue
                def_b = def_block.get(id(use))
                if def_b is None:
                    continue
                if def_b not in doms.get(b, ()):
                    problems.append(
                        "@{}:{}: use of a value defined in '{}', which does not dominate it".format(
                            func.name, b.label, def_b.label))
    return problems


def _verify_scope_balance(func):
    """ir.md §6.6. No M3 lowering emits `scope_enter`/`scope_exit` yet
    (defer/using/temp land with the runtime in M6), so in practice this
    always finds an empty stack everywhere; it is still real code, not
    a stub, so it is ready the day those constructs start emitting
    those markers."""
    problems = []
    visited = {}

    def walk(b, stack):
        key = (b, tuple(stack))
        if key in visited:
            return
        visited[key] = True
        local_stack = list(stack)
        for instr in b.instrs:
            if instr.op == "scope_enter":
                local_stack.append(instr.attrs.get("id"))
            elif instr.op == "scope_exit":
                if not local_stack or local_stack[-1] != instr.attrs.get("id"):
                    problems.append(
                        "@{}:{}: scope_exit({}) does not match the innermost open scope".format(
                            func.name, b.label, instr.attrs.get("id")))
                else:
                    local_stack.pop()
        term = b.terminator()
        if term is not None and term.op in ("ret", "ret.err", "unreachable", "musttail"):
            if local_stack:
                problems.append(
                    "@{}:{}: {} scopes left open on exit via '{}'".format(
                        func.name, b.label, len(local_stack), term.op))
        for target, _args in ir.successors(b):
            walk(target, local_stack)

    walk(func.entry, [])
    return problems
