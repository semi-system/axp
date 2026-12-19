"""The AXP-IR interpreter (ir.md §7): "the reference implementation."
Every `tests/run/*.axp` program's stdout and exit status must match
what the interpreter produces -- for M3 that *is* the whole check,
since there is no native backend yet to compare against (that
parity check itself becomes real once M4/M5 exist).

**Memory model.** ir.md §7 asks for "byte-accurate memory (a sparse
page map)". This implements that as a dict of independently
allocated `bytearray` segments (`Machine.segments`); a pointer value
is an `Addr(segment, offset)` pair rather than a raw 64-bit integer --
real addresses are a backend concern (M4's ELF layout), and the
interpreter's job is correct *values*, not realistic layout (layout
correctness is already golden-tested directly against `layout.py` in
`tests/layout/`). Each function call gets its own fresh segments for
its `alloca`s (ir.md §6.4: entry-block-only, executed exactly once
per call, exactly like a real stack frame), which is why recursive
calls are safe: every activation's locals are independent objects.

**Scope, M3.** Only the instructions `lower.py` can produce need an
implementation here: scalar arithmetic/compare/convert, `load/store/
alloca/gep`, direct `call`, the `print`/`println` intrinsic, and the
`br/cbr/ret/unreachable` terminators. `switch`, `call.err`, `ret.err`,
atomics, vectors and `asm` are unused by any M3 lowering and are left
as a clear `InterpError` rather than a silent wrong answer, ready for
whichever milestone starts emitting them.
"""

import math
import struct

from bootstrap.axpc0.ir import ir

_FMT = {
    "i8": ("<b", "<B", 1), "i16": ("<h", "<H", 2), "i32": ("<i", "<I", 4), "i64": ("<q", "<Q", 8),
    "f32": ("<f", "<f", 4), "f64": ("<d", "<d", 8),
}
_MASK = {"i8": 0xFF, "i16": 0xFFFF, "i32": 0xFFFFFFFF, "i64": 0xFFFFFFFFFFFFFFFF}
_SIGNBIT = {"i8": 0x80, "i16": 0x8000, "i32": 0x80000000, "i64": 0x8000000000000000}


class InterpError(Exception):
    pass


class Panicked(Exception):
    """Raised when the interpreted program itself calls `panic(...)`
    (semantics.md §9) -- a real program behaviour, not a compiler bug
    like `InterpError`, caught by `run_program` and translated into
    the same exit status (134) the native build's `exit_group` uses."""
    pass


class Addr:
    __slots__ = ("segment", "offset")

    def __init__(self, segment, offset):
        self.segment = segment
        self.offset = offset

    def __add__(self, delta):
        return Addr(self.segment, self.offset + delta)

    def __repr__(self):
        return "Addr({}, {})".format(self.segment, self.offset)


def _wrap_unsigned(value, ty):
    """The canonical representation every integer op stores into `env`:
    the raw bit pattern as a non-negative Python int. Signed ops
    reinterpret it on demand via `_as_signed` instead of the env
    holding a pre-signed value -- the same split LLVM's `APInt` makes
    (one storage, two interpretations), needed because `icmp.u*` and
    `icmp.s*` must disagree on the same stored bits, not just on the
    operation used to produce them."""
    return value & _MASK[ty]


def _as_signed(value, ty):
    value &= _MASK[ty]
    if value & _SIGNBIT[ty]:
        value -= _MASK[ty] + 1
    return value


class Machine:
    def __init__(self, module):
        self.module = module
        self.segments = {}
        self._next_segment = 1  # 0 is reserved for the null pointer (see _store_ptr/_load_ptr)
        self.stdout = bytearray()
        self.stderr = bytearray()
        # Every `static` gets exactly one segment, allocated once here
        # (not per-call like `alloca`'s locals) and initialized from
        # its own packed bytes, or left zero for a `.bss` global
        # (`ir.Global_Decl.init is None`) -- `module.globals` is
        # already in deterministic (sorted-by-name) order, so segment
        # ids are assigned deterministically too.
        self.global_addr = {}
        for g in module.globals:
            addr = self.new_segment(g.size)
            if g.init is not None:
                self.segments[addr.segment][:] = g.init
            self.global_addr[g.name] = addr
        # The temp arena (`temp_alloc`/`temp_bump`, M6): one segment
        # that only ever grows, standing in for the real r14 bump
        # allocator/`mprotect` machinery -- the interpreter's job is
        # correct *values*, the same reason `alloca` is just
        # `new_segment` rather than a simulated real stack. No
        # "commit" step is needed since a Python `bytearray` has no
        # fixed capacity to run out of.
        self._temp_seg = self.new_segment(0)
        self.temp_cursor = 0
        # `alloc`/`free` (M6's single-thread `Heap`, backed by
        # `__axp_heap_alloc`/`__axp_heap_free` natively): a set of
        # segment ids currently live, standing in for the native side
        # table's generation counters -- enough to catch a double/
        # invalid free (memory.md §8) without simulating real `mmap`.
        self._heap_live = set()
        # `_start`'s own step 3 (checkpoint 9, abi.md §1.8): MXCSR
        # defaults to 0x1F80, mutable from here on by `set_mxcsr`/
        # `@denormal` (checkpoint 16).
        self.mxcsr = 0x1F80

    def new_segment(self, size):
        sid = self._next_segment
        self._next_segment += 1
        self.segments[sid] = bytearray(size)
        return Addr(sid, 0)

    def heap_alloc(self, size):
        addr = self.new_segment(size)
        self._heap_live.add(addr.segment)
        return addr

    def heap_free(self, ptr):
        if ptr.offset != 0 or ptr.segment not in self._heap_live:
            raise Panicked()  # memory.md §8: a stale or duplicate pointer traps
        self._heap_live.discard(ptr.segment)

    def temp_bump(self, size):
        old_cursor = self.temp_cursor
        self.segments[self._temp_seg.segment].extend(bytearray(size))
        self.temp_cursor += size
        return Addr(self._temp_seg.segment, old_cursor)

    def load(self, addr, ty):
        if ty == "ptr":
            return _load_ptr(self.segments[addr.segment], addr.offset)
        fmt, _, size = _FMT[ty]
        raw = bytes(self.segments[addr.segment][addr.offset:addr.offset + size])
        return struct.unpack(fmt, raw)[0]

    def store(self, addr, ty, value):
        if ty == "ptr":
            _store_ptr(self.segments[addr.segment], addr.offset, value)
            return
        fmt, ufmt, size = _FMT[ty]
        if ty in ir.INT_TYPES:
            packed = struct.pack(ufmt, value & _MASK[ty])
        else:
            packed = struct.pack(fmt, value)
        self.segments[addr.segment][addr.offset:addr.offset + size] = packed

    def syscall(self, args):
        """A small virtual OS (ir.md §7), the interpreter's stand-in for
        the real `syscall` instruction `codegen.py` emits -- just the
        two syscall numbers M5's own tests exercise, each simulated
        with the exact value a real Linux x86-64 kernel gives (write
        on fd 1/2; close on any fd, always EBADF here since the
        interpreter has no real file descriptors to close), so native
        and interpreted runs agree. Anything else is a clear
        `InterpError` -- never a silently wrong "simulated" result."""
        nr = _wrap_unsigned(args[0], "i64")
        if nr == 1:  # write(fd, buf, len)
            fd, buf_addr, length = args[1], args[2], args[3]
            if fd not in (1, 2):
                raise InterpError("syscall6: simulated write() only supports fd 1/2 in M5")
            data = bytes(self.segments[buf_addr.segment][buf_addr.offset:buf_addr.offset + length])
            self.stdout.extend(data)
            return length
        if nr == 3:  # close(fd) -- always EBADF: nothing is ever really open here
            return _wrap_unsigned(-9, "i64")
        raise InterpError("syscall6: simulated syscall number {} is not implemented in M5".format(nr))


# A pointer is stored in memory as one 8-byte word -- (segment << 32)
# | offset -- matching layout.py's PTR_SIZE=8, not as a 16-byte
# (segment, offset) pair, which would silently overrun into whatever
# the struct layout put right after a pointer field. Segment ids start
# at 1 (Machine.__init__), so 0 is free to mean "null".
def _load_ptr(seg_bytes, offset):
    raw = struct.unpack("<Q", bytes(seg_bytes[offset:offset + 8]))[0]
    if raw == 0:
        return None
    return Addr(raw >> 32, raw & 0xFFFFFFFF)


def _store_ptr(seg_bytes, offset, addr):
    if addr is None:
        packed = struct.pack("<Q", 0)
    else:
        packed = struct.pack("<Q", (addr.segment << 32) | (addr.offset & 0xFFFFFFFF))
    seg_bytes[offset:offset + 8] = packed


def _eval(v, env):
    if isinstance(v, ir.Const):
        if v.ty in ir.INT_TYPES:
            return _wrap_unsigned(v.value, v.ty)
        return v.value
    if isinstance(v, ir.Global):
        return v.name
    return env[id(v)]


class _Branch:
    __slots__ = ("target", "args")

    def __init__(self, target, args):
        self.target = target
        self.args = args


class _Return:
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value


class ErrVal:
    """A function that returns `T|E` and took the error arm (`ret.err`)
    reports it by returning one of these instead of a plain value --
    the interpreter's whole representation of "which arm" (ir.md §3:
    the real ABI signals this through the Carry Flag, which has no
    equivalent to reuse here)."""
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value


class _BranchWithResult:
    """`call.err`'s own successor edges: `target.params[0]` is always
    the call's result (never carried through `args`, see verify.py's
    `_verify_branch_args`), with `args` supplying any further params."""
    __slots__ = ("target", "result", "args")

    def __init__(self, target, result, args):
        self.target = target
        self.result = result
        self.args = args


_DENORMAL_MASK = 0x8040  # FTZ (bit 15) | DAZ (bit 6), abi.md §1.8 / semantics.md §4


def run_function(machine, func, arg_values):
    # `@denormal(fast|ieee)` (M6 checkpoint 16): simulated the same
    # way the real native entry/exit sequence works -- save
    # `machine.mxcsr`, set (`fast`) or clear (`ieee`) FTZ/DAZ, restore
    # on every exit (a `try`/`finally`, so it still runs if `Panicked`
    # propagates out, matching "every exit" even though nothing
    # downstream actually reads `machine.mxcsr` again in that case).
    denormal_mode = func.attrs.get("denormal_mode")
    saved_mxcsr = None
    if denormal_mode is not None:
        saved_mxcsr = machine.mxcsr
        machine.mxcsr = (machine.mxcsr | _DENORMAL_MASK if denormal_mode == "fast"
                          else machine.mxcsr & ~_DENORMAL_MASK)
    try:
        env = {}
        for p, v in zip(func.entry.params, arg_values):
            env[id(p)] = v
        block = func.entry
        while True:
            for instr in block.instrs[:-1]:
                env[id(instr)] = _execute(machine, instr, env)
            term = block.instrs[-1]
            outcome = _execute_terminator(machine, term, env)
            if isinstance(outcome, _Return):
                return outcome.value
            if isinstance(outcome, _BranchWithResult):
                env[id(outcome.target.params[0])] = outcome.result
                for p, v in zip(outcome.target.params[1:], (_eval(a, env) for a in outcome.args)):
                    env[id(p)] = v
                block = outcome.target
                continue
            target, arg_exprs = outcome.target, outcome.args
            arg_values2 = [_eval(a, env) for a in arg_exprs]
            for p, v in zip(target.params, arg_values2):
                env[id(p)] = v
            block = target
    finally:
        if saved_mxcsr is not None:
            machine.mxcsr = saved_mxcsr


_INT_BINOP = {
    "add": lambda a, b: a + b, "sub": lambda a, b: a - b, "mul": lambda a, b: a * b,
    "and": lambda a, b: a & b, "or": lambda a, b: a | b, "xor": lambda a, b: a ^ b,
    "shl": lambda a, b: a << b,
}
_FLOAT_BINOP = {
    "fadd": lambda a, b: a + b, "fsub": lambda a, b: a - b,
    "fmul": lambda a, b: a * b, "fdiv": lambda a, b: a / b,
}
_CMP_ORDER = {
    "eq": lambda a, b: a == b, "ne": lambda a, b: a != b,
    "lt": lambda a, b: a < b, "le": lambda a, b: a <= b, "gt": lambda a, b: a > b, "ge": lambda a, b: a >= b,
}
_FCMP = {
    "oeq": lambda a, b: a == b, "one": lambda a, b: a != b,
    "olt": lambda a, b: a < b, "ole": lambda a, b: a <= b, "ogt": lambda a, b: a > b, "oge": lambda a, b: a >= b,
}


def _execute(machine, instr, env):
    op, ty = instr.op, instr.ty
    ops = [_eval(o, env) for o in instr.operands]

    if op in _INT_BINOP:
        return _wrap_unsigned(_INT_BINOP[op](ops[0], ops[1]), ty)
    if op == "sdiv":
        return _wrap_unsigned(_trunc_div(_as_signed(ops[0], ty), _as_signed(ops[1], ty)), ty)
    if op == "udiv":
        return _wrap_unsigned(ops[0] // ops[1], ty)
    if op == "srem":
        return _wrap_unsigned(_trunc_rem(_as_signed(ops[0], ty), _as_signed(ops[1], ty)), ty)
    if op == "urem":
        return _wrap_unsigned(ops[0] % ops[1], ty)
    if op == "lshr":
        return _wrap_unsigned(ops[0] >> ops[1], ty)
    if op == "ashr":
        return _wrap_unsigned(_as_signed(ops[0], ty) >> ops[1], ty)
    if op == "neg":
        return _wrap_unsigned(-ops[0], ty)
    if op == "not":
        return _wrap_unsigned(~ops[0], ty)

    if op in _FLOAT_BINOP:
        return _FLOAT_BINOP[op](ops[0], ops[1])
    if op == "fneg":
        return -ops[0]
    if op == "sqrt":
        return math.sqrt(ops[0])
    if op == "fabs":
        return abs(ops[0])
    if op == "ffloor":
        return float(math.floor(ops[0]))
    if op == "fceil":
        return float(math.ceil(ops[0]))
    if op == "fmin":
        return min(ops[0], ops[1])
    if op == "fmax":
        return max(ops[0], ops[1])
    if op == "get_mxcsr":
        return machine.mxcsr
    if op == "set_mxcsr":
        machine.mxcsr = _wrap_unsigned(ops[0], "i32")
        return None

    if op.startswith("icmp."):
        suffix = op[5:]
        if suffix in ("eq", "ne"):
            a, b, cmp_op = ops[0], ops[1], suffix
        else:
            kind, cmp_op = suffix[0], suffix[1:]
            if kind == "s":
                sty = instr.operands[0].ty
                a, b = _as_signed(ops[0], sty), _as_signed(ops[1], sty)
            else:
                a, b = ops[0], ops[1]
        return 1 if _CMP_ORDER[cmp_op](a, b) else 0
    if op.startswith("fcmp."):
        return 1 if _FCMP[op[5:]](ops[0], ops[1]) else 0

    if op == "trunc":
        return _wrap_unsigned(ops[0], ty)
    if op == "zext":
        return _wrap_unsigned(ops[0], ty)
    if op == "sext":
        return _wrap_unsigned(_as_signed(ops[0], instr.operands[0].ty), ty)
    if op in ("fptrunc", "fpext"):
        return float(ops[0]) if ty == "f64" else struct.unpack("<f", struct.pack("<f", ops[0]))[0]
    if op == "sitofp":
        return float(_as_signed(ops[0], instr.operands[0].ty))
    if op == "uitofp":
        return float(ops[0])
    if op == "fptosi":
        return _wrap_unsigned(int(ops[0]), ty)
    if op == "fptoui":
        return _wrap_unsigned(int(ops[0]), ty)
    if op == "bitcast":
        return ops[0]

    if op == "alloca":
        return machine.new_segment(instr.attrs["size"])
    if op == "global_addr":
        return machine.global_addr[instr.attrs["name"]]
    if op == "temp_bump":
        return machine.temp_bump(ops[0])
    if op == "temp_cursor_get":
        return Addr(machine._temp_seg.segment, machine.temp_cursor)
    if op == "temp_cursor_set":
        machine.temp_cursor = ops[0].offset
        return None
    if op == "temp_poison":
        # memory.md §8: "reset temp memory is filled with 0xDD" -- runs
        # before `temp_cursor_set` restores the cursor (lower.py's
        # `_emit_cleanup`), so `machine.temp_cursor` here is still the
        # *current* (not-yet-restored) end of the range this `temp { }`
        # block committed.
        start, end = ops[0].offset, machine.temp_cursor
        if end > start:
            machine.segments[machine._temp_seg.segment][start:end] = bytes([0xDD]) * (end - start)
        return None
    if op == "heap_alloc":
        return machine.heap_alloc(ops[0])
    if op == "heap_free":
        machine.heap_free(ops[0])
        return None
    if op == "str_addr":
        # A bare string literal used as an ordinary expression
        # (lower.py's `str_addr`) -- its own fresh segment, holding
        # exactly its decoded bytes, the same "correct values, not
        # real OS mechanics" simulation every other M6 address-
        # producing op already uses (native interns/deduplicates these
        # into `.rodata`; the interpreter has no equivalent concept
        # and does not need one for correctness).
        data = instr.attrs["bytes"]
        addr = machine.new_segment(len(data))
        machine.segments[addr.segment][:] = data
        return addr
    if op in ("scope_enter", "scope_exit"):
        return None  # pure compile-time bookkeeping; see codegen.py's own no-op case
    if op == "load":
        return machine.load(ops[0], ty)
    if op == "store":
        machine.store(ops[0], instr.attrs.get("_ty", _infer_store_ty(instr)), ops[1])
        return None
    if op == "gep":
        # ir.md §5: "gep base, index, scale, offset" -- M9's own array
        # indexing is the first caller to ever pass the dynamic `index`
        # operand (already pre-multiplied by the element size at the
        # lowering stage, so there is no separate `scale` attr to read
        # here); every pre-existing call site passes just `base` with
        # a constant `offset`, unaffected.
        addr = ops[0] + instr.attrs["offset"]
        if len(ops) > 1:
            addr = addr + ops[1]
        return addr

    if op == "call":
        callee_name = instr.attrs["callee"]
        fn = machine.module.function(callee_name)
        if fn is None:
            raise InterpError("call to unknown function @{}".format(callee_name))
        result = run_function(machine, fn, ops[1:])
        if isinstance(result, ErrVal):
            raise InterpError(
                "@{} returns T|E and took the error arm, but was reached through a plain "
                "'call' instead of 'call.err'".format(callee_name))
        return result
    if op == "call.indirect":
        # M9 self-host checkpoint: closures/function values. `ops[0]`
        # is the callee *value* (never `instr.attrs`, there is no
        # compile-time-known name here) -- already resolved to the
        # bare function name by `_eval`'s own `ir.Global` case
        # (`return v.name`), the same string a plain "call" would have
        # gotten from `instr.attrs["callee"]` if it had one.
        callee_name = ops[0]
        fn = machine.module.function(callee_name)
        if fn is None:
            raise InterpError("indirect call to unknown function @{}".format(callee_name))
        result = run_function(machine, fn, ops[1:])
        if isinstance(result, ErrVal):
            raise InterpError(
                "@{} returns T|E and took the error arm, but was reached through 'call.indirect' "
                "instead of 'call.err'".format(callee_name))
        return result
    if op == "call.intrinsic":
        if instr.attrs["name"] == "print":
            machine.stdout.extend(instr.attrs["bytes"])
            return None
        raise InterpError("unknown intrinsic '{}'".format(instr.attrs["name"]))
    if op == "select":
        return ops[1] if ops[0] else ops[2]

    if op == "atomic.load":
        return machine.load(ops[0], ty)
    if op == "atomic.store":
        machine.store(ops[0], instr.operands[1].ty, ops[1])
        return None
    if op in ("atomic.rmw.add", "atomic.rmw.sub"):
        # Single-threaded M5 (see lower.py's _ATOMIC_BUILTINS docstring):
        # the interpreter only has to get the *value* semantics right --
        # load-modify-store with no other thread ever observable between
        # them -- not actually arbitrate concurrent access.
        addr, delta = ops
        old = machine.load(addr, ty)
        new = old + delta if op == "atomic.rmw.add" else old - delta
        machine.store(addr, ty, _wrap_unsigned(new, ty))
        return old
    if op == "atomic.cas":
        addr, expected, new = ops
        old = machine.load(addr, ty)
        if old == expected:
            machine.store(addr, ty, new)
        return old
    if op == "fence":
        return None
    if op == "syscall":
        return machine.syscall(ops)

    raise InterpError("instruction '{}' has no interpreter implementation (M3/M5 scope)".format(op))


def _infer_store_ty(instr):
    # store's value operand carries its own type; used only as a
    # fallback when a caller did not pre-stamp attrs["_ty"].
    return instr.operands[1].ty


def _trunc_div(a, b):
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def _trunc_rem(a, b):
    return a - b * _trunc_div(a, b)


def _execute_terminator(machine, instr, env):
    op = instr.op
    if op == "br":
        return _Branch(instr.attrs["target"], instr.attrs["args"])
    if op == "cbr":
        cond = _eval(instr.operands[0], env)
        return _Branch(instr.attrs["t_target"], instr.attrs["t_args"]) if cond else \
            _Branch(instr.attrs["f_target"], instr.attrs["f_args"])
    if op == "ret":
        return _Return(_eval(instr.operands[0], env) if instr.operands else None)
    if op == "ret.err":
        return _Return(ErrVal(_eval(instr.operands[0], env)))
    if op == "call.err":
        callee_name = _eval(instr.operands[0], env)
        fn = machine.module.function(callee_name)
        if fn is None:
            raise InterpError("call.err to unknown function @{}".format(callee_name))
        args = [_eval(a, env) for a in instr.operands[1:]]
        result = run_function(machine, fn, args)
        if isinstance(result, ErrVal):
            return _BranchWithResult(instr.attrs["err_target"], result.value, instr.attrs["err_args"])
        return _BranchWithResult(instr.attrs["ok_target"], result, instr.attrs["ok_args"])
    if op == "musttail":
        callee_name = _eval(instr.operands[0], env)
        fn = machine.module.function(callee_name)
        if fn is None:
            raise InterpError("musttail call to unknown function @{}".format(callee_name))
        args = [_eval(a, env) for a in instr.operands[1:]]
        # Whatever the callee returns -- a plain value or an ErrVal --
        # becomes *this* function's own return value directly, exactly
        # as a real tail call makes the callee return straight to our
        # own caller.
        return _Return(run_function(machine, fn, args))
    if op == "unreachable":
        raise InterpError("reached `unreachable`")
    if op == "panic":
        machine.stderr += b"panic: " + instr.attrs["bytes"] + b"\n"
        raise Panicked()
    raise InterpError("terminator '{}' has no interpreter implementation (M3 scope)".format(op))


def run_program(module, entry="main"):
    """Runs `entry` with no arguments. Returns `(stdout_bytes,
    exit_code)`; `exit_code` is the function's own return value
    truncated to a byte, the same way a real OS truncates a process's
    exit status -- `main`'s declared return type is always `int32`
    (syntax.md §12.9's own examples), so this is the one place M3
    assigns IR-level meaning to the native exit-status convention
    that M6's runtime (`_start`) will implement for real."""
    machine = Machine(module)
    fn = module.function(entry)
    if fn is None:
        raise InterpError("no @{} function in this module".format(entry))
    # `@constructor(prio)`/`@destructor(prio)` (attributes.md §6,
    # PLAN §4.6): the same ordering `link.py`'s `_start` uses --
    # ascending `(prio, name)` before `entry`, reversed after it.
    # Mangled-name tie-breaking and bare-name tie-breaking agree for
    # every program this bootstrap compiler builds (one module, so
    # every mangled name shares the same prefix).
    ctor_fns = sorted((f for f in module.functions if "constructor_prio" in f.attrs),
                       key=lambda f: (f.attrs["constructor_prio"], f.name))
    dtor_fns = sorted((f for f in module.functions if "destructor_prio" in f.attrs),
                       key=lambda f: (f.attrs["destructor_prio"], f.name), reverse=True)
    try:
        for c in ctor_fns:
            run_function(machine, c, [])
        result = run_function(machine, fn, [])
        for d in dtor_fns:
            run_function(machine, d, [])
    except Panicked:
        return bytes(machine.stdout), 134  # semantics.md §9: exit_group(134), no unwinding
    code = (result or 0) & 0xFF
    return bytes(machine.stdout), code
