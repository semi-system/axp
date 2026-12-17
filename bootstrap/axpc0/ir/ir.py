"""AXP-IR core data model (docs/spec/ir.md), M3 subset.

Architecture-independent: every backend (M4+) consumes this. An
`Instr` with a non-void `ty` **is** the SSA value its result defines --
there is no separate Value wrapper -- so a def-use edge is just one
Python object reference inside another instruction's `operands`. This
mirrors how LLVM unifies `Instruction` and `Value`, and avoids a
pointless indirection layer in a bootstrap implementation.

Scalar IR types only (ir.md §2's `v128/v256/v512` vector and `m*` mask
types land with SIMD in M8; `atomic.*` ops land with M5). `bool` is
represented as `i8` holding 0/1 (types.md: `bool` is 1 byte), so no
separate 1-bit type is needed -- `icmp`/`fcmp` results and branch
conditions are plain `i8`.
"""

IR_TYPES = ("i8", "i16", "i32", "i64", "f32", "f64", "ptr", "void")

INT_TYPES = ("i8", "i16", "i32", "i64")
FLOAT_TYPES = ("f32", "f64")

# Instructions whose result is produced in every reachable block of a
# well-formed function -- i.e. everything that is not a terminator.
# `musttail` (M5): a guaranteed tail call (PLAN §1.8's `return become`)
# -- it has no successor edges of its own; control passes to the
# callee, which returns directly to *our* caller.
TERMINATORS = ("br", "cbr", "switch", "ret", "ret.err", "call.err", "unreachable", "musttail", "panic")
# `panic` (semantics.md §9) has no successor edges of its own, same as
# `unreachable` -- it never returns (writes a message + a return
# address to stderr, then `exit_group(134)`), and deliberately does
# *not* unwind (ScopeBalance's own exit-point list, ir/verify.py,
# does not include it on purpose: an open `temp`/`defer` scope at a
# `panic` site is correct, not a verifier error).


class Instr:
    """One instruction. `ty` is the result type, or None for an
    instruction with no result (store, br, cbr, ret, scope_enter/exit,
    assume...). `operands` are other `Instr`/`BlockParam`/`Const`/
    `Global` objects (the def-use edges); `attrs` holds op-specific
    immediate data (flags, field offsets, callee, branch targets...)."""

    __slots__ = ("op", "ty", "operands", "attrs", "block", "name")

    def __init__(self, op, ty, operands=(), attrs=None):
        self.op = op
        self.ty = ty
        self.operands = list(operands)
        self.attrs = attrs if attrs is not None else {}
        self.block = None   # set by BasicBlock.append
        self.name = None    # display name, assigned deterministically by textfmt

    def is_terminator(self):
        return self.op in TERMINATORS

    def __repr__(self):
        return "<Instr {} : {}>".format(self.op, self.ty)


class BlockParam:
    """A basic-block parameter -- this IR's stand-in for a phi node
    (ir.md §1)."""

    __slots__ = ("ty", "block", "name")

    def __init__(self, ty, name=None):
        self.ty = ty
        self.block = None
        self.name = name

    def __repr__(self):
        return "<BlockParam {} : {}>".format(self.name, self.ty)


class Const:
    """An immediate integer, float or null-pointer constant."""

    __slots__ = ("ty", "value")

    def __init__(self, ty, value):
        self.ty = ty
        self.value = value

    def __repr__(self):
        return "<Const {} {}>".format(self.ty, self.value)


class Global:
    """A reference to `@name` -- a function or a module-level static."""

    __slots__ = ("ty", "name")

    def __init__(self, ty, name):
        self.ty = ty
        self.name = name

    def __repr__(self):
        return "<Global @{} : {}>".format(self.name, self.ty)


class BasicBlock:
    """`params` take the place of phi nodes (ir.md §1). `instrs[-1]`
    must be a terminator once the block is finished. `preds` is filled
    in by `ir.py:compute_preds` after construction, for the verifier
    and the interpreter -- not maintained incrementally during
    Braun-style construction, where predecessors are implicit in the
    branch instructions of blocks already built."""

    __slots__ = ("label", "params", "instrs", "sealed", "preds", "func")

    def __init__(self, label):
        self.label = label
        self.params = []
        self.instrs = []
        self.sealed = False   # SSA-construction bookkeeping (builder.py); meaningless afterwards
        self.preds = []       # list[BasicBlock], filled by compute_preds
        self.func = None

    def append(self, instr):
        instr.block = self
        self.instrs.append(instr)
        return instr

    def terminator(self):
        return self.instrs[-1] if self.instrs and self.instrs[-1].is_terminator() else None

    def __repr__(self):
        return "<BasicBlock {}>".format(self.label)


class Function:
    """`param_types` are the entry block's own params (ir.md: a
    function's parameters live in its entry block like any other
    block's). `return_type` is `void` for a function with no return
    value, or the success type `T` for a function whose AXP type is
    `T|E` -- the error type `E`, when present, is `attrs["err_type"]`
    (ir.md §3: error unions are carried as a terminator shape,
    `call.err`/`ret.err`, not as a type a value can have)."""

    __slots__ = ("name", "param_types", "param_names", "return_type", "blocks", "attrs")

    def __init__(self, name, param_types, param_names, return_type, attrs=None):
        self.name = name
        self.param_types = param_types
        self.param_names = param_names
        self.return_type = return_type
        self.blocks = []
        self.attrs = attrs if attrs is not None else {}

    @property
    def entry(self):
        return self.blocks[0]

    def block(self, label):
        for b in self.blocks:
            if b.label == label:
                return b
        return None

    def __repr__(self):
        return "<Function @{}>".format(self.name)


class Global_Decl:
    """A module-level static (`static $name: T = ...;`). Kept separate
    from `Global` (the *reference*) the same way `Function` is kept
    separate from a call's callee reference."""

    __slots__ = ("name", "ty", "size", "align", "init")

    def __init__(self, name, ty, size, align, init):
        self.name = name
        self.ty = ty
        self.size = size
        self.align = align
        self.init = init  # bytes of length `size`, or None for zero-init (.bss)


class Module:
    """One whole-program compilation unit (ir.md §1: "the whole program
    is one compilation unit, so no linker is needed"). Both lists are
    kept in a single deterministic order: sorted by mangled name, since
    the frontend's multi-file `Collect` pass does not (yet) track a
    meaningful single global declaration order across files."""

    __slots__ = ("functions", "globals")

    def __init__(self):
        self.functions = []  # list[Function], sorted by name
        self.globals = []    # list[Global_Decl], sorted by name

    def function(self, name):
        for f in self.functions:
            if f.name == name:
                return f
        return None


def compute_preds(func):
    """Fills in `BasicBlock.preds` from the branch instructions. Called
    once construction is finished (builder.py), and again by any pass
    that changes the CFG."""
    for b in func.blocks:
        b.preds = []
    for b in func.blocks:
        for target, _args in _successors(b):
            target.preds.append(b)


def _successors(block):
    """`[(target_block, arg_list)]` for the block's terminator, or []
    for `ret`/`ret.err`/`unreachable`."""
    term = block.terminator()
    if term is None:
        return []
    if term.op == "br":
        return [(term.attrs["target"], term.attrs["args"])]
    if term.op == "cbr":
        return [(term.attrs["t_target"], term.attrs["t_args"]),
                (term.attrs["f_target"], term.attrs["f_args"])]
    if term.op == "switch":
        out = [(term.attrs["default"], term.attrs["default_args"])]
        for _value, target, args in term.attrs["cases"]:
            out.append((target, args))
        return out
    if term.op == "call.err":
        return [(term.attrs["ok_target"], term.attrs["ok_args"]),
                (term.attrs["err_target"], term.attrs["err_args"])]
    return []


def successors(block):
    return _successors(block)


def replace_all_uses(func, old, new):
    """Every pass that eliminates a value (const-fold, DCE's block-param
    pruning, ...) needs this: rewrite every operand and every
    branch/call.err argument list that refers to `old` so it refers to
    `new` instead."""
    for b in func.blocks:
        for instr in b.instrs:
            instr.operands = [new if o is old else o for o in instr.operands]
            for key in ("args", "t_args", "f_args", "default_args", "ok_args", "err_args"):
                if key in instr.attrs:
                    instr.attrs[key] = [new if a is old else a for a in instr.attrs[key]]
            if "cases" in instr.attrs:
                instr.attrs["cases"] = [
                    (v, tgt, [new if a is old else a for a in args]) for v, tgt, args in instr.attrs["cases"]]


def all_operands(instr):
    """Every value `instr` uses, including branch/call.err arguments
    that live in `attrs` rather than `operands` -- the single thing
    the verifier, DCE and the interpreter all need to know about an
    instruction's uses, regardless of its shape."""
    ops = list(instr.operands)
    if instr.op == "br":
        ops.extend(instr.attrs["args"])
    elif instr.op == "cbr":
        ops.extend(instr.attrs["t_args"])
        ops.extend(instr.attrs["f_args"])
    elif instr.op == "switch":
        ops.extend(instr.attrs["default_args"])
        for _value, _target, args in instr.attrs["cases"]:
            ops.extend(args)
    elif instr.op == "call.err":
        ops.extend(instr.attrs["ok_args"])
        ops.extend(instr.attrs["err_args"])
    return ops
