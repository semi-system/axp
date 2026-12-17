"""SSA construction (ir.md §1): "SSA is built directly from the AST
with the algorithm of Braun et al. 2013 ... so no mem2reg pass is
needed." This is a direct implementation of that paper, with one
simplification spelled out below.

The paper's "phi node" is this IR's block parameter (ir.md §1), so
"inserting a phi" here means appending a `BlockParam` to a block and
then going back to give every already-emitted branch into that block
the right extra argument -- which is why the builder has to track,
for every block, the list of edges created into it so far
(`_edges[block] = [(pred_block, live_args_list), ...]`): a later call
to `_add_phi_operands` mutates those *same* list objects that the
predecessors' terminators already hold, instead of redoing them.

**Simplification vs. the paper:** trivial-phi removal here is a direct
full-function operand scan (`_replace_param`) rather than the paper's
worklist-based "check whether removing this one makes another phi
trivial too" closure. It still removes the common case (a block
parameter whose every incoming value is the same value), just not
transitively in one pass; anything left over is dead-code-eliminated
normally by the `dce` pass (ir.md §8) instead, which is harmless, only
slightly less tidy IR.
"""

from bootstrap.axpc0.ir import ir


class Builder:
    def __init__(self, func):
        self.func = func
        self.current = None
        self._current_def = {}    # (var, block) -> value
        self._incomplete = {}     # block -> {var: BlockParam}, only while unsealed
        self._edges = {}          # block -> [(pred_block, args_list)]
        self._var_types = {}      # var -> ir type string
        self._label_counts = {}   # base label -> how many times used so far

    # ------------------------------------------------------- blocks --
    def new_block(self, base_label):
        """Appends a numeric suffix on repeat use of the same base label
        (e.g. two `if` statements in one function each ask for
        "if.then") so every block label in a function is unique --
        required for the text format (ir.md §5) to round-trip, since
        blocks are named by bare label there, not by object identity."""
        n = self._label_counts.get(base_label, 0)
        self._label_counts[base_label] = n + 1
        label = base_label if n == 0 else "{}.{}".format(base_label, n)
        b = ir.BasicBlock(label)
        b.func = self.func
        self.func.blocks.append(b)
        self._edges[b] = []
        return b

    def set_block(self, block):
        self.current = block

    def seal_block(self, block):
        pending = self._incomplete.pop(block, None)
        if pending:
            # Deterministic order: insertion order of the dict, which is
            # the order each variable was first read inside this block.
            for var, param in pending.items():
                self._add_phi_operands(var, param, block)
        block.sealed = True

    def is_terminated(self, block=None):
        block = block or self.current
        return block.terminator() is not None

    # --------------------------------------------------------- vars --
    def declare_var(self, var, ty):
        self._var_types[var] = ty

    def write_var(self, var, block, value):
        self._current_def[(var, block)] = value

    def read_var(self, var, block=None):
        block = block or self.current
        key = (var, block)
        if key in self._current_def:
            return self._current_def[key]
        return self._read_var_recursive(var, block)

    def _read_var_recursive(self, var, block):
        if not block.sealed:
            param = ir.BlockParam(self._var_types[var], var)
            block.params.append(param)
            param.block = block
            self._incomplete.setdefault(block, {})[var] = param
            value = param
        else:
            edges = self._edges.get(block, [])
            if len(edges) == 1:
                value = self.read_var(var, edges[0][0])
            elif len(edges) == 0:
                # Unreachable block (e.g. a loop-exit nobody breaks to).
                # There is no real value here; a zero keeps construction
                # total instead of needing an "undef" sentinel type.
                value = ir.Const(self._var_types[var], 0)
            else:
                param = ir.BlockParam(self._var_types[var], var)
                block.params.append(param)
                param.block = block
                self.write_var(var, block, param)  # breaks read cycles (Braun §2.3)
                value = self._add_phi_operands(var, param, block)
        self.write_var(var, block, value)
        return value

    def _add_phi_operands(self, var, param, block):
        for pred, args in self._edges.get(block, []):
            args.append(self.read_var(var, pred))
        return self._try_remove_trivial(param, block)

    def _try_remove_trivial(self, param, block):
        edges = self._edges.get(block, [])
        if param not in block.params:
            return param  # already replaced by an earlier, overlapping call
        idx = block.params.index(param)
        same = None
        for _pred, args in edges:
            if idx >= len(args):
                continue
            v = args[idx]
            if v is param:
                continue
            if same is None:
                same = v
            elif v is not same:
                return param  # genuinely needed: at least two distinct inputs
        if same is None:
            same = param
        if same is not param:
            self._replace_param(param, same, block)
        return same

    def _replace_param(self, param, value, block):
        idx = block.params.index(param)
        del block.params[idx]
        for _pred, args in self._edges.get(block, []):
            if idx < len(args):
                del args[idx]

        # Mutate every arg list *in place* (`lst[i] = ...`), never
        # rebind it to a freshly built list: construction is still
        # live (this can run mid-way through resolving some *other*
        # block's phis, nested through `_add_phi_operands`), and
        # `self._edges` holds the exact same list objects that these
        # `attrs["args"]`/etc. entries do. Rebinding (`instr.attrs[key]
        # = [...]`) would silently detach `self._edges`'s copy from
        # the one the terminator instruction actually prints/uses --
        # a real bug caught by `tests/run/loops.axp`, where a `break`
        # inside a `while` made an outer `for`'s own loop variable
        # trivial-phi-collapse mid-construction and desync exactly
        # this way.
        def fix_inplace(lst):
            for i, v in enumerate(lst):
                if v is param:
                    lst[i] = value

        for b in self.func.blocks:
            for instr in b.instrs:
                fix_inplace(instr.operands)
                for key in ("args", "t_args", "f_args", "default_args", "ok_args", "err_args"):
                    if key in instr.attrs:
                        fix_inplace(instr.attrs[key])
                if "cases" in instr.attrs:
                    for _v, _tgt, a in instr.attrs["cases"]:
                        fix_inplace(a)
        for key, v in list(self._current_def.items()):
            if v is param:
                self._current_def[key] = value

    # --------------------------------------------------- instructions --
    def emit(self, op, ty, operands=(), attrs=None):
        instr = ir.Instr(op, ty, operands, attrs)
        self.current.append(instr)
        return instr

    def alloca(self, size, align, elem_ty_name=""):
        """Always appended to the entry block (ir.md §6.4: alloca
        appears only there), regardless of the block currently open."""
        instr = ir.Instr("alloca", "ptr", (), {"size": size, "align": align, "elem": elem_ty_name})
        self.func.entry.instrs.insert(0, instr)  # keep allocas first & in declaration order among themselves
        instr.block = self.func.entry
        return instr

    # ----------------------------------------------------- terminators --
    def br(self, target, args=()):
        args = list(args)
        instr = ir.Instr("br", None, (), {"target": target, "args": args})
        self.current.append(instr)
        self._edges.setdefault(target, []).append((self.current, args))
        return instr

    def cbr(self, cond, t_target, t_args, f_target, f_args):
        t_args = list(t_args)
        f_args = list(f_args)
        instr = ir.Instr("cbr", None, (cond,), {
            "t_target": t_target, "t_args": t_args, "f_target": f_target, "f_args": f_args,
        })
        self.current.append(instr)
        self._edges.setdefault(t_target, []).append((self.current, t_args))
        self._edges.setdefault(f_target, []).append((self.current, f_args))
        return instr

    def ret(self, value=None):
        instr = ir.Instr("ret", None, (value,) if value is not None else ())
        self.current.append(instr)
        return instr

    def ret_err(self, value):
        instr = ir.Instr("ret.err", None, (value,))
        self.current.append(instr)
        return instr

    def musttail(self, callee, args):
        instr = ir.Instr("musttail", None, [callee] + list(args))
        self.current.append(instr)
        return instr

    def call_err(self, callee, args, ok_target, ok_args, err_target, err_args):
        ok_args = list(ok_args)
        err_args = list(err_args)
        instr = ir.Instr("call.err", None, [callee] + list(args), {
            "ok_target": ok_target, "ok_args": ok_args,
            "err_target": err_target, "err_args": err_args,
        })
        self.current.append(instr)
        self._edges.setdefault(ok_target, []).append((self.current, ok_args))
        self._edges.setdefault(err_target, []).append((self.current, err_args))
        return instr

    def unreachable(self):
        instr = ir.Instr("unreachable", None)
        self.current.append(instr)
        return instr

    def finish_dangling(self, block):
        """Called once a synthetic merge/exit block's incoming edges are
        all known: if NO predecessor edge was ever created for it (a
        `loop {}` nobody breaks out of, or an `if` whose every branch
        returned), it is genuinely dead code, so give it a terminator
        (ir.md §6.1 requires exactly one per block) instead of leaving
        it to whatever the caller does next -- there is no "next" for
        an unreachable block. A block that *does* have edges is left
        completely alone: the caller still intends to keep lowering
        into it (the statements after the `if`/loop), so it is not
        "dangling" at all yet, just not finished."""
        if not self._edges.get(block, []):
            saved = self.current
            self.current = block
            self.unreachable()
            self.current = saved
