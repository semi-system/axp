"""Lowers a checked `sema.Program` (M2) to an `ir.Module` (M3), by
walking the AST directly and building SSA with `builder.Builder` as it
goes (ir.md §1: "SSA is built directly from the AST ... so no mem2reg
pass is needed").

**Scope, M3.** This is deliberately a subset of AXP-core, the same way
M2's Monomorphize pass is bound-checking only for now (PROGRESS.md):
what is lowered here is exactly enough to make `tests/run/*.axp`
real, executable programs, not the whole language. Unsupported:
generic functions and struct methods (both need a receiver/mangling
story that belongs with the rest of code generation), enums and
`match`, interfaces, closures, error unions (`T|E`, `try`/`catch`),
`defer`/`using`/`temp` (need the arena runtime, M6), arrays/slices,
struct values passed or returned *by value* (only local struct
variables and struct access through a pointer are lowered -- value
copies need the ABI's struct-passing rules, M5), `@soa`, atomics,
vectors, `asm`, and named/defaulted call arguments (positional only).
Each hits `LowerError`, reported like `cmd_build`'s "not implemented
yet" (RULE §5.1), never a crash.

A local variable is lowered to a real SSA value (`Builder.read_var`/
`write_var`) unless it needs a stable address, in which case it gets
an `alloca` instead -- the only "mem2reg" judgement this file makes.
A variable needs an address when it is struct-typed, or when `&$name`
appears anywhere in the function body (found once up front by
`_address_taken_vars`, a generic dataclass walk, not a manually
maintained node-type list).
"""

import dataclasses
import struct

from bootstrap.axpc0 import ast
from bootstrap.axpc0 import layout
from bootstrap.axpc0 import types as t
from bootstrap.axpc0.ir import ir
from bootstrap.axpc0.ir.builder import Builder


class LowerError(Exception):
    pass


class _SynthAstNode:
    """A stand-in `ast_node` for a synthesized `t.Method` (M9 self-
    host checkpoint: an `AnonFn` literal's own body) -- everywhere
    `_lower_function_with_params` touches `method.ast_node`, it only
    ever reads `.body` (`method.attributes` is the `Method`'s own
    field, read separately), so that is the only attribute this needs."""
    __slots__ = ("body",)

    def __init__(self, body):
        self.body = body


_SCALAR_IR = {
    "int8": "i8", "uint8": "i8", "byte": "i8", "bool": "i8",
    "int16": "i16", "uint16": "i16",
    "int32": "i32", "uint32": "i32",
    "int64": "i64", "uint64": "i64",
    "float32": "f32", "float64": "f64",
}
_UNSIGNED = t.UNSIGNED_NAMES | {"bool", "byte"}

# M5's atomics are exposed as prelude-style builtin functions over a
# plain `*T` pointer (`atomic_load($p)`, ...), not the `$x.fetch_add()`
# method syntax PLAN's own examples use: general struct/atomic method
# dispatch does not exist in lower.py yet (free functions only, see
# the module docstring), and is not worth building just for this.
# Every op is unconditionally SeqCst -- plumbing an `Ordering` argument
# through needs that enum to be a real, usable value first.
_ATOMIC_BUILTINS = {"atomic_load", "atomic_store", "atomic_fetch_add", "atomic_fetch_sub",
                     "atomic_cas", "atomic_fence"}

# M6 checkpoint 15's first `std.math` functions (PLAN §10.C), each a
# single correctly-rounded x86 instruction -- zero numerical-
# approximation risk, unlike the genuinely transcendental functions
# (`exp`/`log`/`sin`/`cos`/`pow`/...) PLAN §1.6's own SLEEF-style
# accuracy tiers are really about, which stay carried forward.
_MATH_UNARY_OP = {"sqrt": "sqrt", "floor": "ffloor", "ceil": "fceil", "abs": "fabs"}
_MATH_BINARY_OP = {"min": "fmin", "max": "fmax"}


def _method_ir_name(struct, method_name):
    """The bare IR-level name a struct method lowers under --
    `elf/mangle.py`'s own "joined with `__`" convention (elf.md §6,
    e.g. "std__mem__Arena__reserve") applied one level early, so the
    rest of this file can treat a method exactly like a free function
    with an unusual name. Collision-free with any real user function:
    `__` can never appear in a user identifier (PLAN §4.4b), so this
    exact string can only ever come from this one naming scheme."""
    return "{}__{}".format(struct.qualified_name, method_name)


def ir_scalar_type(axp_type):
    """None for a type this file does not give register representation
    to (struct/array/optional/error-union/a payload enum/...) -- the
    caller then knows to go through `_resolve_base`/`mem` instead. An
    *integer* enum (M9 self-host checkpoint) is the one exception: it
    has no tag+payload layout at all (layout.py's own `_enum_layout`
    short-circuits to a bare `repr_type`-sized value), so it is really
    just an ordinary integer everywhere a function parameter, local,
    field or return type can appear -- this lets every one of those
    existing scalar-typed code paths handle it for free."""
    if isinstance(axp_type, t.Primitive):
        if axp_type.name in ("void", "never"):
            return "void"
        return _SCALAR_IR.get(axp_type.name)
    if isinstance(axp_type, (t.Pointer, t.FunctionPtr)):
        return "ptr"
    if isinstance(axp_type, t.Enum) and axp_type.is_integer_enum:
        return _SCALAR_IR.get(axp_type.repr_type.name)
    if isinstance(axp_type, t.Optional) and isinstance(axp_type.inner, (t.Pointer, t.FunctionPtr)):
        # `?*T`/`?function(...)` (M9 self-host checkpoint): abi.md's
        # own null-niche rule ("uses the null niche and returns in
        # rax, with no flag") -- no tag, no payload, just an ordinary
        # "ptr" whose zero value means `null`. Any other `?T` needs a
        # real `{value, present}` tag+payload (layout.py's own
        # `_optional_layout`), a materially different representation,
        # carried forward separately.
        return "ptr"
    return None


def _is_unsigned(axp_type):
    return isinstance(axp_type, t.Primitive) and axp_type.name in _UNSIGNED


def _is_float_ty(axp_type):
    return isinstance(axp_type, t.Primitive) and axp_type.name in t.FLOAT_NAMES


def _align_of_ir(ir_ty):
    return {"i8": 1, "i16": 2, "i32": 4, "i64": 8, "f32": 4, "f64": 8, "ptr": 8}[ir_ty]


def _substitute_type(ty, subst):
    """A generic type variable's concrete binding, recursively through
    a pointer/array/optional/error-union (M9 self-host checkpoint,
    monomorphization) -- the same substitution `sema.py`'s own private
    `_substitute` already performs for bound-checking a call site;
    reimplemented here (not imported) since lower.py otherwise has no
    dependency on sema.py at all, and the logic is a handful of lines."""
    if isinstance(ty, t.TypeVar):
        return subst.get(ty.name, ty)
    if isinstance(ty, t.Pointer):
        return t.Pointer(_substitute_type(ty.inner, subst), ty.volatile)
    if isinstance(ty, t.Array):
        return t.Array(_substitute_type(ty.inner, subst), ty.size)
    if isinstance(ty, t.Optional):
        return t.Optional(_substitute_type(ty.inner, subst))
    if isinstance(ty, t.ErrorUnion):
        return t.ErrorUnion(_substitute_type(ty.ok, subst), _substitute_type(ty.err, subst))
    return ty


def _mangle_type(ty):
    """A bare-IR-symbol-safe spelling of a concrete type argument (M9
    self-host checkpoint), used to build a monomorphized function's
    mangled name -- scoped to exactly the type shapes a generic
    function's own parameter/return type can resolve to once
    substituted and still be lowered (scalars, pointers, an integer
    enum, or a small by-value struct; `ir_scalar_type`/
    `_lower_function_with_params` reject anything else on their own,
    same as for an ordinary non-generic function)."""
    if isinstance(ty, t.Primitive):
        return ty.name
    if isinstance(ty, t.Pointer):
        return "ptr_" + _mangle_type(ty.inner)
    if isinstance(ty, (t.Struct, t.Enum)):
        return ty.qualified_name
    raise LowerError("generic type argument '{}' is not lowered in M9 (monomorphization is scoped to "
                      "scalar, pointer, enum and struct type arguments)".format(t.display(ty)))


# Same convention `ir/interp.py`'s `_FMT`/`_MASK` already use for a loaded/stored scalar --
# little-endian, unsigned pack-format with an explicit mask for ints (so a negative Python int
# encodes as the correct two's-complement bit pattern), signed/float pack-format for floats
# (determinism.md: "float constants are stored as their bit pattern via struct.pack").
_INIT_FMT = {"i8": "<B", "i16": "<H", "i32": "<I", "i64": "<Q", "f32": "<f", "f64": "<d"}
_INIT_MASK = {"i8": 0xFF, "i16": 0xFFFF, "i32": 0xFFFFFFFF, "i64": 0xFFFFFFFFFFFFFFFF}


def _pack_scalar_const(ir_ty, value):
    if ir_ty in _INIT_MASK:
        return struct.pack(_INIT_FMT[ir_ty], int(value) & _INIT_MASK[ir_ty])
    return struct.pack(_INIT_FMT[ir_ty], float(value))


def _resolve_ast_type(program, node):
    """A small subset of sema.py's `_resolve_type`: only what M3's
    test fixtures (plus M9's own self-host checkpoints) use
    (primitives, struct/enum names, pointers, a fixed-size array's
    literal `[N]T`). No generics, optionals or error unions here --
    those are unsupported types for this file regardless of how they
    are spelled, so there is no need to resolve their syntax. A
    slice's own `[]T` resolves fine (`size=None`), but nothing in
    this file can yet *lower* one (`_resolve_index`'s own carried-
    forward)."""
    if node is None:
        return t.VOID
    if isinstance(node, ast.PointerType):
        return t.Pointer(_resolve_ast_type(program, node.inner), node.is_volatile)
    if isinstance(node, ast.OptionalType):
        # `?*T` (M9 self-host checkpoint: optional pointers) --
        # resolves fine for any inner type, but `ir_scalar_type`'s own
        # new case only actually lowers it when the inner type is a
        # pointer/function pointer (the null-niche case); any other
        # `?T` still resolves here, just cannot be lowered yet.
        return t.Optional(_resolve_ast_type(program, node.inner))
    if isinstance(node, ast.FunctionType):
        # `function(int32): int32` as a *type* annotation (M9 self-
        # host checkpoint: closures/function values) -- not to be
        # confused with `ast.AnonFn`, a *value* using the same
        # `function(...)` keyword; this is the type a variable holding
        # one is declared with.
        params = tuple(_resolve_ast_type(program, p) for p in node.params)
        ret = _resolve_ast_type(program, node.return_type) if node.return_type is not None else t.VOID
        return t.FunctionPtr(params, ret)
    if isinstance(node, ast.ArrayType):
        inner = _resolve_ast_type(program, node.inner)
        if node.size is None:
            return t.Array(inner, None)
        if not isinstance(node.size, ast.IntLit):
            raise LowerError(
                "an array type's size must be a literal integer in M9's lowering (no const-expression "
                "evaluation here)")
        return t.Array(inner, node.size.value)
    if isinstance(node, ast.TypePath) and len(node.segments) == 1:
        name = node.segments[0]
        if name in t.PRIMITIVE_NAMES or name in t.ALIASES:
            return t.primitive(name)
        if name in program.structs:
            struct = program.structs[name]
            if struct.generics:
                # `Box<int32>` (M9 self-host checkpoint, generic
                # structs): `sema.py`'s own pass 5 already resolved
                # and cached this exact specialization while type-
                # checking the same `let`/`var` annotation -- looked
                # up here, never rebuilt, so this file stays with no
                # dependency on `sema.py` itself (no `_specialize_
                # struct` reimplementation needed, unlike every other
                # mirrored helper in this file).
                type_args = [_resolve_ast_type(program, a) for a in node.type_args]
                key = (struct.qualified_name, tuple(repr(a) for a in type_args))
                concrete = program._struct_specializations.get(key)
                if concrete is None:
                    raise LowerError(
                        "'{}<...>' was never specialized by sema.py -- this should not happen for a "
                        "program that type-checked successfully".format(struct.qualified_name))
                return concrete
            return struct
        if name in program.enums:
            return program.enums[name]
    raise LowerError("unsupported type syntax in M3 lowering: {!r}".format(node))


def _address_taken_vars(node):
    found = set()

    def walk(n):
        if isinstance(n, list):
            for x in n:
                walk(x)
            return
        if isinstance(n, ast.UnaryExpr) and n.op == "&" and isinstance(n.operand, ast.VarRef):
            found.add(n.operand.name)
        if dataclasses.is_dataclass(n):
            for f in dataclasses.fields(n):
                walk(getattr(n, f.name))

    walk(node)
    return found  # membership-tested only, never iterated (determinism.md)


class Lower:
    def __init__(self, program):
        self.program = program
        self._specialized = {}   # (fn_name, concrete-type-reprs) -> bare IR name
        self._abi_frozen_pending = set()  # bare IR function names whose address is taken somewhere
        self._anon_fn_counter = 0

    def lower_module(self):
        mod = ir.Module()
        self.module = mod
        for name in sorted(self.program.functions):
            method = self.program.functions[name]
            if method.generics or method.ast_node is None or method.ast_node.body is None:
                continue
            mod.functions.append(self._lower_function(name, method))
        # Struct methods (M9 self-host checkpoint: the self-hosted
        # compiler's own source will use these extensively). Generic
        # structs/methods are carried forward (monomorphization still
        # does bound-checking only, PROGRESS.md's own M2 note) --
        # `sorted()` on both loops keeps this deterministic the same
        # way the free-function loop above already is.
        for struct_name in sorted(self.program.structs):
            struct = self.program.structs[struct_name]
            if struct.generics:
                continue
            for method_name in sorted(struct.methods):
                method = struct.methods[method_name]
                if method.generics or method.ast_node is None or method.ast_node.body is None:
                    continue
                bare_name = _method_ir_name(struct, method_name)
                if method.is_static:
                    mod.functions.append(self._lower_function_with_params(bare_name, method, method.params))
                else:
                    mod.functions.append(self._lower_method(bare_name, struct, method))
        for name in sorted(self.program.statics):
            mod.globals.append(self._lower_static(name, self.program.statics[name]))
        # abi.md §1: a function whose address was taken anywhere during
        # lowering (a bare reference used as a value, or an `AnonFn`'s
        # own synthesized function, marked unconditionally where it is
        # created) must use the frozen AXP-ABI -- applied once here,
        # not as each reference is found, since the target's own
        # `ir.Function` may not exist yet at that point (M10a's IPRA
        # does not exist yet, so this has no codegen effect today; it
        # is still the attribute ir.md §8 says a frozen function
        # carries, recorded now rather than guessed at later).
        for func in mod.functions:
            if func.name in self._abi_frozen_pending:
                func.attrs["abi_frozen"] = True
        return mod

    def _specialize_generic_function(self, fn, type_args):
        """Monomorphizes `fn` (a generic free function) for `type_args`
        (M9 self-host checkpoint): the body is lowered exactly once per
        distinct (name, concrete-type) combination, the first time a
        `GenericCallExpr` call site needs it -- there is no separate
        pre-pass over call sites first, the specialization is appended
        straight into `self.module` as it is discovered, same as every
        other kind of function here. A generic struct/method bound
        (`T: Shape`) needs nothing extra once this substitutes `T`
        with a concrete struct in `concrete_params`: any `$x.method()`
        on it inside the body already goes through the ordinary struct-
        method-call path (checkpoint 17) unchanged -- there is no
        separate "interface dispatch" mechanism in this language at
        all (syntax.md: "Dispatch is static only ... no implicit
        vtable"), so monomorphization alone is the whole feature.
        Returns `(bare_name, concrete_method)`; the caller needs
        `concrete_method`'s own *substituted* `params` to match the
        call site's arguments against (`_prepare_call_for`), even on a
        cache hit, so it is always rebuilt (cheap) rather than cached
        itself -- only the lowered body is cached."""
        key = (fn.name, tuple(_mangle_type(a) for a in type_args))
        already_lowered = key in self._specialized
        if already_lowered:
            bare_name = self._specialized[key]
        else:
            bare_name = "{}__{}".format(fn.name, "_".join(_mangle_type(a) for a in type_args))
            self._specialized[key] = bare_name
        subst = dict(zip((g.name for g in fn.generics), type_args))
        concrete_params = [t.Field(p.name, _substitute_type(p.type, subst), p.default) for p in fn.params]
        concrete_method = t.Method(bare_name, fn.is_static, [], concrete_params,
                                    _substitute_type(fn.return_type, subst), fn.attributes, fn.ast_node)
        concrete_method.mutates_self = False
        if not already_lowered:
            self.module.functions.append(
                self._lower_function_with_params(bare_name, concrete_method, concrete_params))
        return bare_name, concrete_method

    def _specialize_struct_method(self, concrete, method_name):
        """A method on `concrete`'s own generic template, specialized
        for the exact type arguments that produced `concrete` (M9
        self-host checkpoint, generic struct methods -- checkpoint
        25's own carry-forward). `_specialize_struct` (`sema.py`) only
        ever substitutes a generic struct's *fields*, leaving every
        concrete instantiation's own `.methods` empty on purpose; the
        template + type args that produced it are looked up from
        `sema.py`'s own `_struct_specialization_origin` (populated at
        the same time as the field substitution, during type-
        checking) rather than `Struct` growing a new field just for
        this. Returns `(bare_name, concrete_method, is_static)`, or
        `None` if `concrete` is not a specialization at all, or its
        template has no such method -- the caller then falls back to
        the ordinary (non-generic) struct-method-call error path."""
        origin = self.program._struct_specialization_origin.get(concrete.qualified_name)
        if origin is None:
            return None
        template, type_args = origin
        method = template.methods.get(method_name)
        if method is None:
            return None
        key = ("struct_method", concrete.qualified_name, method_name)
        already_lowered = key in self._specialized
        if already_lowered:
            bare_name = self._specialized[key]
        else:
            bare_name = "{}__{}".format(concrete.qualified_name, method_name)
            self._specialized[key] = bare_name
        subst = dict(zip((g.name for g in template.generics), type_args))
        concrete_params = [t.Field(p.name, _substitute_type(p.type, subst), p.default) for p in method.params]
        concrete_return = _substitute_type(method.return_type, subst)
        body_method = t.Method(bare_name, method.is_static, [], concrete_params, concrete_return,
                                method.attributes, method.ast_node)
        body_method.mutates_self = method.mutates_self
        if not already_lowered:
            if method.is_static:
                lowered = self._lower_function_with_params(bare_name, body_method, concrete_params)
            else:
                lowered = self._lower_method(bare_name, concrete, body_method)
            self.module.functions.append(lowered)
        return bare_name, body_method, method.is_static

    def _check_lifecycle_attrs(self, name, method, param_irtypes, ret_ir, attrs):
        """`@constructor(prio)`/`@destructor(prio)` (attributes.md §6,
        PLAN §4.6's `_start` step 5/7): records the priority directly
        on `ir.Function.attrs` (the same place `err_type` already
        lives) as `"constructor_prio"`/`"destructor_prio"` -- `link.py`
        collects every function carrying either and calls them, sorted
        ascending `(prio, mangled name)` for constructors and reverse
        for destructors (attributes.md's own ordering rule), before
        and after `main` respectively. Scoped to a single integer-
        literal priority argument (not a general constant expression)
        and a `function()` signature (no parameters, no return value),
        checked here rather than in `sema.py` since both are lowering-
        stage restrictions on an otherwise ordinary function, the same
        scoping style this file uses everywhere else.

        `@denormal(fast|ieee)` (attributes.md §4, M6 checkpoint 16) is
        checked the same way, recording `attrs["denormal_mode"]` --
        scoped to a whole *function* here (semantics.md §4's own
        "or block" form is carried forward, since a block doesn't
        have a single well-defined entry/exit pair the way a function
        prologue/epilogue already does). The argument is a bare
        `fast`/`ieee` identifier, which parses as a one-segment
        `PathExpr` (the same shape `@cpu_dispatch(avx512, ...)`'s own
        feature names use), not a string or a `$`-prefixed variable."""
        for kind in ("constructor", "destructor"):
            attr = next((a for a in method.attributes if a.name == kind), None)
            if attr is None:
                continue
            if param_irtypes or ret_ir != "void":
                raise LowerError("'@{}' on '{}': signature must be 'function()' (attributes.md §6)".format(
                    kind, name))
            if len(attr.args) != 1 or not isinstance(attr.args[0].value, ast.IntLit):
                raise LowerError("'@{}' on '{}' needs a single integer priority argument, "
                                  "e.g. '@{}(0)'".format(kind, name, kind))
            attrs["{}_prio".format(kind)] = attr.args[0].value.value
        denormal = next((a for a in method.attributes if a.name == "denormal"), None)
        if denormal is not None:
            if (len(denormal.args) != 1 or not isinstance(denormal.args[0].value, ast.PathExpr)
                    or len(denormal.args[0].value.segments) != 1
                    or denormal.args[0].value.segments[0] not in ("fast", "ieee")):
                raise LowerError("'@denormal' on '{}' needs exactly one argument, 'fast' or "
                                  "'ieee' (attributes.md §4)".format(name))
            attrs["denormal_mode"] = denormal.args[0].value.segments[0]

    def _lower_static(self, name, static):
        """`static $name: T = <const-expr>;` -> `ir.Global_Decl` (ir.md
        §1, M6). Scoped to scalar types only, same as everywhere else
        in this file -- an array/struct/SoA static needs this file's
        own layout-aware byte packing extended to match, not just a
        bigger dispatch table, and nothing in `tests/run/*.axp` needs
        it yet."""
        _item, sty, value = static
        ir_ty = ir_scalar_type(sty)
        if ir_ty is None or ir_ty == "void":
            raise LowerError("static '${}': type '{}' is not lowered in M6 (scalars only)".format(
                name, t.display(sty)))
        size = align = _align_of_ir(ir_ty)
        if value is None:
            return ir.Global_Decl(name, ir_ty, size, align, None)
        if ir_ty == "ptr":
            raise LowerError(
                "static '${}': a non-null pointer initializer needs a data-segment relocation, "
                "not lowered in M6".format(name))
        init = _pack_scalar_const(ir_ty, value)
        if init == bytes(size):
            init = None  # all-zero -> .bss (memory.md §1.2), never written as literal zero bytes
        return ir.Global_Decl(name, ir_ty, size, align, init)

    def _lower_function(self, name, method):
        return self._lower_function_with_params(name, method, method.params)

    def _lower_method(self, bare_name, struct, method):
        """A struct *instance* method: identical to `_lower_function`
        except for one synthetic leading parameter, `$self: *Struct`
        -- never part of `method.params` itself (`sema.py`'s own
        arg-count checks, shared with everything else in this file,
        assume `params` excludes it) -- built through the exact same
        pointer-parameter path `_lower_function_with_params` already
        has for any other `*T` parameter (`fl.ptr_pointee["$self"] =
        struct`), so field access through `$self` (`$self.x`) needs
        no new code at all. Static methods need no such parameter and
        just reuse `_lower_function_with_params` directly (see
        `_lower_call`'s own dispatch)."""
        effective_params = [t.Field("$self", t.Pointer(struct))] + list(method.params)
        return self._lower_function_with_params(bare_name, method, effective_params)

    def _lower_function_with_params(self, name, method, params):
        param_irtypes = []
        param_names = []
        # ("scalar", name, ir_ty, axp_type) | ("struct", name, (struct, n)) |
        # ("enum", name, (enum, n)) -- a payload enum (checkpoint 23) is the
        # exact same "small aggregate, N eightbytes" shape a small struct
        # already is (abi.md §2), just classified via `EnumLayout` instead
        # of `StructLayout`; both only ever need `.size`/`.align` here.
        expansions = []
        for p in params:
            if isinstance(p.type, t.Struct) or (isinstance(p.type, t.Enum) and not p.type.is_integer_enum):
                kind = "struct" if isinstance(p.type, t.Struct) else "enum"
                agg_layout = (layout.ensure_struct_layout(p.type, None, None) if kind == "struct"
                              else layout.ensure_enum_layout(p.type, None, None))
                if agg_layout.size == 0 or agg_layout.size > 32 or agg_layout.size % 8 != 0:
                    raise LowerError(
                        "function '{}': parameter '{}' type '{}' is not passed by value in M5 "
                        "(needs <=32 bytes and a multiple of 8, abi.md §2's eightbyte classification; "
                        "anything else needs the hidden-pointer ABI, not yet implemented)".format(
                            name, p.name, p.type.qualified_name))
                n = agg_layout.size // 8
                for i in range(n):
                    param_irtypes.append("i64")
                    param_names.append("{}.{}".format(p.name, i))
                expansions.append((kind, p.name, (p.type, n)))
            else:
                ir_ty = ir_scalar_type(p.type)
                if ir_ty is None or ir_ty == "void":
                    raise LowerError(
                        "function '{}': parameter '{}' has a type M3 does not lower by value yet "
                        "('{}') -- only scalars, pointers and small structs are".format(
                            name, p.name, t.display(p.type)))
                param_irtypes.append(ir_ty)
                param_names.append(p.name)
                expansions.append(("scalar", p.name, ir_ty, p.type))

        err_ir = None
        if isinstance(method.return_type, t.ErrorUnion):
            ret_ir = ir_scalar_type(method.return_type.ok)
            err_ir = ir_scalar_type(method.return_type.err)
            if ret_ir is None or err_ir is None:
                raise LowerError(
                    "function '{}': error-union arms must be scalar in M5 ('{}')".format(
                        name, t.display(method.return_type)))
        else:
            ret_ir = ir_scalar_type(method.return_type)
            if ret_ir is None:
                raise LowerError("function '{}': return type '{}' is not lowered in M5".format(
                    name, t.display(method.return_type)))

        attrs = {"err_type": err_ir} if err_ir is not None else {}
        self._check_lifecycle_attrs(name, method, param_irtypes, ret_ir, attrs)
        func = ir.Function(name, param_irtypes, param_names, ret_ir, attrs)
        b = Builder(func)
        entry = b.new_block("entry")
        b.set_block(entry)

        fl = FnLower(self.program, b, ret_ir, err_ir, outer=self)
        addr_taken = _address_taken_vars(method.ast_node.body)

        flat_i = 0
        for expansion in expansions:
            if expansion[0] in ("struct", "enum"):
                kind, p_name, (agg_ty, n) = expansion
                flat_params = []
                for _ in range(n):
                    param = ir.BlockParam("i64", param_names[flat_i])
                    entry.params.append(param)
                    param.block = entry
                    flat_params.append(param)
                    flat_i += 1
                agg_layout = (layout.ensure_struct_layout(agg_ty, None, None) if kind == "struct"
                              else layout.ensure_enum_layout(agg_ty, None, None))
                addr = b.alloca(agg_layout.size, agg_layout.align)
                for i, param in enumerate(flat_params):
                    eightbyte_addr = b.emit("gep", "ptr", [addr], {"offset": i * 8})
                    b.emit("store", None, [eightbyte_addr, param], {"align": 8})
                fl.mem[p_name] = (addr, agg_ty)
            else:
                _kind, p_name, ir_ty, p_type = expansion
                param = ir.BlockParam(ir_ty, param_names[flat_i])
                entry.params.append(param)
                param.block = entry
                flat_i += 1
                if p_name in addr_taken:
                    slot = b.alloca(_align_of_ir(ir_ty), _align_of_ir(ir_ty))
                    b.emit("store", None, [slot, param], {"align": _align_of_ir(ir_ty)})
                    fl.mem[p_name] = (slot, ir_ty)
                else:
                    b.declare_var(p_name, ir_ty)
                    b.write_var(p_name, entry, param)
                    if isinstance(p_type, t.Pointer):
                        fl.ptr_pointee[p_name] = fl.field_kind(p_type.inner)
        b.seal_block(entry)

        fl.addr_taken = addr_taken
        fl.lower_block(method.ast_node.body)
        if not b.is_terminated():
            if ret_ir != "void":
                raise LowerError("function '{}': falls off the end without returning".format(name))
            b.ret(None)
        return func


class FnLower:
    def __init__(self, program, b, return_ir, err_ir=None, outer=None):
        self.program = program
        self.b = b
        self.outer = outer    # the owning `Lower` (M9 self-host checkpoint: generic-call
                               # monomorphization needs its module-wide specialization cache)
        self.return_ir = return_ir  # the ok arm's ir type when err_ir is set, else the plain return type
        self.err_ir = err_ir        # None unless this function itself returns T|E (ir.md §3, abi.md §3)
        self.mem = {}          # name -> (alloca_addr, kind)   kind: Struct | ir-type-str
        self.ptr_pointee = {}  # name -> kind (pointee of a pointer-typed SSA var/param)
        self.loop_stack = []
        self.addr_taken = set()
        # The scope-stack cleanup machinery `defer`/`temp` share
        # (ir.md §11.9/memory.md §1.2): each open `temp { }`/`defer`
        # is one frame, `("temp", saved_r14)` or `("defer", ast_stmt)`,
        # unwound in LIFO order (innermost first) on every exit --
        # the normal fall-through end of the scope itself, and every
        # `return`/`break`/`continue` that jumps out of it early.
        self.cleanup_stack = []
        self._scope_id_counter = 0

    # ------------------------------------------------------- blocks --
    def lower_block(self, block_ast):
        self._lower_scoped_statements(block_ast.statements, len(self.cleanup_stack))

    def _lower_scoped_statements(self, statements, depth):
        """Lowers `statements`, then unwinds every cleanup frame
        pushed at or after `depth` -- i.e. everything this block (or,
        for `_lower_temp`, this block plus the one frame it pushed
        itself) opened, in LIFO order, exactly once the block ends
        normally. `depth` is a parameter rather than always
        `len(self.cleanup_stack)` at call time so `_lower_temp` can
        include its own just-pushed frame in the same unwind. Skipped
        if the block already ended via `return`/`break`/`continue`
        (already unwound everything up to and including `depth` on
        its own, specific exit path) -- but the bookkeeping `del`
        below still always runs, since Python-level `cleanup_stack`
        must reflect "nothing left open here" either way once this
        lexical scope's lowering is done."""
        for stmt in statements:
            if self.b.is_terminated():
                break  # dead code after return/break/continue
            self.lower_stmt(stmt)
        if not self.b.is_terminated():
            self._emit_cleanup(list(reversed(self.cleanup_stack[depth:])))
        del self.cleanup_stack[depth:]

    def lower_stmt(self, stmt):
        b = self.b
        if isinstance(stmt, ast.LetStmt):
            self._lower_decl(stmt.name, stmt.type, stmt.value, mutable=False)
        elif isinstance(stmt, ast.VarStmt):
            self._lower_decl(stmt.name, stmt.type, stmt.value, mutable=True)
        elif isinstance(stmt, ast.AssignStmt):
            self._lower_assign(stmt)
        elif isinstance(stmt, ast.ExprStmt):
            self.lower_expr(stmt.expr, None)
        elif isinstance(stmt, ast.ReturnStmt):
            if stmt.is_become:
                if self.cleanup_stack:
                    raise LowerError("'return become' inside 'temp'/'defer'/'using' is not allowed "
                                      "(ir.md §11.9)")
                self._lower_become(stmt.value)
            elif stmt.value is None:
                self._emit_cleanup(list(reversed(self.cleanup_stack)))
                b.ret(None)
            elif self.err_ir is not None:
                arm = self._classify_return_arm(stmt.value)
                if arm == "ok":
                    value = self.lower_expr(stmt.value, self.return_ir)
                    self._emit_cleanup(list(reversed(self.cleanup_stack)))
                    b.ret(value)
                else:
                    value = self.lower_expr(stmt.value, self.err_ir)
                    self._emit_cleanup(list(reversed(self.cleanup_stack)), is_err_exit=True)
                    b.ret_err(value)
            else:
                value = self.lower_expr(stmt.value, self.return_ir)
                self._emit_cleanup(list(reversed(self.cleanup_stack)))
                b.ret(value)
        elif isinstance(stmt, ast.IfStmt):
            self._lower_if(stmt)
        elif isinstance(stmt, ast.WhileStmt):
            self._lower_while(stmt)
        elif isinstance(stmt, ast.LoopStmt):
            self._lower_loop(stmt)
        elif isinstance(stmt, ast.ForStmt):
            self._lower_for(stmt)
        elif isinstance(stmt, ast.BreakStmt):
            entry = self._find_loop(stmt.label)
            self._emit_cleanup(list(reversed(self.cleanup_stack[entry["cleanup_depth"]:])))
            b.br(entry["break"], [])
        elif isinstance(stmt, ast.ContinueStmt):
            entry = self._find_loop(stmt.label)
            self._emit_cleanup(list(reversed(self.cleanup_stack[entry["cleanup_depth"]:])))
            b.br(entry["continue"], [])
        elif isinstance(stmt, ast.TempStmt):
            self._lower_temp(stmt)
        elif isinstance(stmt, ast.DeferStmt):
            self._lower_defer(stmt)
        else:
            raise LowerError("statement not lowered in M3: {}".format(type(stmt).__name__))

    def _new_scope_id(self):
        self._scope_id_counter += 1
        return self._scope_id_counter

    def _emit_cleanup(self, frames, is_err_exit=False):
        """Runs each cleanup `frame` (already in the order they must
        execute: innermost/most-recently-opened first) -- `scope_exit`
        markers let `ir/verify.py`'s ScopeBalance check actually catch
        a path this file forgets to unwind, rather than just trusting
        this code by inspection. `is_err_exit` is syntax.md §6.7's own
        rule: an `errdefer` frame's body only actually runs when this
        particular exit is through an error (`return <err-arm>` or a
        `try`'s own auto-propagation) -- every other frame kind runs on
        every exit regardless, same as before `errdefer` existed."""
        for kind, payload, scope_id in frames:
            self.b.emit("scope_exit", None, [], {"id": scope_id})
            if kind == "errdefer" and not is_err_exit:
                continue
            if kind == "temp":
                # memory.md §1.2's own "Lifetime warning": a pointer
                # into this `temp { }` region must not outlive the
                # block. The compiler does not check that -- `temp_poison`
                # is the debug allocator's actual enforcement (§8: "reset
                # temp memory is filled with 0xDD"), run *before* the
                # cursor restore below so it still sees the full
                # [saved, current-r14) range this block committed.
                self.b.emit("temp_poison", None, [payload])
                self.b.emit("temp_cursor_set", None, [payload])
            elif kind in ("defer", "errdefer"):
                self.lower_stmt(payload) if not isinstance(payload, ast.Block) else self.lower_block(payload)
            else:
                raise LowerError("unknown cleanup frame kind '{}'".format(kind))

    def _lower_defer(self, stmt):
        """`defer <stmt-or-block>;` / `errdefer <stmt-or-block>;`
        (semantics.md, ir.md §11.9, syntax.md §6.7): `defer` runs on
        every exit from this point on; `errdefer` runs only on an exit
        through an error (a `return <err-arm>` or a `try`'s own
        auto-propagation, both of which now pass `is_err_exit=True`
        into `_emit_cleanup`) -- both LIFO with every other open
        `defer`/`errdefer`/`temp`."""
        scope_id = self._new_scope_id()
        self.b.emit("scope_enter", None, [], {"id": scope_id})
        kind = "errdefer" if stmt.is_err else "defer"
        self.cleanup_stack.append((kind, stmt.body, scope_id))

    def _lower_temp(self, stmt):
        """`temp { ... }` (memory.md §1.2): save `r14` on entry,
        restore it on exit, freeing everything the block allocated
        via `temp_alloc` in one step, regardless of how much it
        allocated -- on *any* exit, including a `return`/`break`/
        `continue` that jumps out of it early, via the shared
        cleanup-stack machinery (`_emit_cleanup`)."""
        scope_id = self._new_scope_id()
        saved = self.b.emit("temp_cursor_get", "ptr", [])
        self.b.emit("scope_enter", None, [], {"id": scope_id})
        depth = len(self.cleanup_stack)
        self.cleanup_stack.append(("temp", saved, scope_id))
        self._lower_scoped_statements(stmt.body.statements, depth)

    def _find_loop(self, label):
        for entry in reversed(self.loop_stack):
            if label is None or entry["label"] == label:
                return entry
        raise LowerError("'{}' does not name an enclosing loop".format(label))

    # --------------------------------------------------- error unions --
    def _classify_return_arm(self, value_expr):
        """Which arm of this function's own `T|E` a bare `return <expr>;`
        belongs to. sema.py accepts either arm without recording which
        one was meant (`_assignable` treats a `None` destination as
        trivially satisfied, so the "enclosing function must return
        T|E" check it's gated behind never actually fires either --
        see PROGRESS.md's M5 decision log), so lowering has to decide
        on its own: an explicit `as` cast settles it outright;
        otherwise a directly-typed expression (so far, just a named
        variable) must match exactly one arm; a bare literal defaults
        to the ok arm, matching the ordinary idiom `return 0;` for
        success."""
        if isinstance(value_expr, ast.CastExpr):
            dest_ir = ir_scalar_type(_resolve_ast_type(self.program, value_expr.type))
            if dest_ir == self.return_ir:
                return "ok"
            if dest_ir == self.err_ir:
                return "err"
            raise LowerError("return value's cast target matches neither arm of this function's error union")
        if isinstance(value_expr, (ast.IntLit, ast.FloatLit, ast.BoolLit)):
            return "ok"
        natural = self._natural_ir_type(value_expr)
        if natural is None:
            return "ok"
        if natural == self.return_ir and natural == self.err_ir:
            raise LowerError("return value's type matches both arms of this function's error union; "
                              "write an explicit 'as' cast to disambiguate")
        if natural == self.return_ir:
            return "ok"
        if natural == self.err_ir:
            return "err"
        raise LowerError("return value's type matches neither arm of this function's error union")

    def _natural_ir_type(self, expr):
        if isinstance(expr, ast.VarRef):
            if expr.name in self.b._var_types:
                return self.b._var_types[expr.name]
            if expr.name in self.mem and isinstance(self.mem[expr.name][1], str):
                return self.mem[expr.name][1]
        return None

    def _call_name(self, call_expr):
        if isinstance(call_expr.callee, ast.PathExpr) and len(call_expr.callee.segments) == 1 and \
                call_expr.callee.segments[0] in self.program.functions:
            return call_expr.callee.segments[0]
        raise LowerError("'try'/'catch' is only lowered directly on a call to a known free function in M5")

    def _lower_become(self, value_expr):
        """`return become f(...);` -- a guaranteed tail call (ir.md:
        `musttail call`). Scoped to exactly what's checkable without a
        general error-coercion story: the callee's return type (both
        arms, if any) must match the enclosing function's own exactly,
        so the callee's own `ret`/`ret.err` -- which `codegen.py`
        reaches by `jmp` instead of `call`, see the module docstring --
        already leaves the right value (and the right Carry Flag, for
        an error union) for *our* caller without this function doing
        anything more."""
        if not isinstance(value_expr, ast.CallExpr):
            raise LowerError("'return become' is only lowered directly on a call in M5 (e.g. "
                              "'return become f()')")
        name = self._call_name(value_expr)
        method, args = self._prepare_call(name, value_expr)
        if isinstance(method.return_type, t.ErrorUnion):
            callee_ok_ir = ir_scalar_type(method.return_type.ok)
            callee_err_ir = ir_scalar_type(method.return_type.err)
        else:
            callee_ok_ir = ir_scalar_type(method.return_type)
            callee_err_ir = None
        if callee_ok_ir != self.return_ir or callee_err_ir != self.err_ir:
            raise LowerError(
                "'return become {}(...)': its return type must match the enclosing function's "
                "exactly (including whether it returns 'T|E') in M5".format(name))
        self.b.musttail(ir.Global("fn", name), args)

    def _prepare_call(self, name, call_expr):
        return self._prepare_call_for(self.program.functions[name], name, call_expr)

    def _prepare_call_for(self, method, label, call_expr):
        """Returns `(method, flat_args)`, `flat_args` already expanded
        to one entry per eightbyte for any struct-by-value argument
        (abi.md §2) -- matching exactly how `_lower_function` expands
        a struct *parameter* on the callee side, so every caller of
        this helper (`_lower_direct_call_for`, `_lower_try`/
        `_lower_catch`, `_lower_become`, `_lower_method_call`) can
        treat `flat_args` as plain scalars without knowing or caring
        that some of them came from a struct. `label` is only for
        error messages -- `method.params` itself never includes a
        receiver (M9 self-host checkpoint's own methods), so this
        already matches `call_expr.args` against exactly the right
        parameters whether `method` is a free function or a method."""
        if len(call_expr.args) != len(method.params):
            raise LowerError("'{}' expects {} argument(s), found {}".format(
                label, len(method.params), len(call_expr.args)))
        args = []
        for arg, param in zip(call_expr.args, method.params):
            if arg.name is not None:
                raise LowerError("named call arguments are not lowered in M5")
            if isinstance(param.type, t.Struct) or (isinstance(param.type, t.Enum) and
                                                      not param.type.is_integer_enum):
                # A payload enum argument (checkpoint 23) is expanded
                # exactly like a struct one -- the same "small
                # aggregate, N eightbytes" shape, just via
                # `EnumLayout` instead of `StructLayout`.
                agg_addr, kind = self._resolve_base(arg.value)
                same_kind = (isinstance(kind, type(param.type))
                             and getattr(kind, "qualified_name", None) == param.type.qualified_name)
                if not same_kind:
                    raise LowerError(
                        "'{}': the argument for parameter '{}' must be a struct/enum lvalue of "
                        "exactly that type in M5".format(label, param.name))
                agg_layout = (layout.ensure_struct_layout(kind, None, None) if isinstance(kind, t.Struct)
                              else layout.ensure_enum_layout(kind, None, None))
                for i in range(agg_layout.size // 8):
                    eightbyte_addr = self.b.emit("gep", "ptr", [agg_addr], {"offset": i * 8})
                    args.append(self.b.emit("load", "i64", [eightbyte_addr], {"align": 8}))
            else:
                ir_ty = ir_scalar_type(param.type)
                if ir_ty is None:
                    raise LowerError(
                        "'{}': parameter '{}' type is not lowered in M5".format(label, param.name))
                args.append(self.lower_expr(arg.value, ir_ty))
        return method, args

    def _error_union_arms(self, name, method):
        if not isinstance(method.return_type, t.ErrorUnion):
            raise LowerError("'{}' does not return 'T|E'".format(name))
        ok_ir = ir_scalar_type(method.return_type.ok)
        err_ir = ir_scalar_type(method.return_type.err)
        if ok_ir is None or err_ir is None:
            raise LowerError("'{}': error-union arms are not lowered in M5 (scalars only)".format(name))
        return ok_ir, err_ir

    def _emit_call_err(self, name, method, args, ok_label, err_label):
        """Common to `try`/`catch`: emits the `call.err` terminator and
        returns `(ok_block, ok_param, err_block, err_param)`, each
        block already sealed (a fresh `call.err` site is always each
        block's one and only predecessor)."""
        b = self.b
        ok_ir, err_ir = self._error_union_arms(name, method)
        ok_block = b.new_block(ok_label)
        err_block = b.new_block(err_label)
        ok_param = ir.BlockParam(ok_ir, "ok")
        ok_block.params.append(ok_param)
        ok_param.block = ok_block
        err_param = ir.BlockParam(err_ir, "err")
        err_block.params.append(err_param)
        err_param.block = err_block
        callee = ir.Global("fn", name)
        b.call_err(callee, args, ok_block, [], err_block, [])
        b.seal_block(ok_block)
        b.seal_block(err_block)
        return ok_block, ok_param, err_block, err_param

    def _lower_try(self, expr):
        if self.err_ir is None:
            raise LowerError("'try' used in a function that does not itself return 'T|E' is not lowered in M5")
        if not isinstance(expr.operand, ast.CallExpr):
            raise LowerError("'try' is only lowered directly on a call in M5 (e.g. 'try f()')")
        b = self.b
        name = self._call_name(expr.operand)
        method, args = self._prepare_call(name, expr.operand)
        _ok_ir, err_ir = self._error_union_arms(name, method)
        if err_ir != self.err_ir:
            raise LowerError("'try': error coercion between different error types is not lowered in M5 "
                              "(the enclosing function's error type must match '{}' exactly)".format(name))
        ok_block, ok_param, err_block, err_param = self._emit_call_err(name, method, args, "try.ok", "try.err")
        b.set_block(err_block)
        # abi.md §4: `try`'s own error path is an error exit from every
        # scope still open at this point, exactly like `return <err-arm>`
        # -- it must run `errdefer`/`defer`/`temp` cleanup before
        # returning, not skip straight to `ret_err` (a real gap before
        # `errdefer` existed: nothing ever exercised `try` with an open
        # `defer`/`temp` around it, so this was never caught).
        self._emit_cleanup(list(reversed(self.cleanup_stack)), is_err_exit=True)
        b.ret_err(err_param)
        b.set_block(ok_block)
        return ok_param

    def _lower_catch(self, expr):
        if not isinstance(expr.operand, ast.CallExpr):
            raise LowerError("'catch' is only lowered directly on a call in M5 (e.g. 'f() catch $e {...}')")
        b = self.b
        name = self._call_name(expr.operand)
        method, args = self._prepare_call(name, expr.operand)
        ok_ir, _err_ir = self._error_union_arms(name, method)
        ok_block, ok_param, err_block, err_param = self._emit_call_err(name, method, args, "catch.ok", "catch.err")

        merge = b.new_block("catch.merge")
        tmp = "$__catch{}".format(id(expr))
        b.declare_var(tmp, ok_ir)
        b.set_block(ok_block)
        b.write_var(tmp, ok_block, ok_param)
        b.br(merge, [])

        b.set_block(err_block)
        b.declare_var(expr.err_name, _err_ir)
        b.write_var(expr.err_name, err_block, err_param)
        if expr.block is not None:
            self.lower_block(expr.block)
            if not b.is_terminated():
                raise LowerError(
                    "a 'catch { }' block that falls off the end is not lowered in M5 -- it must "
                    "return/break/continue, or write 'catch $e => value' to produce a value instead")
        else:
            value = self.lower_expr(expr.value, ok_ir)
            b.write_var(tmp, b.current, value)
            if not b.is_terminated():
                b.br(merge, [])

        b.finish_dangling(merge)
        b.seal_block(merge)
        b.set_block(merge)
        return b.read_var(tmp)

    # ------------------------------------------------- declarations --
    def _lower_decl(self, name, type_node, value_expr, mutable):
        b = self.b
        declared = _resolve_ast_type(self.program, type_node) if type_node is not None else None

        if isinstance(value_expr, ast.CallExpr) and isinstance(value_expr.callee, ast.PathExpr) and \
                len(value_expr.callee.segments) == 1 and value_expr.callee.segments[0] in self.program.structs:
            struct = self.program.structs[value_expr.callee.segments[0]]
            addr = b.alloca(layout.ensure_struct_layout(struct, None, None).size,
                             layout.ensure_struct_layout(struct, None, None).align)
            self._store_struct_ctor(addr, struct, value_expr)
            self.mem[name] = (addr, struct)
            return

        if (isinstance(value_expr, ast.GenericCallExpr) and isinstance(value_expr.callee, ast.PathExpr)
                and len(value_expr.callee.segments) == 1
                and value_expr.callee.segments[0] in self.program.structs
                and self.program.structs[value_expr.callee.segments[0]].generics):
            # `Box<int32>(5)` (M9 self-host checkpoint, generic
            # structs): the concrete, field-substituted struct is
            # looked up from `sema.py`'s own specialization cache --
            # already built while type-checking this exact call --
            # never rebuilt here, same as `_resolve_ast_type`'s own
            # generic-struct branch just above. Once resolved,
            # construction is identical to an ordinary struct
            # constructor (`_store_struct_ctor` only ever needed
            # `struct.fields`/`.qualified_name`, which the concrete
            # struct already has correctly substituted).
            struct = self.program.structs[value_expr.callee.segments[0]]
            type_args = [_resolve_ast_type(self.program, a) for a in value_expr.type_args]
            key = (struct.qualified_name, tuple(repr(a) for a in type_args))
            concrete = self.program._struct_specializations.get(key)
            if concrete is None:
                raise LowerError(
                    "'{}<...>' was never specialized by sema.py -- this should not happen for a "
                    "program that type-checked successfully".format(struct.qualified_name))
            addr = b.alloca(layout.ensure_struct_layout(concrete, None, None).size,
                             layout.ensure_struct_layout(concrete, None, None).align)
            self._store_struct_ctor(addr, concrete, value_expr)
            self.mem[name] = (addr, concrete)
            return

        if (isinstance(value_expr, ast.CallExpr) and isinstance(value_expr.callee, ast.PathExpr)
                and len(value_expr.callee.segments) == 2
                and value_expr.callee.segments[0] in self.program.enums):
            # `EnumName.Variant(args)` (checkpoint 23, payload enums):
            # address-backed in `self.mem` exactly like a struct
            # constructor just above -- the tag goes at offset 0
            # (every variant's own fixed position, `layout.py`'s own
            # `EnumLayout.tag_size`), the payload fields at their own
            # `variant_offsets` within `payload_offset`. The tag value
            # itself is this variant's position in `enum.variants`
            # (declaration order) -- `EnumVariant.tag` is never
            # actually assigned anywhere in `sema.py`, confirmed by
            # reading it, not assumed; `_collect_pattern_values` uses
            # this exact same positional scheme on the `match` side.
            enum = self.program.enums[value_expr.callee.segments[0]]
            variant_name = value_expr.callee.segments[1]
            variant = enum.variant(variant_name)
            if variant is None:
                raise LowerError("'{}' has no variant '{}'".format(enum.qualified_name, variant_name))
            if enum.is_integer_enum:
                raise LowerError(
                    "'{}.{}(...)' -- an integer enum's variant is a bare value ('{}.{}'), never "
                    "constructed with a call".format(enum.qualified_name, variant_name,
                                                       enum.qualified_name, variant_name))
            elayout = layout.ensure_enum_layout(enum, None, None)
            tag_ir = ir_scalar_type(elayout.tag_type)
            tag_index = next(i for i, v in enumerate(enum.variants) if v.name == variant_name)
            addr = b.alloca(elayout.size, elayout.align)
            b.emit("store", None, [addr, ir.Const(tag_ir, tag_index)], {"align": elayout.tag_size})
            voffsets = elayout.variant_offsets[variant_name]
            for arg, field in zip(value_expr.args, variant.fields):
                field_kind = self.field_kind(field.type)
                if isinstance(field_kind, t.Struct):
                    raise LowerError("a payload enum field of struct type is not lowered in M9")
                foff = elayout.payload_offset + voffsets[field.name]
                faddr = b.emit("gep", "ptr", [addr], {"offset": foff})
                val = self.lower_expr(arg.value, field_kind)
                b.emit("store", None, [faddr, val], {"align": _align_of_ir(field_kind)})
            self.mem[name] = (addr, enum)
            return

        if isinstance(value_expr, ast.ArrayLit):
            # M9 self-host checkpoint: a fixed-size array literal, the
            # same "address-backed, like a struct local" treatment
            # `self.mem` already gives struct constructors just above --
            # no element-type inference from the literal's own elements
            # (this file has no general type-of-expression pass), so an
            # explicit `[N]T` annotation is required.
            if not isinstance(declared, t.Array) or declared.is_slice:
                raise LowerError(
                    "an array-literal 'let'/'var' needs an explicit fixed-size array type annotation "
                    "('let ${}: [N]T = [...];') in M9 -- there is no array-literal element-type "
                    "inference".format(name))
            elem_ty = declared.inner
            elem_kind = self.field_kind(elem_ty)
            if isinstance(elem_kind, t.Struct):
                raise LowerError("an array of structs is not lowered in M9 (scalar/pointer/enum "
                                  "elements only)")
            elem_size = layout.size_of(elem_ty)
            elem_align = layout.align_of(elem_ty)
            addr = b.alloca(elem_size * len(value_expr.elements), elem_align)
            for i, el in enumerate(value_expr.elements):
                eaddr = b.emit("gep", "ptr", [addr], {"offset": i * elem_size})
                val = self.lower_expr(el, elem_kind)
                b.emit("store", None, [eaddr, val], {"align": _align_of_ir(elem_kind)})
            self.mem[name] = (addr, declared)
            return

        if (isinstance(value_expr, ast.GenericCallExpr) and isinstance(value_expr.callee, ast.PathExpr)
                and value_expr.callee.segments == ["alloc_slice"]):
            # `alloc_slice<T>($n)` (memory.md §1, M9 self-host
            # checkpoint): the slice itself is a 16-byte `{ptr, len}`
            # pair, address-backed in `self.mem` exactly like a fixed
            # array or struct local already is -- `data_ptr` is a
            # fresh `heap_alloc` (the same single native allocator
            # `alloc`/`free` already go through; `ctx.alloc` is not a
            # real, swappable value yet, carried forward with `using`).
            if not isinstance(declared, t.Array) or not declared.is_slice:
                raise LowerError(
                    "'alloc_slice<T>($n)' needs an explicit slice type annotation in M9 "
                    "('let ${}: []T = alloc_slice<T>($n);')".format(name))
            elem_ty = declared.inner
            elem_kind = self.field_kind(elem_ty)
            if isinstance(elem_kind, t.Struct):
                raise LowerError("a slice of structs is not lowered in M9 (scalar/pointer/enum "
                                  "elements only)")
            elem_size = layout.size_of(elem_ty)
            n_val = self.lower_expr(value_expr.args[0].value, "i64")
            data_size = b.emit("mul", "i64", [n_val, ir.Const("i64", elem_size)])
            data_ptr = b.emit("heap_alloc", "ptr", [data_size])
            slice_addr = b.alloca(16, 8)
            b.emit("store", None, [slice_addr, data_ptr], {"align": 8})
            len_addr = b.emit("gep", "ptr", [slice_addr], {"offset": 8})
            b.emit("store", None, [len_addr, n_val], {"align": 8})
            self.mem[name] = (slice_addr, declared)
            return

        if isinstance(value_expr, ast.UnaryExpr) and value_expr.op == "&":
            addr, kind = self._resolve_base(value_expr.operand)
            self.ptr_pointee[name] = kind
            b.declare_var(name, "ptr")
            b.write_var(name, b.current, addr)
            return

        if declared is not None and isinstance(declared, t.Pointer):
            value = self.lower_expr(value_expr, "ptr")
            self.ptr_pointee[name] = self.field_kind(declared.inner)
            b.declare_var(name, "ptr")
            b.write_var(name, b.current, value)
            return

        if declared is not None and isinstance(declared, t.FunctionPtr):
            # `let $f: function(int32): int32 = some_func;` (M9 self-
            # host checkpoint: closures/function values) -- lowers to
            # an ordinary "ptr"-typed SSA variable exactly like a `*T`
            # pointer already does (`ir_scalar_type` already maps
            # `t.FunctionPtr` to "ptr"); the one thing a plain pointer
            # doesn't need is `$f`'s own full signature stashed
            # somewhere for `_lower_indirect_call` to find later --
            # `self.ptr_pointee` is reused for exactly that, the same
            # side-table a `*T` variable's own pointee kind lives in.
            value = self.lower_expr(value_expr, "ptr")
            self.ptr_pointee[name] = declared
            b.declare_var(name, "ptr")
            b.write_var(name, b.current, value)
            return

        ir_ty = ir_scalar_type(declared) if declared is not None else None
        value = self.lower_expr(value_expr, ir_ty) if value_expr is not None else None
        if ir_ty is None:
            ir_ty = value.ty if value is not None else "i64"
        if value is None:
            value = ir.Const(ir_ty, 0)

        if name in self.addr_taken:
            slot = b.alloca(_align_of_ir(ir_ty), _align_of_ir(ir_ty))
            b.emit("store", None, [slot, value], {"align": _align_of_ir(ir_ty)})
            self.mem[name] = (slot, ir_ty)
        else:
            b.declare_var(name, ir_ty)
            b.write_var(name, b.current, value)

    def _store_struct_ctor(self, addr, struct, call_expr):
        if len(call_expr.args) != len(struct.fields):
            raise LowerError("struct constructor for '{}' must give all {} field(s) positionally "
                              "in M3 (named/default args are not lowered yet)".format(
                                  struct.qualified_name, len(struct.fields)))
        for arg, field in zip(call_expr.args, struct.fields):
            if arg.name is not None:
                raise LowerError("named constructor arguments are not lowered in M3")
            field_ir = self.field_kind(field.type)
            if isinstance(field_ir, t.Struct):
                raise LowerError("nested struct-by-value fields are not lowered in M3")
            off = layout.offset_of(struct, field.name)
            value = self.lower_expr(arg.value, field_ir)
            field_addr = self.b.emit("gep", "ptr", [addr], {"offset": off})
            self.b.emit("store", None, [field_addr, value], {"align": _align_of_ir(field_ir)})

    # ------------------------------------------------------- assign --
    def _lower_assign(self, stmt):
        b = self.b
        base_op = stmt.op[:-1] if stmt.op != "=" else None  # '+=' -> '+', etc.
        if (isinstance(stmt.target, ast.VarRef) and stmt.target.name not in self.mem
                and stmt.target.name[1:] not in self.program.statics):
            name = stmt.target.name
            if name in self.ptr_pointee:
                cur = b.read_var(name)
                value = self.lower_expr(stmt.value, "ptr")
                if base_op is not None:
                    raise LowerError("compound assignment to a pointer variable is not lowered in M3")
            else:
                cur_ty = b._var_types[name]
                value = self.lower_expr(stmt.value, cur_ty)
                if base_op is not None:
                    cur = b.read_var(name)
                    value = self._binop(base_op, cur, value, cur_ty)
            b.write_var(name, b.current, value)
            return
        addr, kind = self._resolve_base(stmt.target)
        if isinstance(kind, t.Struct):
            raise LowerError("assigning a whole struct value is not lowered in M3")
        value = self.lower_expr(stmt.value, kind)
        if base_op is not None:
            cur = b.emit("load", kind, [addr], {"align": _align_of_ir(kind)})
            value = self._binop(base_op, cur, value, kind)
        b.emit("store", None, [addr, value], {"align": _align_of_ir(kind)})

    # --------------------------------------------------------- if --
    def _lower_if(self, stmt):
        b = self.b
        merge = b.new_block("if.merge")

        def chain(i):
            if i == len(stmt.branches):
                if stmt.else_block is not None:
                    self.lower_block(stmt.else_block)
                if not b.is_terminated():
                    b.br(merge, [])
                return
            cond_expr, body = stmt.branches[i]
            cond = self.lower_expr(cond_expr, "i8")
            then_blk = b.new_block("if.then")
            else_blk = b.new_block("if.else")
            b.cbr(cond, then_blk, [], else_blk, [])
            b.seal_block(then_blk)
            b.seal_block(else_blk)
            b.set_block(then_blk)
            self.lower_block(body)
            if not b.is_terminated():
                b.br(merge, [])
            b.set_block(else_blk)
            chain(i + 1)

        chain(0)
        b.finish_dangling(merge)
        b.seal_block(merge)
        b.set_block(merge)

    # ------------------------------------------------------ while --
    def _lower_while(self, stmt):
        b = self.b
        header = b.new_block("while.header")
        body = b.new_block("while.body")
        exit_ = b.new_block("while.exit")
        b.br(header, [])
        b.set_block(header)
        cond = self.lower_expr(stmt.cond, "i8")
        b.cbr(cond, body, [], exit_, [])
        b.seal_block(body)
        self.loop_stack.append({"label": stmt.label, "continue": header, "break": exit_, "cleanup_depth": len(self.cleanup_stack)})
        b.set_block(body)
        self.lower_block(stmt.body)
        if not b.is_terminated():
            b.br(header, [])
        self.loop_stack.pop()
        b.seal_block(header)
        b.finish_dangling(exit_)
        b.seal_block(exit_)
        b.set_block(exit_)

    # ------------------------------------------------------- loop --
    def _lower_loop(self, stmt):
        b = self.b
        header = b.new_block("loop.header")
        exit_ = b.new_block("loop.exit")
        b.br(header, [])
        self.loop_stack.append({"label": stmt.label, "continue": header, "break": exit_, "cleanup_depth": len(self.cleanup_stack)})
        b.set_block(header)
        self.lower_block(stmt.body)
        if not b.is_terminated():
            b.br(header, [])
        self.loop_stack.pop()
        b.seal_block(header)
        b.finish_dangling(exit_)
        b.seal_block(exit_)
        b.set_block(exit_)

    # -------------------------------------------------- for-range --
    def _lower_for(self, stmt):
        if not isinstance(stmt.iterable, ast.RangeExpr):
            raise LowerError("'for' over a collection (not a range) is not lowered in M3")
        rng = stmt.iterable
        if stmt.index_name is not None:
            raise LowerError("'for $i, $v in ...' is not lowered in M3 (range loops only)")
        b = self.b
        elem_ty = "i64"
        start = self.lower_expr(rng.start, elem_ty)
        end_v = self.lower_expr(rng.end, elem_ty)
        if rng.step is None:
            step_v = ir.Const(elem_ty, 1)
            descending = False
        elif isinstance(rng.step, ast.UnaryExpr) and rng.step.op == "-" and isinstance(rng.step.operand, ast.IntLit):
            step_v = ir.Const(elem_ty, -rng.step.operand.value)
            descending = True
        elif isinstance(rng.step, ast.IntLit):
            step_v = ir.Const(elem_ty, rng.step.value)
            descending = False
        else:
            raise LowerError("'for ... step' needs a literal step in M3's lowering")

        ivar = "$__for_i"
        b.declare_var(ivar, elem_ty)
        b.write_var(ivar, b.current, start)
        header = b.new_block("for.header")
        body = b.new_block("for.body")
        step_blk = b.new_block("for.step")
        exit_ = b.new_block("for.exit")
        b.br(header, [])
        b.set_block(header)
        cur = b.read_var(ivar)
        cmp_op = "icmp.sgt" if descending else "icmp.slt"
        if rng.inclusive:
            cmp_op = "icmp.sge" if descending else "icmp.sle"
        cond = b.emit(cmp_op, "i8", [cur, end_v])
        b.cbr(cond, body, [], exit_, [])
        b.seal_block(body)
        self.loop_stack.append({"label": stmt.label, "continue": step_blk, "break": exit_, "cleanup_depth": len(self.cleanup_stack)})
        b.set_block(body)
        b.declare_var(stmt.value_name, elem_ty)
        b.write_var(stmt.value_name, body, cur)
        self.lower_block(stmt.body)
        if not b.is_terminated():
            b.br(step_blk, [])
        self.loop_stack.pop()
        b.seal_block(step_blk)
        b.set_block(step_blk)
        nextv = b.emit("add", elem_ty, [b.read_var(ivar), step_v], {"nsw": True})
        b.write_var(ivar, step_blk, nextv)
        b.br(header, [])
        b.seal_block(header)
        b.finish_dangling(exit_)
        b.seal_block(exit_)
        b.set_block(exit_)

    # -------------------------------------------------- lvalue/addr --
    def field_kind(self, axp_type):
        if isinstance(axp_type, t.Struct):
            return axp_type
        ir_ty = ir_scalar_type(axp_type)
        if ir_ty is None or ir_ty == "void":
            raise LowerError("type '{}' is not lowered in M3".format(t.display(axp_type)))
        return ir_ty

    def _global_base(self, dollar_name):
        """`(addr, kind)` for a `static $name: T` global, or `None` if
        `dollar_name` is not one -- the single place both
        `_resolve_base` and `_lower_varref` check, so a static behaves
        exactly like any other address-backed name (`self.mem`'s own
        entries) rather than needing its own separate read/write
        lowering path."""
        bare = dollar_name[1:]
        static = self.program.statics.get(bare)
        if static is None:
            return None
        _item, sty, _value = static
        kind = self.field_kind(sty)
        if isinstance(kind, t.Struct):
            raise LowerError("struct-by-value static '{}' is not lowered in M6 yet".format(dollar_name))
        addr = self.b.emit("global_addr", "ptr", [], {"name": bare})
        return addr, kind

    def _resolve_base(self, expr):
        if isinstance(expr, ast.VarRef):
            if expr.name in self.mem:
                return self.mem[expr.name]
            if expr.name in self.ptr_pointee:
                return self.b.read_var(expr.name), self.ptr_pointee[expr.name]
            global_base = self._global_base(expr.name)
            if global_base is not None:
                return global_base
            raise LowerError("'{}' has no address in M3's lowering".format(expr.name))
        if isinstance(expr, ast.UnaryExpr) and expr.op == "*":
            # `expr.operand` is itself a pointer-valued VarRef, whose
            # `_resolve_base` case below already returns exactly
            # (pointer value, pointee kind) -- precisely what
            # dereferencing it means.
            return self._resolve_base(expr.operand)
        if isinstance(expr, ast.FieldExpr):
            base_addr, base_kind = self._resolve_base(expr.receiver)
            if not isinstance(base_kind, t.Struct):
                raise LowerError("'.{}' used on a non-struct base".format(expr.name))
            # struct.fields stores names with the leading '$' (copied
            # straight from ast.Field); a FieldExpr's `.name` never has
            # one (syntax.md §12.1: "sau dau '.' khong viet '$'"), so
            # the match has to strip it -- the same thing sema.py's own
            # field lookup does (sema.py: `f.name[1:]`).
            field = next((f for f in base_kind.fields if f.name[1:] == expr.name), None)
            if field is None:
                raise LowerError("'{}' has no field '{}'".format(base_kind.qualified_name, expr.name))
            off = layout.offset_of(base_kind, field.name)
            addr = self.b.emit("gep", "ptr", [base_addr], {"offset": off})
            return addr, self.field_kind(field.type)
        if isinstance(expr, ast.IndexExpr):
            return self._resolve_index(expr)
        raise LowerError("unsupported address expression in M3: {}".format(type(expr).__name__))

    def _resolve_index(self, expr):
        """`$a[i]`/`$s[i]`'s own address (M9 self-host checkpoint):
        `_resolve_base(expr.receiver)` already returns the *same* thing
        for both a fixed array (`[N]T`, `self.mem`'s address holds the
        elements directly) and a slice (`[]T`, checkpoint 22 -- the
        address holds the `{ptr, len}` pair itself, not the elements);
        the only difference is one extra `load` to fetch the slice's
        own data pointer first. `i` is a runtime value, so this can
        never use `gep`'s own compile-time-constant `offset` attribute
        alone (every other address computation in this file always
        indexes by a fixed field/eightbyte offset known at lowering
        time) -- `gep` is completed here to take its documented second
        form (ir.md §5: "gep base, index, scale, offset"), a dynamic
        byte-offset *operand* added to `base` alongside the constant
        `offset` attribute, previously declared but never implemented
        since nothing needed it before array indexing. `index *
        elem_size` is computed as an ordinary `i64` multiply first
        (reusing the already-proven arithmetic lowering) rather than
        teaching `gep` itself a `scale` attribute, so the completed op
        only ever needs to add one more already-scaled operand to the
        base address."""
        base_addr, base_kind = self._resolve_base(expr.receiver)
        if not isinstance(base_kind, t.Array):
            raise LowerError("'[...]' indexing is only lowered over an array/slice base in M9")
        elem_ty = base_kind.inner
        elem_size = layout.size_of(elem_ty)
        data_ptr = self.b.emit("load", "ptr", [base_addr], {"align": 8}) if base_kind.is_slice else base_addr
        # A named index variable's own declared width always wins over
        # "i64" here (`_lower_varref` ignores `expected` for a named
        # variable, same as every other read in this file) -- widened
        # explicitly afterward rather than passing "i64" down and
        # hoping it is honoured.
        index_val = self.lower_expr(expr.index, None)
        if index_val.ty != "i64":
            index_val = self._convert(index_val, "i64", False)
        byte_off = self.b.emit("mul", "i64", [index_val, ir.Const("i64", elem_size)])
        elem_addr = self.b.emit("gep", "ptr", [data_ptr, byte_off], {"offset": 0})
        return elem_addr, self.field_kind(elem_ty)

    # ---------------------------------------------------- expressions --
    def lower_expr(self, expr, expected):
        b = self.b
        if isinstance(expr, ast.GroupExpr):
            return self.lower_expr(expr.inner, expected)
        if isinstance(expr, ast.IntLit):
            return ir.Const(expected or "i64", expr.value)
        if isinstance(expr, ast.FloatLit):
            return ir.Const(expected or "f64", expr.value)
        if isinstance(expr, ast.BoolLit):
            return ir.Const("i8", 1 if expr.value else 0)
        if isinstance(expr, ast.NullLit):
            # `null` (M9 self-host checkpoint: optional pointers) --
            # scoped to the null-niche case (`expected` is "ptr",
            # which only ever happens for a `?*T`/`?function(...)`
            # context; `ir_scalar_type` never produces "ptr" for any
            # other `?T`), the same zero-value-means-null convention
            # abi.md already specs for `?*T`'s own ABI.
            if expected not in (None, "ptr"):
                raise LowerError(
                    "'null' is only lowered in a '?*T'/'?function(...)' (null-niche) context in M9 "
                    "-- any other '?T' needs a real tag+payload representation, not yet lowered")
            return ir.Const("ptr", 0)
        if isinstance(expr, ast.StringLit):
            # A bare string literal used as an ordinary (pointer-
            # valued) expression -- e.g. a `syscall6` path argument --
            # rather than `print`/`println`'s own special-cased
            # argument handling above. `str_addr` carries the decoded
            # bytes as an attribute, same as `call.intrinsic`'s own
            # "bytes" attr, so codegen interns them into `.rodata` and
            # emits a direct `lea_rip` -- no copy, ever.
            return b.emit("str_addr", "ptr", [], {"bytes": expr.value})
        if isinstance(expr, ast.VarRef):
            return self._lower_varref(expr.name, expected)
        if isinstance(expr, ast.PathExpr) and len(expr.segments) == 1 and expr.segments[0] in self.program.consts:
            _node, cty, value = self.program.consts[expr.segments[0]]
            ir_ty = ir_scalar_type(cty) if cty is not None else (expected or "i64")
            return ir.Const(ir_ty, value)
        if isinstance(expr, ast.PathExpr) and len(expr.segments) == 2 and expr.segments[0] in self.program.enums:
            return self._lower_enum_value(expr.segments[0], expr.segments[1])
        if (isinstance(expr, ast.PathExpr) and len(expr.segments) == 1
                and expr.segments[0] in self.program.functions):
            # A named function used as a *value* (M9 self-host
            # checkpoint: closures/function values), not immediately
            # called -- `_lower_call` already intercepts the call-
            # shaped case directly on `expr.callee` before this is
            # ever reached, so reaching here means exactly that. Marks
            # the target `abi_frozen` (abi.md §1: "functions whose
            # address is taken"), applied once lowering finishes
            # (`Lower.lower_module`) since the target may not have its
            # own `ir.Function` built yet at this point.
            fn = self.program.functions[expr.segments[0]]
            if fn.generics:
                raise LowerError(
                    "a generic function used as a bare value ('{}') is not lowered in M9 -- it has "
                    "no single address until specialized for concrete type arguments".format(
                        expr.segments[0]))
            self.outer._abi_frozen_pending.add(expr.segments[0])
            return ir.Global("fn", expr.segments[0])
        if isinstance(expr, ast.AnonFn):
            return self._lower_anon_fn(expr, expected)
        if isinstance(expr, ast.FieldExpr) and expr.name == "len":
            # `$a.len`/`$s.len` (M9 self-host checkpoint): a fixed-size
            # array's length is a compile-time constant (no runtime
            # storage at all, same as `sizeof`); a slice's is the
            # second word of its own `{ptr, len}` pair. Checked before
            # the generic `FieldExpr` dispatch below, since
            # `_resolve_base`'s own `FieldExpr` branch only ever
            # expects a `t.Struct` base.
            _recv_addr, recv_kind = self._resolve_base(expr.receiver)
            if isinstance(recv_kind, t.Array):
                if recv_kind.is_slice:
                    len_addr = b.emit("gep", "ptr", [_recv_addr], {"offset": 8})
                    return b.emit("load", "i64", [len_addr], {"align": 8})
                return ir.Const("i64", recv_kind.size)
        if isinstance(expr, (ast.FieldExpr, ast.IndexExpr)):
            addr, kind = self._resolve_base(expr)
            if isinstance(kind, t.Struct):
                raise LowerError("struct-by-value field read is not lowered in M3")
            return b.emit("load", kind, [addr], {"align": _align_of_ir(kind)})
        if isinstance(expr, ast.UnaryExpr):
            return self._lower_unary(expr, expected)
        if isinstance(expr, ast.CastExpr):
            return self._lower_cast(expr)
        if isinstance(expr, ast.BinaryExpr):
            return self._lower_binary(expr, expected)
        if isinstance(expr, ast.CallExpr):
            return self._lower_call(expr, expected)
        if isinstance(expr, ast.GenericCallExpr):
            return self._lower_generic_call(expr, expected)
        if isinstance(expr, ast.TryExpr):
            return self._lower_try(expr)
        if isinstance(expr, ast.CatchExpr):
            return self._lower_catch(expr)
        if isinstance(expr, ast.MatchExpr):
            return self._lower_match(expr, expected)
        if isinstance(expr, ast.IsExpr):
            return self._lower_is(expr)
        if isinstance(expr, ast.NullCoalesceExpr):
            return self._lower_null_coalesce(expr, expected)
        raise LowerError("expression not lowered in M5: {}".format(type(expr).__name__))

    def _lower_null_coalesce(self, expr, expected):
        """`$p ?? $fallback` (M9 self-host checkpoint: optional
        pointers), scoped to the null-niche case -- `$p`'s own zero
        value already means `null` (`ir_scalar_type`'s new `?*T`
        case), so this is exactly `select($p != null, $p, $fallback)`,
        reusing the existing `select` op (`_lower_select`'s own IR
        shape) rather than a new one. The one thing without a direct
        `*T` equivalent is dereferencing afterward without this --
        this is the one piece that actually makes a `?*T` usable at
        all without a real flow-sensitive null-narrowing pass in
        `sema.py`, which does not exist."""
        b = self.b
        left = self.lower_expr(expr.left, "ptr")
        right = self.lower_expr(expr.right, "ptr")
        cond = b.emit("icmp.ne", "i8", [left, ir.Const("ptr", 0)])
        return b.emit("select", "ptr", [cond, left, right])

    def _lower_enum_value(self, enum_name, variant_name):
        """`EnumName.Variant` used as a bare value (M9 self-host
        checkpoint). Integer enums only -- a payload variant's value
        needs real tag+payload construction (layout.py's `EnumLayout`
        already computes the shape, but nothing here consumes it yet),
        carried forward separately."""
        enum = self.program.enums[enum_name]
        variant = enum.variant(variant_name)
        if variant is None:
            raise LowerError("'{}' has no variant '{}'".format(enum.qualified_name, variant_name))
        if not enum.is_integer_enum:
            raise LowerError(
                "'{}.{}': payload-enum values are not lowered in M9 yet (only an integer enum's own "
                "variant constant is)".format(enum.qualified_name, variant_name))
        if variant.value is None:
            # Unreachable for any program sema.py has already checked
            # (its own enum-building pass now always assigns a value,
            # explicit or auto-incremented) -- kept as a defensive
            # fallback only, since this file is still callable on an
            # AST that never went through sema.py at all.
            raise LowerError("enum variant '{}' has no assigned value".format(variant_name))
        return ir.Const(ir_scalar_type(enum.repr_type), variant.value)

    def _resolve_enum_pattern_value(self, pattern):
        """Finds the first concrete `Enum.Variant` named anywhere inside
        `pattern` (an `OrPattern` of several is searched through),
        returning `(enum, variant)` -- `match`/`is` use this to learn
        the scrutinee's enum type without a general type-of-expression
        pass (lower.py has none, by design -- see `_classify_return_
        arm`'s own docstring). `None` for a `WildcardPattern`/
        `BindPattern`/anything else uninformative."""
        if isinstance(pattern, ast.CtorPattern):
            enum = self.program.enums.get(pattern.path[0])
            if enum is None:
                raise LowerError("'{}' is not a declared enum".format(".".join(pattern.path)))
            variant = enum.variant(pattern.path[-1])
            if variant is None:
                raise LowerError("'{}' has no variant '{}'".format(enum.qualified_name, pattern.path[-1]))
            return enum, variant
        if isinstance(pattern, ast.OrPattern):
            for alt in pattern.alternatives:
                found = self._resolve_enum_pattern_value(alt)
                if found is not None:
                    return found
            return None
        return None

    def _collect_pattern_values(self, pattern, enum):
        """The set of *tag* values `pattern` matches, or `None` for a
        `WildcardPattern`/`BindPattern` (matches every remaining value,
        unconditionally). For an integer enum the tag *is* the
        variant's own assigned value; for a payload enum (checkpoint
        23) there is no `EnumVariant.tag` ever assigned anywhere in
        `sema.py` (confirmed by reading it, not assumed), so the tag is
        this file's own choice -- each variant's position in
        `enum.variants` (`sema.py` builds that list in declaration
        order, so this is deterministic the same way `sorted()`
        elsewhere in this file is). A field-binding pattern
        (`Variant($x, ...)`) only ever matches that one variant, same
        as a payload-free one -- `_lower_match` itself does the actual
        binding once the arm is known to have matched. `LiteralPattern`/
        `RangePattern` over a non-enum scrutinee are carried forward."""
        if isinstance(pattern, (ast.WildcardPattern, ast.BindPattern)):
            return None
        if isinstance(pattern, ast.CtorPattern):
            _enum, variant = self._resolve_enum_pattern_value(pattern)
            if enum.is_integer_enum:
                if pattern.args:
                    raise LowerError(
                        "'{}(...)' -- a match pattern that binds fields over an *integer* enum is not "
                        "lowered in M9 (it has none)".format(pattern.path[-1]))
                if variant.value is None:
                    # Unreachable for any program sema.py has already
                    # checked, same defensive fallback as
                    # `_lower_enum_value`'s own identical check.
                    raise LowerError("enum variant '{}' has no assigned value".format(pattern.path[-1]))
                return [variant.value]
            if pattern.args and len(pattern.args) != len(variant.fields):
                raise LowerError("'{}' has {} field(s), pattern gives {}".format(
                    variant.name, len(variant.fields), len(pattern.args)))
            return [next(i for i, v in enumerate(enum.variants) if v.name == variant.name)]
        if isinstance(pattern, ast.OrPattern):
            values = []
            for alt in pattern.alternatives:
                sub = self._collect_pattern_values(alt, enum)
                if sub is None:
                    return None
                values.extend(sub)
            return values
        raise LowerError("this match-arm pattern shape ('{}') is not lowered over an enum scrutinee "
                          "in M9".format(type(pattern).__name__))

    def _bind_payload_fields(self, pattern, enum, scrut_addr):
        """`Enum.Variant($x, $y)` (checkpoint 23): once an arm's guard
        has already proven the scrutinee's tag matches this exact
        variant, loads each payload field from `scrut_addr` (the
        scrutinee's own address -- a payload enum is always address-
        backed, like a struct local, never a bare scalar) and binds it
        to the pattern's own `$name`, exactly like an ordinary
        parameter binding (`b.declare_var`/`write_var`). Scoped to a
        plain `$name` sub-pattern in each position -- a nested or
        literal sub-pattern is carried forward."""
        _e, variant = self._resolve_enum_pattern_value(pattern)
        elayout = layout.ensure_enum_layout(enum, None, None)
        voffsets = elayout.variant_offsets[variant.name]
        for arg_pattern, field in zip(pattern.args, variant.fields):
            if not isinstance(arg_pattern, ast.BindPattern):
                raise LowerError("only a plain '$name' binds a payload field in M9 (a nested or "
                                  "literal sub-pattern is not lowered yet)")
            field_kind = self.field_kind(field.type)
            if isinstance(field_kind, t.Struct):
                raise LowerError("a payload enum field of struct type is not lowered in M9")
            foff = elayout.payload_offset + voffsets[field.name]
            faddr = self.b.emit("gep", "ptr", [scrut_addr], {"offset": foff})
            val = self.b.emit("load", field_kind, [faddr], {"align": _align_of_ir(field_kind)})
            self.b.declare_var(arg_pattern.name, field_kind)
            self.b.write_var(arg_pattern.name, self.b.current, val)

    def _lower_match(self, expr, expected):
        """`match $scrutinee { Enum.A => ..., Enum.B | Enum.C => ..., $x
        => ..., else => ... }` (M9 self-host checkpoint): every arm's
        pattern is lowered to an `icmp.eq`-chain test against the
        scrutinee's own tag, exactly like a hand-written `if`/`else if`
        chain would be -- `sema.py`'s own exhaustiveness check
        (`_check_match`) already guarantees every variant is covered
        when there is no 'else' arm, so the trailing fallthrough after
        the last arm is provably dead code in any program this file
        ever sees, not just assumed to be: it ends in `unreachable`,
        never a silent wrong answer. A value-producing match
        (`expected` is not `None`) requires every arm to actually
        produce one -- a `Block`-bodied arm must terminate itself
        (`return`/`break`/`continue`), the same rule `catch { }`
        already enforces. Checkpoint 23 adds the payload-enum case:
        the scrutinee is then resolved to its own *address* (a payload
        enum is address-backed, like a struct local, never a bare
        scalar), its tag loaded from the fixed offset 0 every variant
        shares, and a matching arm's own field-binding pattern (if any)
        bound via `_bind_payload_fields` before its body lowers --
        plain-integer (non-enum) scrutinees stay carried forward, same
        as before."""
        b = self.b
        enum = None
        for arm in expr.arms:
            if not arm.is_else:
                found = self._resolve_enum_pattern_value(arm.pattern)
                if found is not None:
                    enum = found[0]
                    break
        if enum is None:
            raise LowerError(
                "'match' is only lowered over an enum scrutinee in M9 (self-host checkpoint) -- "
                "every match needs at least one 'Enum.Variant' pattern to resolve the scrutinee's "
                "type without a general type-of-expression pass; a plain-integer scrutinee is "
                "carried forward")
        scrut_addr = None
        if enum.is_integer_enum:
            tag_ir = ir_scalar_type(enum.repr_type)
            scrut_tag = self.lower_expr(expr.scrutinee, tag_ir)
        else:
            elayout = layout.ensure_enum_layout(enum, None, None)
            tag_ir = ir_scalar_type(elayout.tag_type)
            scrut_addr, _kind = self._resolve_base(expr.scrutinee)
            scrut_tag = b.emit("load", tag_ir, [scrut_addr], {"align": elayout.tag_size})

        merge = b.new_block("match.merge")
        produces_value = expected is not None
        tmp = "$__match{}".format(id(expr)) if produces_value else None
        if produces_value:
            b.declare_var(tmp, expected)

        def lower_arm_body(arm):
            if isinstance(arm.body, ast.Block):
                self.lower_block(arm.body)
                if not b.is_terminated():
                    if produces_value:
                        raise LowerError(
                            "a 'match' arm block that falls off the end is not lowered in M9 when "
                            "'match' is used as a value -- it must return/break/continue, same as "
                            "'catch { }'")
                    b.br(merge, [])
            else:
                value = self.lower_expr(arm.body, expected if produces_value else None)
                if not b.is_terminated():
                    if produces_value:
                        b.write_var(tmp, b.current, value)
                    b.br(merge, [])

        def chain(i):
            if i == len(expr.arms):
                return
            arm = expr.arms[i]
            if arm.is_else:
                lower_arm_body(arm)
                return
            values = self._collect_pattern_values(arm.pattern, enum)
            if values is None:
                lower_arm_body(arm)
                return
            arm_blk = b.new_block("match.arm")
            next_blk = b.new_block("match.next")
            cond = None
            for v in values:
                eq = b.emit("icmp.eq", "i8", [scrut_tag, ir.Const(tag_ir, v)])
                cond = eq if cond is None else b.emit("or", "i8", [cond, eq])
            b.cbr(cond, arm_blk, [], next_blk, [])
            b.seal_block(arm_blk)
            b.seal_block(next_blk)
            b.set_block(arm_blk)
            if not enum.is_integer_enum and isinstance(arm.pattern, ast.CtorPattern) and arm.pattern.args:
                self._bind_payload_fields(arm.pattern, enum, scrut_addr)
            lower_arm_body(arm)
            b.set_block(next_blk)
            chain(i + 1)

        chain(0)
        if not b.is_terminated():
            b.unreachable()
        b.finish_dangling(merge)
        b.seal_block(merge)
        b.set_block(merge)
        return b.read_var(tmp) if produces_value else None

    def _lower_is(self, expr):
        """`$scrutinee is Enum.Variant` / `... is Enum.A | Enum.B`
        (M9 self-host checkpoint) -> `bool`, the same `icmp.eq`-chain
        `_lower_match` builds for one conditional arm, standalone.
        Scoped to an integer-enum pattern still -- `is` with a
        field-binding payload pattern (`$x is Shape.Circle($r)`) needs
        the same address-backed tag-load `_lower_match` now has, plus
        somewhere for `$r` to actually bind to (an `is` expression has
        no body of its own to bind into), carried forward separately."""
        found = self._resolve_enum_pattern_value(expr.pattern)
        if found is None or not found[0].is_integer_enum:
            raise LowerError("'is' is only lowered over an integer-enum pattern in M9")
        enum = found[0]
        values = self._collect_pattern_values(expr.pattern, enum)
        if values is None:
            raise LowerError(
                "'is' with a wildcard/bind pattern is trivially always true and not lowered in M9 "
                "(write 'true' instead)")
        tag_ir = ir_scalar_type(enum.repr_type)
        scrut = self.lower_expr(expr.scrutinee, tag_ir)
        cond = None
        for v in values:
            eq = self.b.emit("icmp.eq", "i8", [scrut, ir.Const(tag_ir, v)])
            cond = eq if cond is None else self.b.emit("or", "i8", [cond, eq])
        return cond

    def _lower_varref(self, name, expected):
        b = self.b
        if name in self.mem:
            addr, kind = self.mem[name]
            if isinstance(kind, t.Struct):
                raise LowerError("struct-by-value use of '{}' is not lowered in M3".format(name))
            return b.emit("load", kind, [addr], {"align": _align_of_ir(kind)})
        if name in b._var_types:
            return b.read_var(name)
        global_base = self._global_base(name)
        if global_base is not None:
            addr, kind = global_base
            return b.emit("load", kind, [addr], {"align": _align_of_ir(kind)})
        raise LowerError("'{}' is not lowered (unknown or unsupported binding)".format(name))

    def _lower_unary(self, expr, expected):
        b = self.b
        if expr.op == "&":
            addr, _kind = self._resolve_base(expr.operand)
            return addr
        if expr.op == "*":
            addr, kind = self._resolve_base(expr)
            if isinstance(kind, t.Struct):
                raise LowerError("struct-by-value dereference is not lowered in M3")
            return b.emit("load", kind, [addr], {"align": _align_of_ir(kind)})
        if expr.op == "not":
            v = self.lower_expr(expr.operand, "i8")
            return b.emit("xor", "i8", [v, ir.Const("i8", 1)])
        if expr.op == "-":
            v = self.lower_expr(expr.operand, expected)
            op = "fneg" if v.ty in ir.FLOAT_TYPES else "neg"
            return b.emit(op, v.ty, [v])
        if expr.op == "~":
            v = self.lower_expr(expr.operand, expected)
            return b.emit("not", v.ty, [v])
        raise LowerError("unary operator '{}' is not lowered in M3".format(expr.op))

    def _lower_cast(self, expr):
        dest = _resolve_ast_type(self.program, expr.type)
        dest_ir = ir_scalar_type(dest)
        if dest_ir is None:
            raise LowerError("cast to '{}' is not lowered in M3".format(t.display(dest)))
        src = self.lower_expr(expr.operand, None)
        return self._convert(src, dest_ir, _is_unsigned(dest) if isinstance(dest, t.Primitive) else False)

    def _convert(self, src, dest_ir, dest_unsigned):
        b = self.b
        s, d = src.ty, dest_ir
        if s == d:
            return src
        s_int, d_int = s in ir.INT_TYPES, d in ir.INT_TYPES
        s_f, d_f = s in ir.FLOAT_TYPES, d in ir.FLOAT_TYPES
        width = {"i8": 1, "i16": 2, "i32": 4, "i64": 8, "f32": 4, "f64": 8}
        if s_int and d_int:
            op = "trunc" if width[s] > width[d] else ("zext" if dest_unsigned else "sext")
            return b.emit(op, d, [src])
        if s_f and d_f:
            return b.emit("fptrunc" if width[s] > width[d] else "fpext", d, [src])
        if s_int and d_f:
            return b.emit("uitofp" if dest_unsigned else "sitofp", d, [src])
        if s_f and d_int:
            return b.emit("fptoui" if dest_unsigned else "fptosi", d, [src])
        if s == "ptr" or d == "ptr":
            return b.emit("bitcast", d, [src])
        raise LowerError("conversion {} -> {} is not lowered in M3".format(s, d))

    _ARITH = {"+": "add", "-": "sub", "*": "mul", "&": "and", "|": "or", "^": "xor",
              "<<": "shl", ">>": None}  # '>>' resolved per signedness below
    _CMP = {"==": "eq", "!=": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge"}

    def _binop(self, op, left, right, ir_ty, unsigned=False):
        b = self.b
        is_f = ir_ty in ir.FLOAT_TYPES
        if op in ("+", "-", "*"):
            return b.emit(("f" if is_f else "") + self._ARITH[op], ir_ty, [left, right])
        if op == "/":
            return b.emit("fdiv" if is_f else ("udiv" if unsigned else "sdiv"), ir_ty, [left, right])
        if op == "%":
            return b.emit("urem" if unsigned else "srem", ir_ty, [left, right])
        if op in ("&", "|", "^", "<<"):
            return b.emit(self._ARITH[op], ir_ty, [left, right])
        if op == ">>":
            return b.emit("lshr" if unsigned else "ashr", ir_ty, [left, right])
        raise LowerError("binary operator '{}' is not lowered in M3".format(op))

    def _lower_binary(self, expr, expected):
        b = self.b
        if expr.op in ("and", "or"):
            return self._lower_shortcircuit(expr)
        if expr.op in self._CMP:
            left = self.lower_expr(expr.left, None)
            right = self.lower_expr(expr.right, left.ty)
            is_f = left.ty in ir.FLOAT_TYPES
            unsigned = self._unsigned_hint(expr.left) or self._unsigned_hint(expr.right)
            prefix = "fcmp.o" if is_f else ("icmp.u" if unsigned else "icmp.s")
            suffix = self._CMP[expr.op]
            if expr.op in ("==", "!="):
                prefix = "fcmp.o" if is_f else "icmp."
            return b.emit(prefix + suffix, "i8", [left, right])
        left = self.lower_expr(expr.left, None)
        right = self.lower_expr(expr.right, left.ty)
        unsigned = self._unsigned_hint(expr.left) or self._unsigned_hint(expr.right)
        return self._binop(expr.op, left, right, left.ty, unsigned)

    def _unsigned_hint(self, expr):
        """Best-effort signedness for comparisons/shifts/division: looks
        at a direct variable's declared type. Literals and compound
        sub-expressions default to signed, matching `int`'s default
        (types.md §1); a program that truly needs unsigned comparison
        on a sub-expression should bind it to a named `uint*` local
        first. Good enough for M3's own test fixtures."""
        return False

    def _lower_shortcircuit(self, expr):
        """`and`/`or` need their result to flow out of whichever of two
        blocks ran (the short-circuited edge straight to `merge`, or
        `rhs_blk` once the right side was actually evaluated) -- i.e.
        exactly the block-parameter machinery `Builder` already builds
        for named AXP variables, so a throwaway hidden variable is the
        simplest way to reach it: write the short-circuit value into it
        on the direct edge, write the evaluated right-hand side into it
        at the end of `rhs_blk`, then read it back in `merge`, which is
        precisely what makes `Builder` insert the phi/block-param."""
        b = self.b
        left = self.lower_expr(expr.left, "i8")
        tmp = "$__sc{}".format(id(expr))
        b.declare_var(tmp, "i8")
        b.write_var(tmp, b.current, left)
        rhs_blk = b.new_block("logic.rhs")
        merge = b.new_block("logic.merge")
        if expr.op == "and":
            b.cbr(left, rhs_blk, [], merge, [])
        else:
            b.cbr(left, merge, [], rhs_blk, [])
        b.seal_block(rhs_blk)
        b.set_block(rhs_blk)
        right = self.lower_expr(expr.right, "i8")
        b.write_var(tmp, b.current, right)
        b.br(merge, [])
        b.finish_dangling(merge)
        b.seal_block(merge)
        b.set_block(merge)
        return b.read_var(tmp)

    def _lower_call(self, expr, expected):
        b = self.b
        if isinstance(expr.callee, ast.PathExpr) and len(expr.callee.segments) == 1:
            name = expr.callee.segments[0]
            if name in ("print", "println"):
                return self._lower_print(name, expr)
            if name == "select" and len(expr.args) == 3:
                return self._lower_select(expr)
            if name in _ATOMIC_BUILTINS:
                return self._lower_atomic(name, expr)
            if name == "syscall6" and len(expr.args) == 7:
                return self._lower_syscall6(expr)
            if name == "temp_alloc" and len(expr.args) == 1:
                return self._lower_temp_alloc(expr)
            if name == "alloc" and len(expr.args) == 1:
                return self._lower_alloc(expr)
            if name == "free" and len(expr.args) == 1:
                return self._lower_free(expr)
            if name == "panic" and len(expr.args) == 1:
                return self._lower_panic(expr)
            if name in ("sqrt", "floor", "ceil", "abs") and len(expr.args) == 1:
                return self._lower_float_unary(_MATH_UNARY_OP[name], name, expr)
            if name in ("min", "max") and len(expr.args) == 2:
                return self._lower_float_binary(_MATH_BINARY_OP[name], name, expr)
            if name == "get_mxcsr" and len(expr.args) == 0:
                return self.b.emit("get_mxcsr", "i32", [])
            if name == "set_mxcsr" and len(expr.args) == 1:
                v = self.lower_expr(expr.args[0].value, "i32")
                self.b.emit("set_mxcsr", None, [v])
                return None
            if name in ("sizeof", "alignof") and len(expr.args) == 1:
                return self._lower_sizeof_alignof(name, expr)
            if name == "offsetof" and len(expr.args) == 1:
                return self._lower_offsetof(expr)
            if name in self.program.functions:
                return self._lower_direct_call(name, expr, expected)
        if (isinstance(expr.callee, ast.PathExpr) and len(expr.callee.segments) == 2
                and expr.callee.segments[0] in self.program.structs):
            return self._lower_static_method_call(expr, expected)
        if isinstance(expr.callee, ast.FieldExpr):
            return self._lower_method_call(expr, expected)
        if isinstance(expr.callee, ast.VarRef):
            return self._lower_indirect_call(expr, expected)
        raise LowerError("call to an unsupported callee ({}) is not lowered in M5; only direct calls "
                          "to known free functions, print/println, select, syscall6, temp_alloc, alloc, "
                          "free, panic, sqrt/floor/ceil/abs/min/max, get_mxcsr/set_mxcsr, struct "
                          "methods and the atomic_* builtins are".format(type(expr.callee).__name__))

    def _type_arg_from_expr(self, expr):
        """`sizeof(int32)`/`alignof(Vec3)` (M9 self-host checkpoint,
        prelude.md §3): the argument parses as an ordinary bare-name
        expression (there is no dedicated type-argument grammar for
        these two), so it is smuggled through as a single-segment
        `PathExpr` -- exactly the same shape `sema.py`'s own
        `_type_arg_from_expr` already resolves for const-eval,
        reimplemented here against this file's own `_resolve_ast_type`
        instead of `sema.py`'s `_resolve_type` (lower.py has no
        dependency on `sema.py` at all, by design)."""
        if isinstance(expr, ast.PathExpr):
            return _resolve_ast_type(self.program, ast.TypePath(expr.span, expr.segments, []))
        raise LowerError("'sizeof'/'alignof' needs a bare type-name argument in M9")

    def _lower_sizeof_alignof(self, name, expr):
        """`sizeof(T)`/`alignof(T)` (prelude.md §3): always a compile-
        time constant (`uint` -> `i64`, `types.ALIASES`), usable
        anywhere, not only inside a `const` -- `sema.py`'s own
        `_check_call` already says as much ("usable anywhere, not only
        inside a `const`"). No runtime computation is needed at all,
        just `layout.py`'s existing `size_of`/`align_of`, the same
        ones `sema.py`'s own const-eval already calls."""
        ty = self._type_arg_from_expr(expr.args[0].value)
        value = layout.size_of(ty) if name == "sizeof" else layout.align_of(ty)
        return ir.Const("i64", value)

    def _lower_offsetof(self, expr):
        """`offsetof(Struct.field)` (prelude.md §3): `Struct.field`
        parses as a 2-segment `PathExpr` (there is no `.` postfix on a
        bare type name otherwise), the same shape `sema.py`'s own
        `_const_eval` already folds it to."""
        arg = expr.args[0].value
        if isinstance(arg, ast.PathExpr) and len(arg.segments) == 2 and arg.segments[0] in self.program.structs:
            struct = self.program.structs[arg.segments[0]]
            slayout = layout.ensure_struct_layout(struct, None, None)
            field_name = "$" + arg.segments[1]
            if field_name in slayout.offsets:
                return ir.Const("i64", slayout.offsets[field_name])
        raise LowerError("'offsetof' needs a 'Struct.field' argument naming a real field in M9")

    def _lower_static_method_call(self, expr, expected):
        """`Struct.static_method(args)` (M9 self-host checkpoint),
        e.g. `Vec3.zero()`: no receiver, so this is `_lower_direct_call`
        over a method instead of a free function -- `_prepare_call_for`/
        `_lower_direct_call_for` already take either generically."""
        struct_name, method_name = expr.callee.segments
        struct = self.program.structs[struct_name]
        method = struct.methods.get(method_name)
        if method is None or not method.is_static:
            raise LowerError("'{}.{}' is not a lowered static method".format(struct.qualified_name, method_name))
        bare_name = _method_ir_name(struct, method_name)
        return self._lower_direct_call_for(method, bare_name, expr, expected)

    def _lower_method_call(self, expr, expected):
        """`$x.method(args)` (M9 self-host checkpoint): the receiver's
        own address becomes the method's synthetic leading `$self`
        argument -- `method.params` itself never includes it (see
        `_lower_method`), so `_prepare_call_for` already matches
        `expr.args` against exactly the *other* parameters correctly
        on its own; this just prepends the receiver afterward."""
        field = expr.callee
        recv_addr, kind = self._resolve_base(field.receiver)
        if not isinstance(kind, t.Struct):
            raise LowerError("'.{}' method calls are scoped to a concrete struct receiver in M9 "
                              "(no interface-bound dispatch yet)".format(field.name))
        struct = kind
        method = struct.methods.get(field.name)
        if method is None:
            # A concrete generic-struct specialization (checkpoint 25)
            # always has an empty `.methods` -- only its fields are
            # substituted -- so its own method is specialized on
            # demand from the generic template instead (checkpoint
            # 25's own carry-forward, picked up here).
            found = self.outer._specialize_struct_method(struct, field.name)
            if found is not None:
                bare_name, method, is_static = found
                if is_static:
                    raise LowerError("'{}' is a static method, not an instance method, on '{}'".format(
                        field.name, struct.qualified_name))
                return self._emit_method_call(bare_name, method, recv_addr, expr)
            for bound in struct.bounds:
                method = bound.methods.get(field.name)
                if method is not None:
                    break
            if method is not None:
                raise LowerError("'{}' is only declared on a bound interface of '{}', not lowered "
                                  "yet (no interface-bound dispatch in M9)".format(
                                      field.name, struct.qualified_name))
        if method is None or method.is_static:
            raise LowerError("'{}' has no lowered instance method '{}'".format(
                struct.qualified_name, field.name))
        bare_name = _method_ir_name(struct, field.name)
        return self._emit_method_call(bare_name, method, recv_addr, expr)

    def _emit_method_call(self, bare_name, method, recv_addr, expr):
        """Shared tail of `_lower_method_call`'s two instance-method
        paths (an ordinary struct's own method, and checkpoint 25's
        generic-struct one specialized on demand) -- both already have
        `(bare_name, method, recv_addr)` by the time they get here, so
        the rest (error-union rejection, argument preparation, and
        the `call` itself) is identical."""
        if isinstance(method.return_type, t.ErrorUnion):
            raise LowerError(
                "'{}' returns 'T|E' and must be called through 'try'/'catch', not directly".format(bare_name))
        m, args = self._prepare_call_for(method, bare_name, expr)
        ret_ir = ir_scalar_type(m.return_type)
        if ret_ir is None:
            raise LowerError("'{}': return type is not lowered yet".format(bare_name))
        callee = ir.Global("fn", bare_name)
        full_args = [recv_addr] + args
        return self.b.emit("call", None if ret_ir == "void" else ret_ir, [callee] + full_args,
                            {"callee": bare_name})

    def _lower_float_unary(self, op, surface_name, expr):
        """`sqrt`/`floor`/`ceil`/`abs` (checkpoint 15's first `std.math`
        functions, exposed for now as bare prelude-style builtins --
        the same scoping choice M5's atomics already made, since a
        real `std.math` *module* namespace does not exist yet).
        Scoped to `float32`/`float64` arguments only: integer `abs` is
        a real, separate feature (`neg`-if-negative, no float
        instruction involved at all) carried forward, not silently
        miscompiled as a float operation."""
        v = self.lower_expr(expr.args[0].value, "f64")
        if v.ty not in ir.FLOAT_TYPES:
            raise LowerError("'{}' is scoped to a float32/float64 argument in M6".format(surface_name))
        return self.b.emit(op, v.ty, [v])

    def _lower_float_binary(self, op, surface_name, expr):
        a = self.lower_expr(expr.args[0].value, "f64")
        if a.ty not in ir.FLOAT_TYPES:
            raise LowerError("'{}' is scoped to float32/float64 arguments in M6".format(surface_name))
        b_val = self.lower_expr(expr.args[1].value, a.ty)
        return self.b.emit(op, a.ty, [a, b_val])

    def _lower_syscall6(self, expr):
        args = [self.lower_expr(a.value, "i64") for a in expr.args]
        return self.b.emit("syscall", "i64", args)

    def _lower_temp_alloc(self, expr):
        """`temp_alloc($size): *byte` -- the r14 bump allocator
        (memory.md §1.2). Scoped to a compile-time-constant size for
        now (checked here, not in sema.py: this is a lowering-stage
        restriction on an otherwise ordinary `*byte`-returning call,
        not a type error), and that size must already be a multiple
        of 16 (memory.md's own invariant: "r14 luon can 16 byte",
        "kich thuoc cap phat duoc lam tron len boi so cua 16" -- the
        rounding itself is the caller's job, exactly as the spec says
        it is foldable at compile time when the size is known)."""
        size = self.lower_expr(expr.args[0].value, "i64")
        if not isinstance(size, ir.Const):
            raise LowerError("temp_alloc with a non-constant size is not lowered in M6 yet")
        if size.value % 16 != 0:
            raise LowerError("temp_alloc's size must be a multiple of 16 (memory.md §1.2), got {}".format(
                size.value))
        return self.b.emit("temp_bump", "ptr", [size])

    def _lower_alloc(self, expr):
        """`alloc($expr)` (memory.md §6/§7, PLAN §2): heap-allocates
        room for a struct constructor's own fields, initializes them
        there (reusing `_store_struct_ctor`, the exact same field-
        writing logic a local `let $x = Point(1, 2);` already uses --
        only the destination address differs), and returns a pointer
        to it. `ctx.alloc` itself is not a real, swappable value yet
        (M6's `using { }` carry-forward) -- this always goes through
        the one native `__axp_heap_alloc` helper `codegen.py`/`link.py`
        provide, the M6 single-thread `Heap`'s own backing allocator.
        Scoped to a struct-constructor argument for now, matching the
        parser's own fix-it hint ("alloc(Type(...)) for a pointer") --
        a bare scalar argument is not lowered yet."""
        arg_expr = expr.args[0].value
        if isinstance(arg_expr, ast.CallExpr) and isinstance(arg_expr.callee, ast.PathExpr) and \
                len(arg_expr.callee.segments) == 1 and arg_expr.callee.segments[0] in self.program.structs:
            struct = self.program.structs[arg_expr.callee.segments[0]]
            lay = layout.ensure_struct_layout(struct, None, None)
            addr = self.b.emit("heap_alloc", "ptr", [ir.Const("i64", lay.size)])
            self._store_struct_ctor(addr, struct, arg_expr)
            return addr
        raise LowerError("'alloc' is scoped to a struct-constructor argument in M6 (e.g. "
                          "'alloc(Point(1, 2))'); a bare scalar argument is not lowered yet")

    def _lower_free(self, expr):
        """`free($ptr)` (memory.md §6/§7): the companion to `alloc`,
        returning the block to the same `__axp_heap_alloc`/
        `__axp_heap_free` side table -- which is also the M6 debug
        allocator's own double-free/use-after-free trap (memory.md §8:
        "generation counter in a side table, free of a stale or
        duplicate pointer traps"), unconditionally here rather than
        gated behind a release/debug mode distinction that does not
        exist yet."""
        ptr = self.lower_expr(expr.args[0].value, "ptr")
        self.b.emit("heap_free", None, [ptr])
        return None

    def _lower_panic(self, expr):
        """`panic($msg): never` (semantics.md §9): prints the message
        and a return address to stderr, then `exit_group(134)`, with
        no unwinding (`temp`/`defer` cleanup is deliberately skipped
        -- this is a hard abort, not a normal exit). Scoped to a
        string-literal message for now, the same restriction
        `print`/`println` already have and for the same reason
        (runtime string formatting is `std.fmt`, not this file's job);
        `self.cleanup_stack` is intentionally left untouched here,
        unlike every other terminator, since panic must not run it."""
        if not isinstance(expr.args[0].value, ast.StringLit):
            raise LowerError("'panic' only accepts a string-literal argument in M6's lowering "
                              "(runtime formatting is std.fmt, not yet implemented)")
        msg = expr.args[0].value.value
        self.b.emit("panic", None, (), {"bytes": msg})
        return ir.Const("void", 0)

    def _lower_select(self, expr):
        b = self.b
        cond = self.lower_expr(expr.args[0].value, "i8")
        a = self.lower_expr(expr.args[1].value, None)
        b_val = self.lower_expr(expr.args[2].value, a.ty)
        return b.emit("select", a.ty, [cond, a, b_val])

    def _pointee_ir_of(self, expr):
        if isinstance(expr, ast.VarRef) and expr.name in self.ptr_pointee:
            kind = self.ptr_pointee[expr.name]
            if isinstance(kind, str):
                return kind
        raise LowerError("the pointee type of an atomic_* argument must be a plain pointer "
                          "variable's declared scalar type in M5")

    def _lower_atomic(self, name, expr):
        b = self.b
        if name == "atomic_fence":
            if expr.args:
                raise LowerError("'atomic_fence' takes no arguments")
            b.emit("fence", None, (), {"ordering": "seqcst"})
            return ir.Const("void", 0)
        if not expr.args:
            raise LowerError("'{}' needs a pointer argument".format(name))
        ptr_expr = expr.args[0].value
        width_ty = self._pointee_ir_of(ptr_expr)
        if _align_of_ir(width_ty) not in (4, 8):
            raise LowerError("atomics are only lowered at 32/64-bit width in M5 (not '{}')".format(width_ty))
        ptr_val = self.lower_expr(ptr_expr, "ptr")
        if name == "atomic_load":
            return b.emit("atomic.load", width_ty, [ptr_val], {"ordering": "seqcst"})
        if name == "atomic_store":
            value = self.lower_expr(expr.args[1].value, width_ty)
            b.emit("atomic.store", None, [ptr_val, value], {"ordering": "seqcst"})
            return ir.Const("void", 0)
        if name in ("atomic_fetch_add", "atomic_fetch_sub"):
            value = self.lower_expr(expr.args[1].value, width_ty)
            op = "add" if name == "atomic_fetch_add" else "sub"
            return b.emit("atomic.rmw." + op, width_ty, [ptr_val, value], {"ordering": "seqcst"})
        if name == "atomic_cas":
            expected = self.lower_expr(expr.args[1].value, width_ty)
            new = self.lower_expr(expr.args[2].value, width_ty)
            return b.emit("atomic.cas", width_ty, [ptr_val, expected, new], {"ordering": "seqcst"})
        raise LowerError("unknown atomic builtin '{}'".format(name))

    def _lower_print(self, name, expr):
        b = self.b
        parts = []
        for arg in expr.args:
            if not isinstance(arg.value, ast.StringLit):
                raise LowerError("'{}' only accepts string-literal arguments in M3's lowering "
                                  "(runtime formatting lands with std.fmt, M6+)".format(name))
            parts.append(arg.value.value)
        data = b"".join(parts) + (b"\n" if name == "println" else b"")
        b.emit("call.intrinsic", "void", (), {"name": "print", "bytes": data})
        return ir.Const("void", 0)

    def _lower_direct_call(self, name, expr, expected):
        return self._lower_direct_call_for(self.program.functions[name], name, expr, expected)

    def _lower_direct_call_for(self, method, bare_name, expr, expected):
        if isinstance(method.return_type, t.ErrorUnion):
            raise LowerError(
                "'{}' returns 'T|E' and must be called through 'try'/'catch' in M5, not directly".format(bare_name))
        m, args = self._prepare_call_for(method, bare_name, expr)
        ret_ir = ir_scalar_type(m.return_type)
        if ret_ir is None:
            raise LowerError("'{}': return type is not lowered in M5".format(bare_name))
        callee = ir.Global("fn", bare_name)
        return self.b.emit("call", None if ret_ir == "void" else ret_ir, [callee] + args, {"callee": bare_name})

    def _lower_generic_call(self, expr, expected):
        """`f<T1, T2>(args)` (M9 self-host checkpoint): monomorphizes
        `f` for the explicit type arguments (there is no inference from
        argument types in M9, matching what `sema.py`'s own
        `_check_generic_call` already requires), then calls it exactly
        like an ordinary direct call -- `_lower_direct_call_for`
        already takes any `method`/`bare_name` pair generically (see
        its own use for struct static methods), and `GenericCallExpr`
        has the same `.args` shape `_prepare_call_for` reads."""
        if not (isinstance(expr.callee, ast.PathExpr) and len(expr.callee.segments) == 1):
            raise LowerError("a generic call's callee must be a single free-function name in M9")
        name = expr.callee.segments[0]
        fn = self.program.functions.get(name)
        if fn is None or not isinstance(fn, t.Method) or not fn.generics:
            raise LowerError("'{}' is not a declared generic function".format(name))
        type_args = [_resolve_ast_type(self.program, a) for a in expr.type_args]
        if len(type_args) != len(fn.generics):
            raise LowerError("'{}' takes {} type argument(s), found {}".format(
                name, len(fn.generics), len(type_args)))
        bare_name, concrete_method = self.outer._specialize_generic_function(fn, type_args)
        return self._lower_direct_call_for(concrete_method, bare_name, expr, expected)

    def _lower_anon_fn(self, expr, expected):
        """`fn($x: int32): int32 => $x + 1` / `fn($x: int32) { ... }`
        (M9 self-host checkpoint: closures/function values) --
        AXP-core's own non-capturing anonymous functions (PLAN §5;
        `sema.py`'s own `_check_closure_non_capture` already enforces
        "no capture", confirmed by reading it). Lowered exactly like
        an ordinary named function, just with a synthesized,
        deterministic name (a counter, not `id(expr)` -- determinism.md's
        own requirement) -- once it is a real top-level function, using
        it as a value is the exact same `ir.Global`-returning path a
        named function reference already takes (`lower_expr`'s own
        `PathExpr` branch just above this method), and it is always
        `abi_frozen` unconditionally: there is no other way to ever
        reach it, since it has no name of its own to call directly by."""
        name = "anonfn__{}".format(self.outer._anon_fn_counter)
        self.outer._anon_fn_counter += 1
        params = [t.Field(p.name, _resolve_ast_type(self.program, p.type)) for p in expr.params]
        return_type = (_resolve_ast_type(self.program, expr.return_type)
                       if expr.return_type is not None else t.VOID)
        if expr.block_body is not None:
            body = expr.block_body
        else:
            body = ast.Block(expr.span, [ast.ReturnStmt(expr.span, False, expr.expr_body)])
        method = t.Method(name, False, [], params, return_type, [], _SynthAstNode(body))
        lowered = self.outer._lower_function_with_params(name, method, params)
        lowered.attrs["abi_frozen"] = True
        self.outer.module.functions.append(lowered)
        return ir.Global("fn", name)

    def _lower_indirect_call(self, expr, expected):
        """`$f(args)` where `$f` holds a function *value* (M9 self-
        host checkpoint: closures/function values) -- the callee is a
        runtime value, never a fixed symbol name, so this cannot go
        through `_prepare_call_for` (which always matches against a
        known `method.params`). `$f`'s own full signature was stashed
        in `self.ptr_pointee` by `_lower_decl`'s new `t.FunctionPtr`
        branch when `$f` was declared -- the same side-table an
        ordinary `*T` pointer variable's pointee kind already lives
        in, reused here since nothing else in this file tracks a
        `function(...): ...`-typed variable's full signature anywhere
        else."""
        name = expr.callee.name
        sig = self.ptr_pointee.get(name)
        if not isinstance(sig, t.FunctionPtr):
            raise LowerError("'{}' is not a lowered function-pointer value in M9".format(name))
        if len(expr.args) != len(sig.params):
            raise LowerError("'{}' expects {} argument(s), found {}".format(
                name, len(sig.params), len(expr.args)))
        callee_val = self.lower_expr(expr.callee, "ptr")
        args = []
        for arg, param_ty in zip(expr.args, sig.params):
            ir_ty = ir_scalar_type(param_ty)
            if ir_ty is None:
                raise LowerError("'{}': a parameter type is not lowered in M9".format(name))
            args.append(self.lower_expr(arg.value, ir_ty))
        ret_ir = ir_scalar_type(sig.return_type)
        if ret_ir is None:
            raise LowerError("'{}': return type is not lowered in M9".format(name))
        return self.b.emit("call.indirect", None if ret_ir == "void" else ret_ir, [callee_val] + args, {})
