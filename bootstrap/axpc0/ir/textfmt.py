"""The AXP-IR text format (ir.md §5) -- the printer only, for M3.

**Scope.** ir.md §5 asks for a format that "parses back to an
identical in-memory form". M3 ships the printer (used by `axp ir`
to show lowered IR, and by the `ir-interp` test stage to check that
printing the same module twice gives byte-identical output -- the
determinism half of round-tripping); the parser is deferred to
whichever backend milestone first needs hand-written `.ir` fixtures
to drive without going through the AST lowerer (M4+). Until then,
every test exercises the pipeline through `lower.py`, not through
re-parsed text, so a parser would not yet pull its own weight.

Display names are plain auto-numbered `%v0, %v1, ...` in construction
order (entry's own parameters first, then each block's params and
instructions in order) rather than names derived from the source
variable (which ir.md §5's own example uses for readability) --
simpler to keep collision-free across an entire function, and the
mapping from a source `$name` back to its temporaries is secondary
for a printer whose main consumers are debugging output and the
determinism check, not a human reading hand-optimised IR.
"""

from bootstrap.axpc0.ir import ir


def print_module(module):
    return "\n\n".join(print_function(f) for f in module.functions) + ("\n" if module.functions else "")


def print_function(func):
    namer = _assign_names(func)
    params = ", ".join("%{}: {}".format(namer[id(func.entry.params[i])], ty)
                        for i, ty in enumerate(func.param_types))
    ret = func.return_type
    lines = ["func @{}({}) -> {} {{".format(func.name, params, ret)]
    for b in func.blocks:
        lines.append(_block_header(namer, b))
        for instr in b.instrs:
            lines.append("  " + _instr_line(namer, instr))
    lines.append("}")
    return "\n".join(lines)


def _assign_names(func):
    namer = {}
    counter = [0]

    def give(v):
        if id(v) in namer:
            return
        namer[id(v)] = "v{}".format(counter[0])
        counter[0] += 1

    for p in func.entry.params:
        give(p)
    for b in func.blocks:
        if b is func.entry:
            continue
        for p in b.params:
            give(p)
    for b in func.blocks:
        for instr in b.instrs:
            if instr.ty is not None and instr.ty != "void":
                give(instr)
    return namer


def _block_header(namer, b):
    if not b.params:
        return "{}:".format(b.label)
    params = ", ".join("%{}: {}".format(namer[id(p)], p.ty) for p in b.params)
    return "{}({}):".format(b.label, params)


def _fv(namer, v):
    if isinstance(v, ir.Const):
        if v.ty in ir.FLOAT_TYPES:
            return repr(float(v.value))
        return str(v.value)
    if isinstance(v, ir.Global):
        return "@" + v.name
    return "%" + namer[id(v)]


def _args(namer, values):
    return ", ".join(_fv(namer, v) for v in values)


def _dest(namer, instr):
    if instr.ty is None or instr.ty == "void":
        return ""
    return "%{} = ".format(namer[id(instr)])


def _instr_line(namer, instr):
    op = instr.op
    if op == "alloca":
        return "{}alloca size={} align={}".format(_dest(namer, instr), instr.attrs["size"], instr.attrs["align"])
    if op == "load":
        return "{}load {}, {} align={}".format(
            _dest(namer, instr), instr.ty, _fv(namer, instr.operands[0]), instr.attrs.get("align", 1))
    if op == "store":
        addr, value = instr.operands
        return "store {}, {} align={}".format(_fv(namer, value), _fv(namer, addr), instr.attrs.get("align", 1))
    if op == "gep":
        return "{}gep {}, {}".format(_dest(namer, instr), _fv(namer, instr.operands[0]), instr.attrs["offset"])
    if op == "call":
        return "{}call @{}({})".format(_dest(namer, instr), instr.attrs["callee"], _args(namer, instr.operands[1:]))
    if op == "call.intrinsic":
        return "call.intrinsic \"{}\"({!r})".format(instr.attrs["name"], instr.attrs["bytes"])
    if op == "br":
        return "br {}({})".format(instr.attrs["target"].label, _args(namer, instr.attrs["args"]))
    if op == "cbr":
        return "cbr {}, {}({}), {}({})".format(
            _fv(namer, instr.operands[0]),
            instr.attrs["t_target"].label, _args(namer, instr.attrs["t_args"]),
            instr.attrs["f_target"].label, _args(namer, instr.attrs["f_args"]))
    if op == "switch":
        cases = ", ".join("{}: {}({})".format(v, tgt.label, _args(namer, a)) for v, tgt, a in instr.attrs["cases"])
        return "switch {}, default {}({}) [{}]".format(
            _fv(namer, instr.operands[0]), instr.attrs["default"].label,
            _args(namer, instr.attrs["default_args"]), cases)
    if op == "ret":
        return "ret" if not instr.operands else "ret {}".format(_fv(namer, instr.operands[0]))
    if op == "ret.err":
        return "ret.err {}".format(_fv(namer, instr.operands[0]))
    if op == "unreachable":
        return "unreachable"
    if op == "call.err":
        callee_and_args = _args(namer, instr.operands)
        return "call.err {} ok {}({}) err {}({})".format(
            callee_and_args, instr.attrs["ok_target"].label, _args(namer, instr.attrs["ok_args"]),
            instr.attrs["err_target"].label, _args(namer, instr.attrs["err_args"]))
    if op == "select":
        c, a, b_ = instr.operands
        return "{}select {}, {}, {}".format(_dest(namer, instr), _fv(namer, c), _fv(namer, a), _fv(namer, b_))
    flags = " ".join(sorted(k for k, v in instr.attrs.items() if v is True))
    return "{}{}{} {}".format(_dest(namer, instr), op, (" " + flags) if flags else "", _args(namer, instr.operands))
