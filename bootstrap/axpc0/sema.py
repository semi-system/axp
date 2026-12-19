"""Sema: the six passes (docs/spec/syntax.md §1.7).

    1. Collect       -- every struct/enum/interface/function/static/const name
    2. Resolve        -- `use`, types in signatures and fields, `struct X: I`
    3. Layout         -- triggered on demand from layout.py (size_of/align_of
                          already memoise and detect cycles there); this pass
                          just sweeps every declared nominal type once so
                          cycle diagnostics are deterministic and complete
    4. Const-eval     -- `const`, `static` initialisers
    5. Check bodies    -- statement/expression type checking, match
                          exhaustiveness, SoA rules, closure rules, `let`/`var`,
                          interface conformance
    6. Monomorphize   -- for M2 this is bound-satisfaction checking at generic
                          call sites (PLAN.md §1.7 note: body type-checking
                          happens against the declared bound, so full
                          instantiation is a later milestone's concern, not a
                          prerequisite for checking correctness here)

This module only understands a single parsed `ast.Module` as "the whole
program" -- there is no multi-file project assembly yet (that is a
`driver.py build`-level concern for when `std/` exists as real files).
A `use` that cannot be resolved locally is silently ignored rather than
treated as an error, so test fixtures can still declare the imports a
real program would need without every one of them having to resolve.
"""

from bootstrap.axpc0 import ast
from bootstrap.axpc0 import layout as lay
from bootstrap.axpc0 import types as t
from bootstrap.axpc0.diag import Span

DUPLICATE_DECL = "E0400"
UNKNOWN_TYPE = "E0401"
UNKNOWN_NAME = "E0402"
WRONG_GENERIC_ARG_COUNT = "E0403"
ERROR_TYPE_TOO_BIG = "E0404"
BAD_ARRAY_SIZE = "E0405"
INTERFACE_AS_VALUE_TYPE = "E0406"
NOT_CONST = "E0410"
CONST_DIV_ZERO = "E0411"
TYPE_MISMATCH = "E0420"
WRONG_ARG_COUNT = "E0421"
UNKNOWN_FIELD = "E0422"
UNKNOWN_METHOD = "E0423"
ASSIGN_TO_LET = "E0424"
MUTATE_VIA_LET = "E0425"
NON_EXHAUSTIVE_MATCH = "E0426"
CLOSURE_CAPTURE = "E0427"
MISSING_INTERFACE_METHODS = "E0428"
INTERFACE_METHOD_MISMATCH = "E0429"
SOA_ADDRESS_OF_ELEMENT = "E0430"
BAD_BREAK_CONTINUE = "E0431"
BAD_RETURN = "E0432"
COND_NOT_BOOL = "E0433"
BAD_INDEX = "E0434"
BAD_TRY_CATCH = "E0435"
BAD_PATTERN_ARITY = "E0436"
DUPLICATE_NAME = "E0437"
BAD_CALL_TARGET = "E0438"
BOUND_NOT_SATISFIED = "E0439"
DISCARDED_ERROR_UNION = "E0440"
MISSING_ENUM_VALUE = "E0441"
TRY_IN_DEFER = "E0442"


def _span_of(node):
    return getattr(node, "span", Span.point("<unknown>", 1, 1))


class Scope:
    """Lexical scope for local bindings: name -> (type, mutable)."""

    def __init__(self, parent=None, is_fn_boundary=False):
        self.parent = parent
        self.is_fn_boundary = is_fn_boundary  # True at the top of a non-capturing anon fn body
        self.vars = {}  # name -> (type, mutable)

    def declare(self, name, ty, mutable):
        self.vars[name] = (ty, mutable)

    def lookup(self, name):
        """Returns (type, mutable, defined_outside_fn_boundary) or None."""
        scope = self
        crossed_boundary = False
        while scope is not None:
            if name in scope.vars:
                ty, mutable = scope.vars[name]
                return ty, mutable, crossed_boundary
            if scope.is_fn_boundary:
                crossed_boundary = True
            scope = scope.parent
        return None

    def declared_in_this_block(self, name):
        return name in self.vars

    def child(self, is_fn_boundary=False):
        return Scope(self, is_fn_boundary)


class FnContext:
    """Per-function-body state threaded through statement checking."""

    def __init__(self, return_type, self_struct=None, self_mutates=False):
        self.return_type = return_type
        self.self_struct = self_struct    # the Struct `$self` refers to, or None outside a method
        self.self_mutates = self_mutates  # whether $self is a mutable reference in this context
        self.loop_labels = []              # stack of (label_or_None,)
        self.generic_scope = {}            # name -> TypeVar, active generics in this function
        self.in_defer_depth = 0            # > 0 while checking a defer/errdefer body (syntax.md §6.7:
                                            # "try is an error inside a defer/errdefer body")


class Program:
    """The whole-program symbol table (single module, see module docstring)."""

    def __init__(self):
        self.structs = {}      # name -> Struct
        self.enums = {}        # name -> Enum
        self.interfaces = {}   # name -> Interface
        self.functions = {}    # name -> Method (is_static irrelevant at top level)
        self.consts = {}       # name -> (ast_node, resolved_type_or_None, value_or_None)
        self.statics = {}      # name -> (ast_node, resolved_type, value_or_None)
        self.use_aliases = {}  # alias -> target qualified name (best-effort, see module docstring)
        self._pending_error_unions = []  # [(ErrorUnion, span)] -- size<=8 checked after layout
        self._struct_specializations = {}  # (qualified_name, type-arg reprs) -> concrete Struct
        # (M9 self-host checkpoint, generic structs): one lowered-by-name
        # instance per distinct (struct, concrete type args) combination,
        # built on first use by `_specialize_struct` -- the same on-demand
        # style `lower.py`'s own generic-function monomorphization uses.
        self._struct_specialization_origin = {}  # concrete.qualified_name -> (generic template, type_args)
        # A concrete struct's own `.methods` is always empty (only its
        # `fields` are substituted) -- `lower.py`'s own generic-method
        # dispatch looks the template + type_args back up here, rather
        # than `Struct` growing a new field just for this.


class Sema:
    def __init__(self, module, diags, filename="<module>"):
        self.module = module
        self.diags = diags
        self.filename = filename
        self.program = Program()
        self._install_prelude_consts()

    def _install_prelude_consts(self):
        """A handful of prelude constants (prelude.md §2), enough for
        test fixtures to use ordinary-looking code without needing a
        real standard library yet (module docstring); not every prelude
        name, and no prelude *functions* beyond the ones _check_call
        already special-cases."""
        for name, value in (("KiB", 1024), ("MiB", 1024 ** 2), ("GiB", 1024 ** 3), ("TiB", 1024 ** 4)):
            self.program.consts[name] = (None, t.UINT, value)
        for name, value in (("PI", 3.14159265358979), ("E", 2.71828182845905)):
            self.program.consts[name] = (None, t.FLOAT, value)

    # ================================================================
    def run(self):
        self._collect()
        self._resolve_use()
        self._resolve_signatures()
        self._layout_sweep()
        self._consteval_decls()
        self._check_error_union_sizes()
        self._infer_mutating_methods()
        self._check_bodies()
        return self.program

    # ---------------------------------------------------- pass 1: collect --
    def _collect(self):
        p = self.program
        for item in self.module.items:
            if isinstance(item, ast.Function):
                self._declare_global(p.functions, item.name, item, "function")
            elif isinstance(item, ast.Struct):
                if self._declare_global(p.structs, item.name, item, "struct"):
                    p.structs[item.name] = t.Struct(item.name, item, self.module)
            elif isinstance(item, ast.Enum):
                if self._declare_global(p.enums, item.name, item, "enum"):
                    p.enums[item.name] = t.Enum(item.name, item, self.module)
            elif isinstance(item, ast.Interface):
                if self._declare_global(p.interfaces, item.name, item, "interface"):
                    p.interfaces[item.name] = t.Interface(item.name, item, self.module)
            elif isinstance(item, ast.ConstDecl):
                self._declare_global(p.consts, item.name, item, "const")
            elif isinstance(item, ast.StaticDecl):
                key = item.name[1:]  # static names carry a leading '$'
                self._declare_global(p.statics, key, item, "static")
            # GlobalAsm has no name to collect.

    def _declare_global(self, table, name, item, kind):
        if name in table and not isinstance(table[name], (t.Struct, t.Enum, t.Interface)):
            self.diags.error(DUPLICATE_DECL, _span_of(item),
                              "'{}' is already declared as a {}".format(name, kind))
            return False
        table.setdefault(name, item)
        return True

    # ------------------------------------------------- pass 2: resolve use --
    def _resolve_use(self):
        p = self.program
        for use in self.module.uses:
            visible_name = use.alias or use.path[-1]
            if use.group is not None:
                for item in use.group:
                    local_name = item.alias or item.name
                    p.use_aliases[local_name] = ".".join(use.path + [item.name])
            else:
                p.use_aliases[visible_name] = ".".join(use.path)

    # ------------------------------------------------ pass 2: signatures --
    def _resolve_signatures(self):
        p = self.program
        for name, struct in p.structs.items():
            item = struct.ast_node
            struct.is_packed = any(a.name == "packed" for a in item.attributes)
            soa_attr = next((a for a in item.attributes if a.name == "soa"), None)
            struct.is_soa = soa_attr is not None
            for a in item.attributes:
                if a.name == "align" and a.args:
                    struct.align_override = self._const_eval_int(a.args[0].value, {})
                if a.name == "soa":
                    for arg in a.args:
                        if arg.name == "align":
                            struct.soa_align = self._const_eval_int(arg.value, {})
            generics = self._make_generic_scope(item.generics)
            struct.generics = list(generics.values())
            for b in item.bounds:
                iface = self._resolve_interface_ref(b)
                if iface is not None:
                    struct.bounds.append(iface)
            seen_fields = set()
            for f in item.fields:
                if f.name in seen_fields:
                    self.diags.error(DUPLICATE_NAME, _span_of(f), "duplicate field '{}'".format(f.name))
                seen_fields.add(f.name)
                ty = self._resolve_type(f.type, generics)
                struct.fields.append(t.Field(f.name, ty, f.default, f.attributes))
            for m in item.methods:
                struct.methods[m.name] = self._resolve_method(m, generics, self_struct=struct)

        for name, enum in p.enums.items():
            item = enum.ast_node
            enum.generics = list(self._make_generic_scope(item.generics).values())
            if item.repr_type is not None:
                enum.repr_type = self._resolve_type(item.repr_type, {})
                for v in item.variants:
                    if v.value is None:
                        # syntax.md §4.3's own grammar makes "= expr"
                        # optional syntactically, but neither it nor
                        # any other spec document ever states an
                        # auto-increment rule for the omitted case
                        # (checked, not assumed) -- silently defaulting
                        # to one would be inventing behavior the spec
                        # never wrote down, not implementing it. A
                        # clear diagnostic here, instead of a confusing
                        # failure much later at `lower.py`'s own
                        # lowering stage (constructing the variant, or
                        # using it in `match`/`is`), is strictly
                        # better either way this question is
                        # eventually settled.
                        self.diags.error(
                            MISSING_ENUM_VALUE, _span_of(v),
                            "integer enum variant '{}' has no '= N' value".format(v.name),
                            "give it an explicit value, e.g. '{} = 0'; auto-increment is not specified "
                            "anywhere in the spec".format(v.name))
                        value = None
                    else:
                        value = self._const_eval_int(v.value, {})
                    enum.variants.append(t.EnumVariant(v.name, [], value))
            else:
                seen = set()
                for v in item.variants:
                    if v.name in seen:
                        self.diags.error(DUPLICATE_NAME, _span_of(v), "duplicate variant '{}'".format(v.name))
                    seen.add(v.name)
                    fields = [t.Field(f.name, self._resolve_type(f.type, {})) for f in v.fields]
                    enum.variants.append(t.EnumVariant(v.name, fields))

        for name, iface in p.interfaces.items():
            item = iface.ast_node
            iface.generics = list(self._make_generic_scope(item.generics).values())
            for m in item.methods:
                iface.methods[m.name] = self._resolve_method(m, {}, self_struct=None)

        for name, fn_item in list(p.functions.items()):
            if isinstance(fn_item, ast.Function):
                generics = self._make_generic_scope(fn_item.generics)
                p.functions[name] = self._resolve_method(fn_item, generics, self_struct=None)

        for name, item in list(p.statics.items()):
            if isinstance(item, ast.StaticDecl):
                ty = self._resolve_type(item.type, {})
                p.statics[name] = (item, ty, None)

    def _make_generic_scope(self, generic_params):
        scope = {}
        for g in generic_params:
            if g.is_const:
                scope[g.name] = t.TypeVar(g.name, ())
            else:
                bounds = tuple(b for b in (self._resolve_interface_ref(b) for b in g.bounds) if b)
                scope[g.name] = t.TypeVar(g.name, bounds)
        return scope

    def _resolve_interface_ref(self, type_path):
        name = ".".join(type_path.segments)
        iface = self.program.interfaces.get(name)
        if iface is None:
            self.diags.error(UNKNOWN_TYPE, _span_of(type_path), "unknown interface '{}'".format(name))
            return None
        return iface

    def _resolve_method(self, fn_item, generics, self_struct):
        params = [t.Field(p.name, self._resolve_type(p.type, generics) if p.type else t.VOID, p.default)
                  for p in fn_item.params if not p.is_variadic]
        ret = self._resolve_type(fn_item.return_type, generics) if fn_item.return_type is not None else t.VOID
        method = t.Method(fn_item.name, fn_item.is_static, list(generics.values()), params, ret,
                           fn_item.attributes, fn_item)
        return method

    # ------------------------------------------------------ type resolution --
    def _resolve_type(self, ast_type, generics):
        if ast_type is None:
            return t.VOID
        if isinstance(ast_type, ast.NeverType):
            return t.NEVER
        if isinstance(ast_type, ast.OptionalType):
            return t.Optional(self._resolve_type(ast_type.inner, generics))
        if isinstance(ast_type, ast.PointerType):
            return t.Pointer(self._resolve_type(ast_type.inner, generics), ast_type.is_volatile)
        if isinstance(ast_type, ast.ArrayType):
            inner = self._resolve_type(ast_type.inner, generics)
            if ast_type.size is None:
                return t.Array(inner, None)
            size = self._const_eval_int(ast_type.size, generics)
            if size is None or size < 0:
                self.diags.error(BAD_ARRAY_SIZE, _span_of(ast_type), "array size must be a non-negative integer constant")
                size = 0
            return t.Array(inner, size)
        if isinstance(ast_type, ast.FunctionType):
            params = tuple(self._resolve_type(p, generics) for p in ast_type.params)
            ret = self._resolve_type(ast_type.return_type, generics) if ast_type.return_type else t.VOID
            return t.FunctionPtr(params, ret)
        if isinstance(ast_type, ast.ErrorUnionType):
            ok = self._resolve_type(ast_type.ok, generics)
            err = self._resolve_type(ast_type.err, generics)
            eu = t.ErrorUnion(ok, err)
            self.program._pending_error_unions.append((eu, _span_of(ast_type)))
            return eu
        if isinstance(ast_type, ast.TypePath):
            return self._resolve_type_path(ast_type, generics)
        return t.ErrorType("unsupported syntax type {}".format(type(ast_type).__name__))

    def _resolve_type_path(self, path, generics):
        name = ".".join(path.segments)
        if len(path.segments) == 1 and name in generics:
            return generics[name]
        if len(path.segments) == 1:
            if name in t.PRIMITIVE_NAMES or name in t.ALIASES:
                return t.primitive(name)
            if name == "vec" and len(path.type_args) == 2:
                elem = self._resolve_type(path.type_args[0], generics)
                lanes = self._const_eval_int(path.type_args[1], generics)
                return t.Vec(elem, lanes or 1)
            if name == "mask" and len(path.type_args) == 1:
                lanes = self._const_eval_int(path.type_args[0], generics)
                return t.Mask(lanes or 1)
            if name == "atomic" and len(path.type_args) == 1:
                return t.Atomic(self._resolve_type(path.type_args[0], generics))
            if name == "zstring":
                return t.Array(t.BYTE, None)  # same layout as string (types.md §1)
            if name == "string":
                return t.Array(t.BYTE, None)
        p = self.program
        if name in p.structs:
            struct = p.structs[name]
            if struct.generics:
                # `Box<int32>` (M9 self-host checkpoint, generic
                # structs): previously returned the *bare* generic
                # struct unconditionally, silently ignoring
                # `path.type_args` entirely -- the real gap this
                # checkpoint fixes.
                if len(path.type_args) != len(struct.generics):
                    self.diags.error(WRONG_GENERIC_ARG_COUNT, _span_of(path),
                                      "'{}' takes {} type argument(s), found {}".format(
                                          name, len(struct.generics), len(path.type_args)))
                    return struct
                type_args = [self._resolve_type(a, generics) for a in path.type_args]
                for g, concrete in zip(struct.generics, type_args):
                    self._check_bound_satisfied(concrete, g.bounds, path)
                return _specialize_struct(self.program, struct, type_args)
            return struct
        if name in p.enums:
            return p.enums[name]
        if name in p.interfaces:
            self.diags.error(INTERFACE_AS_VALUE_TYPE, _span_of(path),
                              "'{}' is an interface and cannot be used as a value type".format(name),
                              "use a generic parameter, e.g. function f<T: {}>($x: T)".format(name))
            return t.ErrorType("interface as value type")
        self.diags.error(UNKNOWN_TYPE, _span_of(path), "unknown type '{}'".format(name))
        return t.ErrorType("unknown type " + name)

    # ------------------------------------------------------- pass 3: layout --
    def _layout_sweep(self):
        for s in self.program.structs.values():
            lay.ensure_struct_layout(s, self.diags, _span_of(s.ast_node))
        for e in self.program.enums.values():
            lay.ensure_enum_layout(e, self.diags, _span_of(e.ast_node))

    def _check_error_union_sizes(self):
        for eu, span in self.program._pending_error_unions:
            if isinstance(eu.err, t.ErrorType):
                continue
            size = lay.size_of(eu.err, self.diags, span)
            if size > 8:
                self.diags.error(ERROR_TYPE_TOO_BIG, span,
                                  "the error type is {} bytes; an error union's error type must fit in 8 bytes".format(size),
                                  "use an enum error, a pointer, or a narrower integer type")

    # ----------------------------------------------------- pass 4: consteval --
    def _consteval_decls(self):
        p = self.program
        evaluated = {}
        for name, item in p.consts.items():
            if isinstance(item, ast.ConstDecl):
                declared = self._resolve_type(item.type, {}) if item.type is not None else None
                value = self._const_eval(item.value, {}, evaluated)
                p.consts[name] = (item, declared, value)
                evaluated[name] = value
        for name, (item, ty, _) in list(p.statics.items()):
            if item.value is not None:
                value = self._const_eval(item.value, {}, evaluated)
                p.statics[name] = (item, ty, value)

    def _const_eval_int(self, expr, generics):
        value = self._const_eval(expr, generics, {})
        if isinstance(value, bool) or not isinstance(value, int):
            return None
        return value

    def _const_eval(self, expr, generics, named_consts):
        """Evaluates a compile-time constant expression. Returns None (and
        records a diagnostic) when `expr` is not one; supports literals,
        +- unary, the usual binary operators, and sizeof/alignof/offsetof,
        which is enough for array sizes, enum discriminants and simple
        `const` declarations (docs/spec/syntax.md §4.5, §5.6)."""
        if expr is None:
            return None
        if isinstance(expr, ast.IntLit):
            return expr.value
        if isinstance(expr, ast.FloatLit):
            return expr.value
        if isinstance(expr, ast.BoolLit):
            return expr.value
        if isinstance(expr, ast.CharLit):
            return expr.value[0] if expr.value else 0
        if isinstance(expr, ast.StringLit):
            return expr.value
        if isinstance(expr, ast.GroupExpr):
            return self._const_eval(expr.inner, generics, named_consts)
        if isinstance(expr, ast.PathExpr):
            name = ".".join(expr.segments)
            if len(expr.segments) == 1:
                if name in named_consts:
                    return named_consts[name]
                if name in self.program.consts:
                    item = self.program.consts[name]
                    if isinstance(item, tuple):
                        return item[2]
                enum = self.program.enums.get(expr.segments[0]) if len(expr.segments) > 1 else None
            if len(expr.segments) == 2:
                enum = self.program.enums.get(expr.segments[0])
                if enum is not None:
                    variant = enum.variant(expr.segments[1])
                    if variant is not None and variant.value is not None:
                        return variant.value
            self.diags.error(NOT_CONST, _span_of(expr), "'{}' is not a compile-time constant".format(name))
            return None
        if isinstance(expr, ast.UnaryExpr):
            v = self._const_eval(expr.operand, generics, named_consts)
            if v is None:
                return None
            if expr.op == "-":
                return -v
            if expr.op == "~":
                return ~v
            if expr.op == "not":
                return not v
            self.diags.error(NOT_CONST, _span_of(expr), "not a compile-time constant expression")
            return None
        if isinstance(expr, ast.BinaryExpr):
            a = self._const_eval(expr.left, generics, named_consts)
            b = self._const_eval(expr.right, generics, named_consts)
            if a is None or b is None:
                return None
            try:
                return _CONST_BINOPS[expr.op](a, b)
            except ZeroDivisionError:
                self.diags.error(CONST_DIV_ZERO, _span_of(expr), "division by zero in a constant expression")
                return None
            except KeyError:
                self.diags.error(NOT_CONST, _span_of(expr), "'{}' is not usable in a constant expression".format(expr.op))
                return None
        if isinstance(expr, ast.CastExpr):
            v = self._const_eval(expr.operand, generics, named_consts)
            return v
        if isinstance(expr, ast.CallExpr) and isinstance(expr.callee, ast.PathExpr) and len(expr.callee.segments) == 1:
            fname = expr.callee.segments[0]
            if fname == "sizeof" and len(expr.args) == 1:
                ty = self._type_arg_from_expr(expr.args[0].value, generics)
                return lay.size_of(ty, self.diags, _span_of(expr)) if ty is not None else None
            if fname == "alignof" and len(expr.args) == 1:
                ty = self._type_arg_from_expr(expr.args[0].value, generics)
                return lay.align_of(ty, self.diags, _span_of(expr)) if ty is not None else None
            if fname == "offsetof" and len(expr.args) == 1:
                # offsetof(T.field): the argument folds to PathExpr(["T", "field"])
                # at parse time (there is no '.' postfix on a bare type name).
                arg = expr.args[0].value
                if isinstance(arg, ast.PathExpr) and len(arg.segments) == 2:
                    base = self._type_arg_from_expr(
                        ast.PathExpr(arg.span, arg.segments[:1]), generics)
                    if isinstance(base, t.Struct):
                        lay.ensure_struct_layout(base, self.diags, _span_of(expr))
                        off = lay.offset_of(base, "$" + arg.segments[1], self.diags, _span_of(expr))
                        if off is not None:
                            return off
        self.diags.error(NOT_CONST, _span_of(expr), "not a compile-time constant expression")
        return None

    def _type_arg_from_expr(self, expr, generics):
        if isinstance(expr, ast.PathExpr):
            return self._resolve_type_path(ast.TypePath(expr.span, expr.segments, []), generics)
        return None

    # ---------------------------------------------- mutating-method inference --
    def _infer_mutating_methods(self):
        for struct in self.program.structs.values():
            for method in struct.methods.values():
                if method.ast_node.body is not None:
                    method.mutates_self = _writes_self(method.ast_node.body)
        changed = True
        while changed:
            changed = False
            for struct in self.program.structs.values():
                for method in struct.methods.values():
                    if method.mutates_self or method.ast_node.body is None:
                        continue
                    if _calls_mutating_self_method(method.ast_node.body, struct):
                        method.mutates_self = True
                        changed = True

    # -------------------------------------------------------- pass 5: bodies --
    def _check_bodies(self):
        p = self.program
        for fn in p.functions.values():
            if isinstance(fn, t.Method) and fn.ast_node.body is not None:
                self._check_function_body(fn, self_struct=None)
        for struct in p.structs.values():
            self._check_struct_conformance(struct)
            for method in struct.methods.values():
                if method.ast_node.body is not None:
                    self._check_function_body(method, self_struct=struct)

    def _check_function_body(self, method, self_struct):
        ctx = FnContext(method.return_type, self_struct, method.mutates_self)
        for g in method.generics:
            ctx.generic_scope[g.name] = g
        scope = Scope()
        if self_struct is not None and not method.is_static:
            scope.declare("$self", t.Pointer(self_struct), False)
        for p in method.params:
            scope.declare(p.name, p.type, False)
        self._check_block(method.ast_node.body, scope, ctx)

    def _check_struct_conformance(self, struct):
        for iface in struct.bounds:
            missing = []
            for name, isig in iface.methods.items():
                msig = struct.methods.get(name)
                if msig is None:
                    missing.append(name)
                elif len(msig.params) != len(isig.params) or not _type_eq(msig.return_type, isig.return_type):
                    self.diags.error(
                        INTERFACE_METHOD_MISMATCH, _span_of(struct.ast_node),
                        "'{}.{}' does not match the signature required by interface '{}'".format(
                            struct.qualified_name, name, iface.qualified_name))
            if missing:
                self.diags.error(
                    MISSING_INTERFACE_METHODS, _span_of(struct.ast_node),
                    "'{}' is missing method(s) required by interface '{}': {}".format(
                        struct.qualified_name, iface.qualified_name, ", ".join(sorted(missing))))

    # ---- statements -----------------------------------------------------
    def _check_block(self, block, scope, ctx):
        inner = scope.child()
        for stmt in block.statements:
            self._check_stmt(stmt, inner, ctx)

    def _check_stmt(self, stmt, scope, ctx):
        if isinstance(stmt, ast.LetStmt):
            declared = self._resolve_type(stmt.type, ctx.generic_scope) if stmt.type is not None else None
            value_ty = self._check_expr(stmt.value, scope, ctx, declared)
            final = declared if declared is not None else value_ty
            if declared is not None and not self._assignable(value_ty, declared):
                self._type_error(stmt.value, declared, value_ty)
            if scope.declared_in_this_block(stmt.name):
                self.diags.error(DUPLICATE_NAME, _span_of(stmt), "'{}' is already declared in this block".format(stmt.name))
            scope.declare(stmt.name, final, False)
        elif isinstance(stmt, ast.VarStmt):
            declared = self._resolve_type(stmt.type, ctx.generic_scope) if stmt.type is not None else None
            if stmt.value is not None:
                value_ty = self._check_expr(stmt.value, scope, ctx, declared)
                final = declared if declared is not None else value_ty
                if declared is not None and not self._assignable(value_ty, declared):
                    self._type_error(stmt.value, declared, value_ty)
            else:
                final = declared if declared is not None else t.ErrorType("var with no type or value")
            if scope.declared_in_this_block(stmt.name):
                self.diags.error(DUPLICATE_NAME, _span_of(stmt), "'{}' is already declared in this block".format(stmt.name))
            scope.declare(stmt.name, final, True)
        elif isinstance(stmt, ast.AssignStmt):
            self._check_assign_target(stmt.target, scope, ctx)
            target_ty = self._check_expr(stmt.target, scope, ctx)
            value_ty = self._check_expr(stmt.value, scope, ctx, target_ty)
            if stmt.op != "=" and not isinstance(target_ty, t.ErrorType) and not t.is_numeric(target_ty) and \
                    not isinstance(target_ty, t.Vec):
                self.diags.error(TYPE_MISMATCH, _span_of(stmt), "'{}' needs a numeric operand".format(stmt.op))
            elif not self._assignable(value_ty, target_ty):
                self._type_error(stmt.value, target_ty, value_ty)
        elif isinstance(stmt, ast.ExprStmt):
            if isinstance(stmt.expr, ast.AnonFn):
                self._check_closure_non_capture(stmt.expr, scope)
            ty = self._check_expr(stmt.expr, scope, ctx)
            if isinstance(ty, t.ErrorUnion):
                self.diags.error(DISCARDED_ERROR_UNION, _span_of(stmt),
                                  "a 'T|E' value is discarded here", "handle it with 'try' or 'catch'")
        elif isinstance(stmt, ast.ReturnStmt):
            if stmt.value is not None:
                ty = self._check_expr(stmt.value, scope, ctx, ctx.return_type)
                if not self._assignable(ty, ctx.return_type):
                    self._type_error(stmt.value, ctx.return_type, ty)
            elif not (t.is_void(ctx.return_type)):
                self.diags.error(BAD_RETURN, _span_of(stmt), "a value is required here (the function returns '{}')".format(t.display(ctx.return_type)))
        elif isinstance(stmt, ast.IfStmt):
            for cond, body in stmt.branches:
                self._check_condition(cond, scope, ctx)
                self._check_block(body, scope, ctx)
            if stmt.else_block is not None:
                self._check_block(stmt.else_block, scope, ctx)
        elif isinstance(stmt, ast.WhileStmt):
            self._check_condition(stmt.cond, scope, ctx)
            ctx.loop_labels.append(stmt.label)
            self._check_block(stmt.body, scope, ctx)
            ctx.loop_labels.pop()
        elif isinstance(stmt, ast.LoopStmt):
            ctx.loop_labels.append(stmt.label)
            self._check_block(stmt.body, scope, ctx)
            ctx.loop_labels.pop()
        elif isinstance(stmt, ast.ForStmt):
            self._check_for(stmt, scope, ctx)
        elif isinstance(stmt, (ast.BreakStmt, ast.ContinueStmt)):
            if stmt.label is not None and stmt.label not in ctx.loop_labels:
                self.diags.error(BAD_BREAK_CONTINUE, _span_of(stmt), "no enclosing loop labelled '{}'".format(stmt.label))
            elif not ctx.loop_labels:
                self.diags.error(BAD_BREAK_CONTINUE, _span_of(stmt), "not inside a loop")
        elif isinstance(stmt, ast.DeferStmt):
            ctx.in_defer_depth += 1
            if isinstance(stmt.body, ast.Block):
                self._check_block(stmt.body, scope, ctx)
            else:
                self._check_expr(stmt.body.expr, scope, ctx)
            ctx.in_defer_depth -= 1
        elif isinstance(stmt, ast.UsingStmt):
            self._check_expr(stmt.target, scope, ctx)
            self._check_block(stmt.body, scope, ctx)
        elif isinstance(stmt, ast.TempStmt):
            self._check_block(stmt.body, scope, ctx)
        elif isinstance(stmt, ast.Block):
            self._check_block(stmt, scope, ctx)
        # ErrorStmt and unrecognised nodes: already diagnosed at parse time.

    def _quiet_type_of(self, expr, scope):
        """A minimal, diagnostic-free type lookup used only to decide
        mutability below -- the full `_check_expr(target, ...)` call right
        after this one already reports every real type error on the
        target exactly once; this must never report anything itself, or
        the same mistake would be reported twice."""
        if isinstance(expr, ast.VarRef):
            found = scope.lookup(expr.name)
            return found[0] if found else None
        if isinstance(expr, ast.FieldExpr):
            base = t.struct_of(self._quiet_type_of(expr.receiver, scope))
            if isinstance(base, t.Struct):
                field = next((f for f in base.fields if f.name == "$" + expr.name), None)
                return field.type if field is not None else None
            return None
        if isinstance(expr, ast.IndexExpr):
            base = self._quiet_type_of(expr.receiver, scope)
            return base.inner if isinstance(base, t.Array) else None
        if isinstance(expr, ast.UnaryExpr) and expr.op == "*":
            base = self._quiet_type_of(expr.operand, scope)
            return t.pointee(base) if isinstance(base, t.Pointer) else None
        return None

    def _check_assign_target(self, target, scope, ctx):
        """`let` freezes the whole value, fields included; it does not
        freeze what a pointer it holds points to (memory.md §8), so a
        write through *any* pointer anywhere in the `.`/`[]` chain is
        always allowed, and only matters when the chain is pure
        value-field access all the way down to an immutable root."""
        root = target
        while isinstance(root, (ast.FieldExpr, ast.IndexExpr)):
            root = root.receiver
        if not isinstance(root, ast.VarRef):
            return  # e.g. `*$p = ...`: writing through a pointer, always fine
        found = scope.lookup(root.name)
        if found is None:
            return  # already reported by the _check_expr(target) call that follows
        _, root_mutable, _ = found
        if root is target:
            if not root_mutable:
                self.diags.error(ASSIGN_TO_LET, _span_of(target),
                                  "cannot assign to '{}': it was declared with 'let'".format(root.name),
                                  "declare it with 'var' instead")
            return
        node = target
        crossed_pointer = False
        while isinstance(node, (ast.FieldExpr, ast.IndexExpr)):
            if isinstance(self._quiet_type_of(node.receiver, scope), t.Pointer):
                crossed_pointer = True
                break
            node = node.receiver
        if not crossed_pointer and not root_mutable:
            self.diags.error(ASSIGN_TO_LET, _span_of(target),
                              "cannot assign to a field of '{}': it was declared with 'let'".format(root.name),
                              "declare it with 'var' instead")

    def _check_for(self, stmt, scope, ctx):
        inner = scope.child()
        if isinstance(stmt.iterable, ast.RangeExpr):
            self._check_expr(stmt.iterable.start, scope, ctx)
            self._check_expr(stmt.iterable.end, scope, ctx)
            elem_ty = t.INT
            if stmt.index_name:
                inner.declare(stmt.index_name, t.INT, False)
            inner.declare(stmt.value_name, elem_ty, False)
        else:
            iter_ty = self._check_expr(stmt.iterable, scope, ctx)
            elem_ty = t.ErrorType("not iterable")
            if isinstance(iter_ty, t.Array):
                elem_ty = iter_ty.inner
            elif not isinstance(iter_ty, t.ErrorType):
                self.diags.error(TYPE_MISMATCH, _span_of(stmt.iterable),
                                  "'{}' is not iterable".format(t.display(iter_ty)))
            if stmt.index_name:
                inner.declare(stmt.index_name, t.UINT, False)
            inner.declare(stmt.value_name, elem_ty, False)
        ctx.loop_labels.append(stmt.label)
        self._check_block(stmt.body, inner, ctx)
        ctx.loop_labels.pop()

    def _check_condition(self, expr, scope, ctx):
        ty = self._check_expr(expr, scope, ctx)
        if not t.is_bool(ty) and not isinstance(ty, t.ErrorType):
            self.diags.error(COND_NOT_BOOL, _span_of(expr), "a condition must be 'bool', found '{}'".format(t.display(ty)))

    def _check_closure_non_capture(self, anon_fn, scope):
        param_names = {p.name for p in anon_fn.params}
        body = anon_fn.expr_body if anon_fn.expr_body is not None else anon_fn.block_body
        for name in _free_var_refs(body, bound=set(param_names)):
            if scope.lookup(name) is not None:
                self.diags.error(
                    CLOSURE_CAPTURE, _span_of(anon_fn),
                    "this function refers to the outer variable '{}'".format(name),
                    "AXP-core closures cannot capture; pass it as a parameter instead")

    # ---- expressions ------------------------------------------------------
    def _check_expr(self, expr, scope, ctx, expected=None):
        """`expected`, when given, is the type this expression is being
        used as (a `let`/`var` declared type, a `return` type, a call
        argument's parameter type, ...). A numeric literal is untyped
        until used (types.md §6, syntax.md §5.6), so it adapts to
        `expected` here instead of always being int64/float64 and then
        failing to narrow at the assignability check that follows."""
        if isinstance(expr, ast.IntLit):
            if expected is not None and t.is_numeric(expected) and _int_literal_fits(expr.value, expected):
                return expected
            return t.INT
        if isinstance(expr, ast.FloatLit):
            if expected is not None and t.is_float(expected):
                return expected
            return t.FLOAT
        if isinstance(expr, ast.CharLit):
            return t.BYTE
        if isinstance(expr, ast.StringLit):
            return t.Array(t.BYTE, None)
        if isinstance(expr, ast.BoolLit):
            return t.BOOL
        if isinstance(expr, ast.NullLit):
            return t.Optional(t.ErrorType("null"))
        if isinstance(expr, ast.VarRef):
            found = scope.lookup(expr.name)
            if found is not None:
                return found[0]
            static = self.program.statics.get(expr.name[1:])
            if static is not None:
                return static[1]
            self.diags.error(UNKNOWN_NAME, _span_of(expr), "'{}' is not declared".format(expr.name))
            return t.ErrorType("undeclared")
        if isinstance(expr, ast.PathExpr):
            return self._check_path_expr(expr, scope, ctx)
        if isinstance(expr, ast.GroupExpr):
            return self._check_expr(expr.inner, scope, ctx, expected)
        if isinstance(expr, ast.ArrayLit):
            elem_expected = expected.inner if isinstance(expected, t.Array) else None
            elem_ty = t.ErrorType("empty array")
            for el in expr.elements:
                elem_ty = self._check_expr(el, scope, ctx, elem_expected)
            return t.Array(elem_ty, len(expr.elements))
        if isinstance(expr, ast.CallExpr):
            return self._check_call(expr, scope, ctx)
        if isinstance(expr, ast.GenericCallExpr):
            return self._check_generic_call(expr, scope, ctx)
        if isinstance(expr, ast.FieldExpr):
            return self._check_field(expr, scope, ctx)
        if isinstance(expr, ast.OptFieldExpr):
            recv = self._check_expr(expr.receiver, scope, ctx)
            inner = recv.inner if isinstance(recv, t.Optional) else recv
            field_ty = self._field_type(inner, expr.name, expr)
            return t.Optional(field_ty)
        if isinstance(expr, ast.IndexExpr):
            recv = self._check_expr(expr.receiver, scope, ctx)
            self._check_expr(expr.index, scope, ctx)
            if isinstance(recv, t.Array):
                return recv.inner
            if not isinstance(recv, t.ErrorType):
                self.diags.error(BAD_INDEX, _span_of(expr), "'{}' cannot be indexed".format(t.display(recv)))
            return t.ErrorType("bad index")
        if isinstance(expr, ast.UnaryExpr):
            return self._check_unary(expr, scope, ctx)
        if isinstance(expr, ast.TryExpr):
            if ctx.in_defer_depth > 0:
                # syntax.md §6.7: "try is an error inside a defer/
                # errdefer body" -- a defer's own cleanup already runs
                # during unwinding (including an error unwind, for
                # errdefer), so a `try` inside one would need to
                # itself propagate an error out of a scope that is
                # already in the middle of exiting through one.
                self.diags.error(TRY_IN_DEFER, _span_of(expr), "'try' is not allowed inside a "
                                  "'defer'/'errdefer' body")
            inner = self._check_expr(expr.operand, scope, ctx)
            if not isinstance(inner, t.ErrorUnion):
                if not isinstance(inner, t.ErrorType):
                    self.diags.error(BAD_TRY_CATCH, _span_of(expr), "'try' needs a 'T|E' value, found '{}'".format(t.display(inner)))
                return t.ErrorType("bad try")
            if not self._assignable(inner.err, ctx.return_type.err if isinstance(ctx.return_type, t.ErrorUnion) else None):
                self.diags.error(BAD_TRY_CATCH, _span_of(expr),
                                  "the enclosing function must return a 'T|E' whose error accepts '{}'".format(t.display(inner.err)))
            return inner.ok
        if isinstance(expr, ast.CastExpr):
            self._check_expr(expr.operand, scope, ctx)
            return self._resolve_type(expr.type, ctx.generic_scope)
        if isinstance(expr, ast.BinaryExpr):
            return self._check_binary(expr, scope, ctx)
        if isinstance(expr, ast.IsExpr):
            scrut = self._check_expr(expr.scrutinee, scope, ctx)
            self._check_pattern(expr.pattern, scrut, scope, ctx)
            return t.BOOL
        if isinstance(expr, ast.InExpr):
            self._check_expr(expr.value, scope, ctx)
            self._check_expr(expr.range, scope, ctx)
            return t.BOOL
        if isinstance(expr, ast.RangeExpr):
            self._check_expr(expr.start, scope, ctx)
            self._check_expr(expr.end, scope, ctx)
            if expr.step is not None:
                self._check_expr(expr.step, scope, ctx)
            return t.ErrorType("range is not a value")
        if isinstance(expr, ast.NullCoalesceExpr):
            left = self._check_expr(expr.left, scope, ctx)
            right = self._check_expr(expr.right, scope, ctx)
            return left.inner if isinstance(left, t.Optional) else right
        if isinstance(expr, ast.CatchExpr):
            return self._check_catch(expr, scope, ctx)
        if isinstance(expr, ast.AnonFn):
            self._check_closure_non_capture(expr, scope)
            return self._check_anon_fn(expr, scope, ctx)
        if isinstance(expr, ast.MatchExpr):
            return self._check_match(expr, scope, ctx)
        if isinstance(expr, ast.AsmExpr):
            for op in expr.operands:
                if isinstance(op, ast.AsmRegOperand) and op.expr is not None:
                    self._check_expr(op.expr, scope, ctx)
            return t.VOID
        if isinstance(expr, ast.EllipsisPlaceholder):
            return t.ErrorType("placeholder")
        return t.ErrorType("unchecked expr {}".format(type(expr).__name__))

    def _check_path_expr(self, expr, scope, ctx):
        if len(expr.segments) == 1:
            name = expr.segments[0]
            if name in ctx.generic_scope:
                return t.ErrorType("type used as a value")
            if name in self.program.functions:
                fn = self.program.functions[name]
                return t.FunctionPtr(tuple(p.type for p in fn.params), fn.return_type)
            if name in self.program.consts:
                _, ty, value = self.program.consts[name]
                return ty if ty is not None else _infer_const_type(value)
            if name in self.program.statics:
                return self.program.statics[name][1]
            if name in self.program.structs or name in self.program.enums:
                return t.ErrorType("type used as a value")
        if len(expr.segments) == 2:
            enum = self.program.enums.get(expr.segments[0])
            if enum is not None and enum.variant(expr.segments[1]) is not None:
                return enum
        self.diags.error(UNKNOWN_NAME, _span_of(expr), "'{}' is not declared".format(".".join(expr.segments)))
        return t.ErrorType("undeclared")

    def _check_unary(self, expr, scope, ctx):
        if expr.op == "&":
            # Checked without re-visiting shared sub-nodes (calling
            # _check_expr twice on the same node would duplicate any
            # diagnostic inside it).
            if isinstance(expr.operand, ast.IndexExpr):
                recv_ty = self._check_expr(expr.operand.receiver, scope, ctx)
                self._check_expr(expr.operand.index, scope, ctx)
                if isinstance(recv_ty, t.Array) and isinstance(recv_ty.inner, t.Struct) and recv_ty.inner.is_soa:
                    self.diags.error(SOA_ADDRESS_OF_ELEMENT, _span_of(expr),
                                      "cannot take the address of an element of an @soa array",
                                      "access a column instead, e.g. &array[i].field")
                elem_ty = recv_ty.inner if isinstance(recv_ty, t.Array) else t.ErrorType("bad index")
                return t.Pointer(elem_ty)
            base_ty = self._check_expr(expr.operand, scope, ctx)
            return t.Pointer(base_ty)
        ty = self._check_expr(expr.operand, scope, ctx)
        if expr.op == "*":
            return t.pointee(ty) if isinstance(ty, t.Pointer) else t.ErrorType("not a pointer")
        if expr.op == "not":
            return t.BOOL
        return ty

    def _check_binary(self, expr, scope, ctx):
        left = self._check_expr(expr.left, scope, ctx)
        right = self._check_expr(expr.right, scope, ctx)
        if expr.op in ("and", "or"):
            return t.BOOL
        if expr.op in ("==", "!=", "<", "<=", ">", ">="):
            return t.BOOL
        return left if not isinstance(left, t.ErrorType) else right

    def _check_call(self, expr, scope, ctx):
        if isinstance(expr.callee, ast.PathExpr) and len(expr.callee.segments) == 1:
            name = expr.callee.segments[0]
            if name in self.program.structs:
                struct = self.program.structs[name]
                self._check_struct_ctor_args(struct, expr, scope, ctx)
                return struct
            if name in _VARIADIC_BUILTINS:
                for arg in expr.args:
                    self._check_expr(arg.value, scope, ctx)
                return _VARIADIC_BUILTINS[name]
            if name in _UNARY_SAME_TYPE_BUILTINS and expr.args:
                arg_ty = self._check_expr(expr.args[0].value, scope, ctx)
                for arg in expr.args[1:]:
                    self._check_expr(arg.value, scope, ctx)
                return arg_ty
            if name == "select" and len(expr.args) == 3:
                self._check_expr(expr.args[0].value, scope, ctx)
                a_ty = self._check_expr(expr.args[1].value, scope, ctx)
                self._check_expr(expr.args[2].value, scope, ctx)
                return a_ty
            if name in _ATOMIC_BUILTINS:
                return self._check_atomic_call(name, expr, scope, ctx)
            if name == "syscall6":
                if len(expr.args) != 7:
                    self.diags.error(WRONG_ARG_COUNT, _span_of(expr),
                                      "'syscall6' expects 7 argument(s) ($nr plus 6), found {}".format(
                                          len(expr.args)))
                for arg in expr.args:
                    if isinstance(arg.value, ast.StringLit):
                        # A string literal's own address (lower.py's
                        # `str_addr`), e.g. a syscall path argument --
                        # not an `int`, but every pointer is a valid
                        # 64-bit syscall register value (abi.md §3.2).
                        continue
                    arg_ty = self._check_expr(arg.value, scope, ctx, t.INT)
                    if not self._assignable(arg_ty, t.INT):
                        self._type_error(arg.value, t.INT, arg_ty)
                return t.INT
            if name == "alloc" and len(expr.args) == 1:
                return t.Pointer(self._check_expr(expr.args[0].value, scope, ctx))
            if name == "temp_alloc" and len(expr.args) == 1:
                # M6's r14 bump allocator (memory.md §1.2). lower.py
                # additionally requires the argument to be a compile-
                # time constant (and a multiple of 16) for now -- not
                # enforced here, since that is a lowering-stage
                # restriction (ir.md's own scoping style), not a type
                # error.
                arg_ty = self._check_expr(expr.args[0].value, scope, ctx, t.UINT)
                if not self._assignable(arg_ty, t.UINT):
                    self._type_error(expr.args[0].value, t.UINT, arg_ty)
                return t.Pointer(t.BYTE)
            if name in ("sizeof", "alignof", "offsetof") and len(expr.args) == 1:
                # These intrinsics are usable anywhere, not only inside a
                # `const`; reuse the const-eval machinery for the value,
                # since the rule (and the layout it depends on) is the
                # same either way (prelude.md §3).
                value = self._const_eval(expr, ctx.generic_scope, {})
                return t.UINT if value is not None else t.ErrorType("bad " + name)
            if name == "get_mxcsr" and len(expr.args) == 0:
                # abi.md §1.8 / semantics.md §4: a plain 32-bit register,
                # exposed here as a bare prelude-style builtin (M6
                # checkpoint 16) -- the same scoping choice `std.math`'s
                # own `sqrt`/`abs`/... already made, since a real
                # `cpu.get_mxcsr()` module namespace does not exist yet.
                return t.primitive("uint32")
            if name == "set_mxcsr" and len(expr.args) == 1:
                arg_ty = self._check_expr(expr.args[0].value, scope, ctx, t.primitive("uint32"))
                if not self._assignable(arg_ty, t.primitive("uint32")):
                    self._type_error(expr.args[0].value, t.primitive("uint32"), arg_ty)
                return t.VOID
            if name in ("free", "assert", "assume"):
                for arg in expr.args:
                    self._check_expr(arg.value, scope, ctx)
                return t.VOID
            if name in ("panic", "unreachable"):
                for arg in expr.args:
                    self._check_expr(arg.value, scope, ctx)
                return t.NEVER
        if isinstance(expr.callee, ast.FieldExpr):
            return self._check_method_call(expr, scope, ctx)
        if isinstance(expr.callee, ast.PathExpr) and len(expr.callee.segments) == 2 and \
                expr.callee.segments[0] in self.program.structs:
            struct = self.program.structs[expr.callee.segments[0]]
            method = struct.methods.get(expr.callee.segments[1])
            if method is None:
                for arg in expr.args:
                    self._check_expr(arg.value, scope, ctx)
                self.diags.error(UNKNOWN_METHOD, _span_of(expr),
                                  "'{}' has no static method '{}'".format(struct.qualified_name, expr.callee.segments[1]))
                return t.ErrorType("bad static call")
            if len(expr.args) != len(method.params):
                self.diags.error(WRONG_ARG_COUNT, _span_of(expr),
                                  "'{}' expects {} argument(s), found {}".format(
                                      expr.callee.segments[1], len(method.params), len(expr.args)))
                for arg in expr.args:
                    self._check_expr(arg.value, scope, ctx)
            else:
                for arg, param in zip(expr.args, method.params):
                    arg_ty = self._check_expr(arg.value, scope, ctx, param.type)
                    if not self._assignable(arg_ty, param.type):
                        self._type_error(arg.value, param.type, arg_ty)
            return method.return_type
        if isinstance(expr.callee, ast.PathExpr) and len(expr.callee.segments) == 2 and \
                expr.callee.segments[0] in self.program.enums:
            enum = self.program.enums[expr.callee.segments[0]]
            variant = enum.variant(expr.callee.segments[1])
            if variant is None:
                for arg in expr.args:
                    self._check_expr(arg.value, scope, ctx)
                self.diags.error(UNKNOWN_NAME, _span_of(expr),
                                  "'{}' has no variant '{}'".format(enum.qualified_name, expr.callee.segments[1]))
                return t.ErrorType("bad enum constructor")
            if len(expr.args) != len(variant.fields):
                self.diags.error(BAD_PATTERN_ARITY, _span_of(expr),
                                  "'{}' takes {} field(s), {} given".format(
                                      variant.name, len(variant.fields), len(expr.args)))
                for arg in expr.args:
                    self._check_expr(arg.value, scope, ctx)
            else:
                for arg, field in zip(expr.args, variant.fields):
                    arg_ty = self._check_expr(arg.value, scope, ctx, field.type)
                    if not self._assignable(arg_ty, field.type):
                        self._type_error(arg.value, field.type, arg_ty)
            return enum
        callee_ty = self._check_expr(expr.callee, scope, ctx)
        if isinstance(callee_ty, t.FunctionPtr):
            if len(expr.args) != len(callee_ty.params):
                self.diags.error(WRONG_ARG_COUNT, _span_of(expr),
                                  "expected {} argument(s), found {}".format(len(callee_ty.params), len(expr.args)))
                for arg in expr.args:
                    self._check_expr(arg.value, scope, ctx)
            else:
                for arg, param_ty in zip(expr.args, callee_ty.params):
                    arg_ty = self._check_expr(arg.value, scope, ctx, param_ty)
                    if not self._assignable(arg_ty, param_ty):
                        self._type_error(arg.value, param_ty, arg_ty)
            return callee_ty.return_type
        for arg in expr.args:
            self._check_expr(arg.value, scope, ctx)
        if not isinstance(callee_ty, t.ErrorType):
            self.diags.error(BAD_CALL_TARGET, _span_of(expr), "'{}' is not callable".format(t.display(callee_ty)))
        return t.ErrorType("bad call")

    def _check_atomic_call(self, name, expr, scope, ctx):
        """M5's atomic builtins (see the `_ATOMIC_BUILTINS` module
        docstring): every one but `atomic_fence` takes a `*T` pointer
        first, and -- for `atomic_store`/`atomic_fetch_add`/
        `atomic_fetch_sub`/`atomic_cas` -- one or two further `T`
        values, where `T` is whatever the pointer points to."""
        if name == "atomic_fence":
            if expr.args:
                self.diags.error(WRONG_ARG_COUNT, _span_of(expr),
                                  "'atomic_fence' expects 0 argument(s), found {}".format(len(expr.args)))
            return t.VOID
        expected_args = {"atomic_load": 1, "atomic_store": 2, "atomic_fetch_add": 2,
                          "atomic_fetch_sub": 2, "atomic_cas": 3}[name]
        if len(expr.args) != expected_args:
            self.diags.error(WRONG_ARG_COUNT, _span_of(expr),
                              "'{}' expects {} argument(s), found {}".format(name, expected_args, len(expr.args)))
            for arg in expr.args:
                self._check_expr(arg.value, scope, ctx)
            return t.ErrorType("bad " + name)
        ptr_ty = self._check_expr(expr.args[0].value, scope, ctx)
        if not isinstance(ptr_ty, t.Pointer):
            self.diags.error(TYPE_MISMATCH, _span_of(expr.args[0].value),
                              "'{}'s first argument must be a pointer, found '{}'".format(name, t.display(ptr_ty)))
            for arg in expr.args[1:]:
                self._check_expr(arg.value, scope, ctx)
            return t.ErrorType("bad " + name)
        pointee = ptr_ty.inner
        for arg in expr.args[1:]:
            arg_ty = self._check_expr(arg.value, scope, ctx, pointee)
            if not self._assignable(arg_ty, pointee):
                self._type_error(arg.value, pointee, arg_ty)
        return t.VOID if name == "atomic_store" else pointee

    def _check_struct_ctor_args(self, struct, expr, scope, ctx):
        positional = [a for a in expr.args if a.name is None]
        named = [a for a in expr.args if a.name is not None]
        if len(positional) > len(struct.fields):
            self.diags.error(WRONG_ARG_COUNT, _span_of(expr),
                              "'{}' has {} field(s), {} positional argument(s) given".format(
                                  struct.qualified_name, len(struct.fields), len(positional)))
        for field, arg in zip(struct.fields, positional):
            arg_ty = self._check_expr(arg.value, scope, ctx, field.type)
            if not self._assignable(arg_ty, field.type):
                self._type_error(arg.value, field.type, arg_ty)
        field_by_name = {f.name[1:]: f for f in struct.fields}
        for arg in named:
            field = field_by_name.get(arg.name)
            if field is None:
                self.diags.error(UNKNOWN_FIELD, _span_of(arg),
                                  "'{}' has no field '{}'".format(struct.qualified_name, arg.name))
                self._check_expr(arg.value, scope, ctx)
                continue
            arg_ty = self._check_expr(arg.value, scope, ctx, field.type)
            if not self._assignable(arg_ty, field.type):
                self._type_error(arg.value, field.type, arg_ty)

    def _check_method_call(self, expr, scope, ctx):
        """`$x.method(...)`: besides the usual argument checking, this is
        where a mutating method called on an immutable receiver is
        caught (memory.md §8: `let` freezes the value, so a mutating
        method call on a `let`-bound struct *value* is as much a
        violation as assigning to one of its fields directly; a receiver
        reached through a pointer is always fine, same rule as
        _check_assign_target)."""
        field = expr.callee
        recv_ty = self._check_expr(field.receiver, scope, ctx)
        struct = t.struct_of(recv_ty)
        if struct is None and isinstance(recv_ty, t.TypeVar):
            # $x: T where T: SomeBound -- dispatch through the bound,
            # same as the non-call field-access path in _check_field.
            method = next((b.methods[field.name] for b in recv_ty.bounds if field.name in b.methods), None)
            if method is None:
                for arg in expr.args:
                    self._check_expr(arg.value, scope, ctx)
                self.diags.error(UNKNOWN_METHOD, _span_of(expr),
                                  "none of '{}'s bounds declare a method '{}'".format(recv_ty.name, field.name))
                return t.ErrorType("bad method call")
            if len(expr.args) != len(method.params):
                self.diags.error(WRONG_ARG_COUNT, _span_of(expr),
                                  "'{}' expects {} argument(s), found {}".format(field.name, len(method.params), len(expr.args)))
                for arg in expr.args:
                    self._check_expr(arg.value, scope, ctx)
            else:
                for arg, param in zip(expr.args, method.params):
                    self._check_expr(arg.value, scope, ctx, param.type)
            return method.return_type
        if struct is None:
            for arg in expr.args:
                self._check_expr(arg.value, scope, ctx)
            if not isinstance(recv_ty, t.ErrorType):
                self.diags.error(UNKNOWN_METHOD, _span_of(expr), "'{}' has no method '{}'".format(t.display(recv_ty), field.name))
            return t.ErrorType("bad method call")
        method = struct.methods.get(field.name) or _substituted_struct_method(self.program, struct, field.name)
        if method is None:
            for bound in struct.bounds:
                method = bound.methods.get(field.name)
                if method is not None:
                    break
        if method is None:
            for arg in expr.args:
                self._check_expr(arg.value, scope, ctx)
            self.diags.error(UNKNOWN_METHOD, _span_of(expr), "'{}' has no method '{}'".format(struct.qualified_name, field.name))
            return t.ErrorType("bad method call")
        if len(expr.args) != len(method.params):
            self.diags.error(WRONG_ARG_COUNT, _span_of(expr),
                              "'{}' expects {} argument(s), found {}".format(field.name, len(method.params), len(expr.args)))
            for arg in expr.args:
                self._check_expr(arg.value, scope, ctx)
        else:
            for arg, param in zip(expr.args, method.params):
                arg_ty = self._check_expr(arg.value, scope, ctx, param.type)
                if not self._assignable(arg_ty, param.type):
                    self._type_error(arg.value, param.type, arg_ty)
        if method.mutates_self and not isinstance(recv_ty, t.Pointer) and not self._receiver_is_mutable(field.receiver, scope):
            self.diags.error(MUTATE_VIA_LET, _span_of(expr),
                              "'{}' calls a method that writes '$self', but this value was declared with 'let'".format(field.name),
                              "declare it with 'var' instead")
        return method.return_type

    def _receiver_is_mutable(self, receiver, scope):
        """Whether a direct-value method receiver is `var` all the way to
        its root (mirrors the walk in _check_assign_target, but a method
        call reads the receiver rather than assigning to it, so a
        pointer anywhere in the chain also makes this moot -- callers
        only reach here once recv_ty was already confirmed not to be a
        pointer at the outermost level)."""
        node = receiver
        while isinstance(node, (ast.FieldExpr, ast.IndexExpr)):
            if isinstance(self._quiet_type_of(node.receiver, scope), t.Pointer):
                return True
            node = node.receiver
        if isinstance(node, ast.VarRef):
            found = scope.lookup(node.name)
            return found[1] if found is not None else True
        return True

    def _check_generic_call(self, expr, scope, ctx):
        type_args = [self._resolve_type(a, ctx.generic_scope) for a in expr.type_args]
        if isinstance(expr.callee, ast.PathExpr) and len(expr.callee.segments) == 1:
            name = expr.callee.segments[0]
            if name == "alloc_slice" and len(type_args) == 1:
                for arg in expr.args:
                    self._check_expr(arg.value, scope, ctx, t.UINT)
                return t.Array(type_args[0], None)
            if name == "parse" and len(type_args) == 1:
                for arg in expr.args:
                    self._check_expr(arg.value, scope, ctx)
                return t.ErrorUnion(type_args[0], t.ErrorType("ParseError"))
            if name == "bitcast" and len(type_args) == 1:
                for arg in expr.args:
                    self._check_expr(arg.value, scope, ctx)
                return type_args[0]
            struct = self.program.structs.get(name)
            if struct is not None and struct.generics:
                # `Box<int32>(5)` (M9 self-host checkpoint, generic
                # structs): a constructor call parses the same way any
                # other `f<T>(args)` does, so this is a `GenericCallExpr`
                # too, not a plain `CallExpr` -- previously fell all
                # the way through to "unknown generic function".
                if len(type_args) != len(struct.generics):
                    self.diags.error(WRONG_GENERIC_ARG_COUNT, _span_of(expr),
                                      "'{}' takes {} type argument(s), found {}".format(
                                          name, len(struct.generics), len(type_args)))
                    for arg in expr.args:
                        self._check_expr(arg.value, scope, ctx)
                    return t.ErrorType("bad generic call")
                for g, concrete in zip(struct.generics, type_args):
                    self._check_bound_satisfied(concrete, g.bounds, expr)
                concrete_struct = _specialize_struct(self.program, struct, type_args)
                self._check_struct_ctor_args(concrete_struct, expr, scope, ctx)
                return concrete_struct
            fn = self.program.functions.get(name)
            if isinstance(fn, t.Method):
                if len(type_args) != len(fn.generics):
                    self.diags.error(WRONG_GENERIC_ARG_COUNT, _span_of(expr),
                                      "'{}' takes {} type argument(s), found {}".format(name, len(fn.generics), len(type_args)))
                    for arg in expr.args:
                        self._check_expr(arg.value, scope, ctx)
                    return t.ErrorType("bad generic call")
                for g, concrete in zip(fn.generics, type_args):
                    self._check_bound_satisfied(concrete, g.bounds, expr)
                subst = dict(zip((g.name for g in fn.generics), type_args))
                if len(expr.args) != len(fn.params):
                    self.diags.error(WRONG_ARG_COUNT, _span_of(expr),
                                      "'{}' expects {} argument(s), found {}".format(name, len(fn.params), len(expr.args)))
                    for arg in expr.args:
                        self._check_expr(arg.value, scope, ctx)
                else:
                    for arg, p in zip(expr.args, fn.params):
                        param_ty = _substitute(p.type, subst)
                        arg_ty = self._check_expr(arg.value, scope, ctx, param_ty)
                        if not self._assignable(arg_ty, param_ty):
                            self._type_error(arg.value, param_ty, arg_ty)
                return _substitute(fn.return_type, subst)
        for arg in expr.args:
            self._check_expr(arg.value, scope, ctx)
        self.diags.error(UNKNOWN_NAME, _span_of(expr), "unknown generic function")
        return t.ErrorType("bad generic call")

    def _check_bound_satisfied(self, concrete, bounds, expr):
        struct = concrete if isinstance(concrete, t.Struct) else None
        for bound in bounds:
            if struct is not None and bound in struct.bounds:
                continue
            if struct is not None and all(name in struct.methods for name in bound.methods):
                continue
            self.diags.error(BOUND_NOT_SATISFIED, _span_of(expr),
                              "'{}' does not satisfy the bound '{}'".format(t.display(concrete), bound.qualified_name))

    def _check_field(self, expr, scope, ctx):
        recv = self._check_expr(expr.receiver, scope, ctx)
        base = t.struct_of(recv) or (recv if isinstance(recv, (t.Struct, t.Enum, t.TypeVar)) else None)
        if isinstance(base, t.Struct):
            field = next((f for f in base.fields if f.name == "$" + expr.name), None)
            if field is not None:
                return field.type
            method = base.methods.get(expr.name) or _substituted_struct_method(self.program, base, expr.name)
            if method is not None:
                return t.FunctionPtr(tuple(p.type for p in method.params), method.return_type)
            for bound in base.bounds:
                if expr.name in bound.methods:
                    m = bound.methods[expr.name]
                    return t.FunctionPtr(tuple(p.type for p in m.params), m.return_type)
            self.diags.error(UNKNOWN_FIELD, _span_of(expr),
                              "'{}' has no field or method '{}'".format(base.qualified_name, expr.name))
            return t.ErrorType("unknown field")
        if isinstance(base, t.TypeVar):
            for bound in base.bounds:
                if expr.name in bound.methods:
                    m = bound.methods[expr.name]
                    return t.FunctionPtr(tuple(p.type for p in m.params), m.return_type)
            self.diags.error(UNKNOWN_METHOD, _span_of(expr),
                              "none of '{}'s bounds declare a method '{}'".format(base.name, expr.name))
            return t.ErrorType("unknown method")
        if isinstance(recv, t.Array) and expr.name == "len":
            return t.UINT
        if not isinstance(recv, t.ErrorType):
            self.diags.error(UNKNOWN_FIELD, _span_of(expr), "'{}' has no field '{}'".format(t.display(recv), expr.name))
        return t.ErrorType("unknown field")

    def _field_type(self, base, name, expr):
        base = t.struct_of(base) or base
        if isinstance(base, t.Struct):
            field = next((f for f in base.fields if f.name == "$" + name), None)
            if field is not None:
                return field.type
        self.diags.error(UNKNOWN_FIELD, _span_of(expr), "unknown field '{}'".format(name))
        return t.ErrorType("unknown field")

    def _check_catch(self, expr, scope, ctx):
        inner = self._check_expr(expr.operand, scope, ctx)
        err_ty = inner.err if isinstance(inner, t.ErrorUnion) else t.ErrorType("not an error union")
        if not isinstance(inner, t.ErrorUnion) and not isinstance(inner, t.ErrorType):
            self.diags.error(BAD_TRY_CATCH, _span_of(expr), "'catch' needs a 'T|E' value, found '{}'".format(t.display(inner)))
        catch_scope = scope.child()
        catch_scope.declare(expr.err_name, err_ty, False)
        if expr.block is not None:
            self._check_block(expr.block, catch_scope, ctx)
            return inner.ok if isinstance(inner, t.ErrorUnion) else t.ErrorType("bad catch")
        value_ty = self._check_expr(expr.value, catch_scope, ctx)
        return inner.ok if isinstance(inner, t.ErrorUnion) else value_ty

    def _check_anon_fn(self, expr, scope, ctx):
        inner_scope = scope.child(is_fn_boundary=True)
        for p in expr.params:
            inner_scope.declare(p.name, self._resolve_type(p.type, ctx.generic_scope), False)
        ret = self._resolve_type(expr.return_type, ctx.generic_scope) if expr.return_type else t.VOID
        if expr.expr_body is not None:
            body_ty = self._check_expr(expr.expr_body, inner_scope, ctx)
            ret = ret if expr.return_type else body_ty
        else:
            self._check_block(expr.block_body, inner_scope, ctx)
        param_types = tuple(self._resolve_type(p.type, ctx.generic_scope) for p in expr.params)
        return t.FunctionPtr(param_types, ret)

    def _check_match(self, expr, scope, ctx):
        scrut = self._check_expr(expr.scrutinee, scope, ctx)
        result_ty = None
        has_else = False
        covered = set()
        for arm in expr.arms:
            arm_scope = scope.child()
            if arm.is_else:
                has_else = True
            else:
                self._check_pattern(arm.pattern, scrut, arm_scope, ctx)
                for name in _pattern_variant_names(arm.pattern):
                    covered.add(name)
            if isinstance(arm.body, ast.Block):
                self._check_block(arm.body, arm_scope, ctx)
            else:
                ty = self._check_expr(arm.body, arm_scope, ctx)
                result_ty = ty if result_ty is None else result_ty
        if isinstance(scrut, t.Enum) and not has_else:
            all_names = {v.name for v in scrut.variants}
            missing = all_names - covered
            if missing:
                self.diags.error(NON_EXHAUSTIVE_MATCH, _span_of(expr),
                                  "match is not exhaustive; missing: {}".format(", ".join(sorted(missing))))
        return result_ty if result_ty is not None else t.VOID

    def _check_pattern(self, pattern, scrut_ty, scope, ctx):
        if isinstance(pattern, ast.BindPattern):
            scope.declare(pattern.name, scrut_ty, False)
        elif isinstance(pattern, ast.CtorPattern):
            enum = scrut_ty if isinstance(scrut_ty, t.Enum) else None
            variant_name = pattern.path[-1]
            variant = enum.variant(variant_name) if enum is not None else None
            if enum is not None and variant is None:
                self.diags.error(UNKNOWN_NAME, _span_of(pattern), "'{}' has no variant '{}'".format(enum.qualified_name, variant_name))
            elif variant is not None and len(variant.fields) != len(pattern.args):
                self.diags.error(BAD_PATTERN_ARITY, _span_of(pattern),
                                  "'{}' has {} field(s), pattern gives {}".format(variant_name, len(variant.fields), len(pattern.args)))
            for i, sub in enumerate(pattern.args):
                field_ty = variant.fields[i].type if variant is not None and i < len(variant.fields) else t.ErrorType("?")
                self._check_pattern(sub, field_ty, scope, ctx)
        elif isinstance(pattern, ast.OrPattern):
            for alt in pattern.alternatives:
                self._check_pattern(alt, scrut_ty, scope, ctx)
        elif isinstance(pattern, ast.RangePattern):
            pass
        elif isinstance(pattern, ast.LiteralPattern):
            pass

    def _assignable(self, src, dst):
        if isinstance(src, t.ErrorType) or isinstance(dst, t.ErrorType) or dst is None:
            return True
        if t.is_never(src):
            return True
        if _type_eq(src, dst):
            return True
        if isinstance(dst, t.Optional):
            return t.is_void(src) is False and (isinstance(src, t.Optional) and self._assignable(src.inner, dst.inner) or
                                                  _is_null_literal_type(src) or self._assignable(src, dst.inner))
        if isinstance(dst, t.ErrorUnion):
            return self._assignable(src, dst.ok) or self._assignable(src, dst.err)
        if isinstance(dst, t.Array) and dst.is_slice and isinstance(src, t.Array):
            return _type_eq(src.inner, dst.inner)
        if t.is_signed_integer(src) and t.is_signed_integer(dst):
            return t.INT_WIDTH[src.name] <= t.INT_WIDTH[dst.name]
        if t.is_unsigned_integer(src) and t.is_unsigned_integer(dst):
            return t.INT_WIDTH[src.name] <= t.INT_WIDTH[dst.name]
        if t.is_unsigned_integer(src) and t.is_signed_integer(dst):
            return t.INT_WIDTH[src.name] < t.INT_WIDTH[dst.name]
        if t.is_float(src) and t.is_float(dst):
            return True
        return False

    def _type_error(self, expr, expected, actual):
        self.diags.error(TYPE_MISMATCH, _span_of(expr),
                          "expected '{}', found '{}'".format(t.display(expected), t.display(actual)))


_CONST_BINOPS = {
    "+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b,
    "/": lambda a, b: a // b if isinstance(a, int) and isinstance(b, int) else a / b,
    "%": lambda a, b: a % b,
    "&": lambda a, b: a & b, "|": lambda a, b: a | b, "^": lambda a, b: a ^ b,
    "<<": lambda a, b: a << b, ">>": lambda a, b: a >> b,
    "==": lambda a, b: a == b, "!=": lambda a, b: a != b,
    "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
    "and": lambda a, b: a and b, "or": lambda a, b: a or b,
}

# Prelude functions with a fixed return type regardless of arguments
# (prelude.md §3). `select`, `alloc`, `free`/`assert`/`assume`,
# `panic`/`unreachable`, and the type-preserving arithmetic helpers
# below are handled directly in _check_call instead, since their return
# type depends on their arguments.
_VARIADIC_BUILTINS = {
    "print": t.VOID, "println": t.VOID, "printf": t.VOID, "eprint": t.VOID, "eprintln": t.VOID,
    "is_nan": t.BOOL, "likely": t.BOOL, "unlikely": t.BOOL,
}
_UNARY_SAME_TYPE_BUILTINS = {"sqrt", "floor", "ceil", "abs", "min", "max"}
# M5 (PROGRESS.md): atomics as builtin functions over a `*T` pointer,
# not yet the `$x.fetch_add()` method syntax PLAN's examples use --
# see ir/lower.py's own note on this for why. Checked in _check_call
# via _check_atomic_call rather than through either table above,
# since their argument *count* also varies by name.
_ATOMIC_BUILTINS = {"atomic_load", "atomic_store", "atomic_fetch_add", "atomic_fetch_sub",
                     "atomic_cas", "atomic_fence"}


def _int_literal_fits(value, target):
    if t.is_float(target):
        return True
    if not t.is_integer(target):
        return False
    width = t.INT_WIDTH[target.name]
    if t.is_signed_integer(target):
        lo, hi = -(1 << (width * 8 - 1)), (1 << (width * 8 - 1)) - 1
    else:
        lo, hi = 0, (1 << (width * 8)) - 1
    return lo <= value <= hi


def _infer_const_type(value):
    if isinstance(value, bool):
        return t.BOOL
    if isinstance(value, int):
        return t.INT
    if isinstance(value, float):
        return t.FLOAT
    return t.ErrorType("const")


def _is_null_literal_type(src):
    return isinstance(src, t.Optional) and isinstance(src.inner, t.ErrorType)


def _type_eq(a, b):
    if a is None or b is None:
        return a is b
    return a == b


def _substitute(ty, subst):
    if isinstance(ty, t.TypeVar):
        return subst.get(ty.name, ty)
    if isinstance(ty, t.Pointer):
        return t.Pointer(_substitute(ty.inner, subst), ty.volatile)
    if isinstance(ty, t.Array):
        return t.Array(_substitute(ty.inner, subst), ty.size)
    if isinstance(ty, t.Optional):
        return t.Optional(_substitute(ty.inner, subst))
    if isinstance(ty, t.ErrorUnion):
        return t.ErrorUnion(_substitute(ty.ok, subst), _substitute(ty.err, subst))
    return ty


def _mangle_type_for_name(ty):
    """A deterministic, symbol-safe name component for a concrete type
    argument (M9 self-host checkpoint, generic structs) -- mirrors
    `lower.py`'s own `_mangle_type` (reimplemented here, not imported,
    for the same "no cross-dependency" reason every other mirrored
    helper in this codebase exists)."""
    if isinstance(ty, t.Primitive):
        return ty.name
    if isinstance(ty, t.Pointer):
        return "ptr_" + _mangle_type_for_name(ty.inner)
    if isinstance(ty, (t.Struct, t.Enum)):
        return ty.qualified_name
    return "T"


def _specialize_struct(program, struct, type_args):
    """Returns the concrete `Struct` for `struct<type_args>` (M9 self-
    host checkpoint), building and caching it on `program` the first
    time this exact combination is seen -- every repeated reference to
    `Box<int32>` (a type annotation, a constructor call, a field
    access through it) must return the *same* object, since `Struct`
    is compared and hashed purely by `qualified_name` (module
    docstring) and `layout.py` memoises a struct's own layout onto the
    instance itself (`.layout`). Only `fields` are substituted --
    `bounds`/`is_soa`/`is_packed`/`align_override`/`soa_align` carry
    over unchanged, since none of AXP-core's own generic-struct use
    needs a bound or SoA layout to depend on the type argument itself."""
    key = (struct.qualified_name, tuple(repr(a) for a in type_args))
    cache = program._struct_specializations
    if key in cache:
        return cache[key]
    subst = dict(zip((g.name for g in struct.generics), type_args))
    mangled = struct.qualified_name + "__" + "_".join(_mangle_type_for_name(a) for a in type_args)
    concrete = t.Struct(mangled, struct.ast_node, struct.module)
    concrete.bounds = struct.bounds
    concrete.fields = [t.Field(f.name, _substitute(f.type, subst), f.default, f.attributes)
                        for f in struct.fields]
    concrete.is_soa = struct.is_soa
    concrete.is_packed = struct.is_packed
    concrete.align_override = struct.align_override
    concrete.soa_align = struct.soa_align
    cache[key] = concrete
    program._struct_specialization_origin[mangled] = (struct, type_args)
    return concrete


def _substituted_struct_method(program, struct, method_name):
    """A concrete generic-struct specialization's own method (M9 self-
    host checkpoint, generic struct methods -- checkpoint 25's own
    carry-forward), substituted the same way `_specialize_struct`
    substitutes fields -- `struct.methods` itself is always empty on
    one of these, only its fields are. Returns `None` if `struct` is
    not a specialization at all, or its template has no such method."""
    origin = program._struct_specialization_origin.get(struct.qualified_name)
    if origin is None:
        return None
    template, type_args = origin
    method = template.methods.get(method_name)
    if method is None:
        return None
    subst = dict(zip((g.name for g in template.generics), type_args))
    params = [t.Field(p.name, _substitute(p.type, subst), p.default) for p in method.params]
    sub_method = t.Method(method.name, method.is_static, [], params,
                           _substitute(method.return_type, subst), method.attributes, method.ast_node)
    sub_method.mutates_self = method.mutates_self
    return sub_method


def _pattern_variant_names(pattern):
    if isinstance(pattern, ast.CtorPattern):
        return [pattern.path[-1]]
    if isinstance(pattern, ast.OrPattern):
        names = []
        for alt in pattern.alternatives:
            names.extend(_pattern_variant_names(alt))
        return names
    return []


# ---------------------------------------------------- syntactic helpers --
def _assign_targets_self(target):
    root = target
    while isinstance(root, (ast.FieldExpr, ast.IndexExpr)):
        root = root.receiver
    return isinstance(root, ast.VarRef) and root.name == "$self"


def _walk_stmts(node):
    if isinstance(node, ast.Block):
        for s in node.statements:
            yield from _walk_stmts(s)
        return
    yield node
    if isinstance(node, ast.IfStmt):
        for _, body in node.branches:
            yield from _walk_stmts(body)
        if node.else_block is not None:
            yield from _walk_stmts(node.else_block)
    elif isinstance(node, (ast.WhileStmt, ast.LoopStmt, ast.ForStmt)):
        yield from _walk_stmts(node.body)
    elif isinstance(node, ast.UsingStmt) or isinstance(node, ast.TempStmt):
        yield from _walk_stmts(node.body)
    elif isinstance(node, ast.DeferStmt) and isinstance(node.body, ast.Block):
        yield from _walk_stmts(node.body)


def _writes_self(block):
    for stmt in _walk_stmts(block):
        if isinstance(stmt, ast.AssignStmt) and _assign_targets_self(stmt.target):
            return True
    return False


def _calls_mutating_self_method(block, struct):
    for stmt in _walk_stmts(block):
        for call in _find_calls(stmt):
            if isinstance(call.callee, ast.FieldExpr) and isinstance(call.callee.receiver, ast.VarRef) and \
                    call.callee.receiver.name == "$self":
                method = struct.methods.get(call.callee.name)
                if method is not None and method.mutates_self:
                    return True
    return False


def _find_calls(node):
    if isinstance(node, ast.ExprStmt):
        yield from _find_calls(node.expr)
    elif isinstance(node, ast.LetStmt) or isinstance(node, ast.VarStmt):
        if node.value is not None:
            yield from _find_calls(node.value)
    elif isinstance(node, ast.AssignStmt):
        yield from _find_calls(node.value)
    elif isinstance(node, ast.CallExpr):
        yield node
        for a in node.args:
            yield from _find_calls(a.value)
    elif isinstance(node, ast.FieldExpr):
        yield from _find_calls(node.receiver)
    elif isinstance(node, ast.BinaryExpr):
        yield from _find_calls(node.left)
        yield from _find_calls(node.right)


def _free_var_refs(node, bound):
    """Every `$name` referenced in `node` that is not in `bound`, used to
    check non-capturing anonymous functions (syntax.md §7.2). `$self` is
    exempt deliberately: it is always implicit, never a capture.

    Returns a *sorted* list, not the set `_collect_var_refs` builds
    internally: with Python's hash randomisation, iterating a set of
    strings in diagnostic order is exactly the kind of thing
    docs/spec/determinism.md forbids (a closure over two free variables
    could report either one first, depending on PYTHONHASHSEED)."""
    found = set()
    _collect_var_refs(node, bound, found)
    found.discard("$self")
    return sorted(found)


def _collect_var_refs(node, bound, found):
    if node is None:
        return
    if isinstance(node, ast.VarRef):
        if node.name not in bound:
            found.add(node.name)
        return
    if isinstance(node, ast.Block):
        inner_bound = set(bound)
        for s in node.statements:
            if isinstance(s, (ast.LetStmt, ast.VarStmt)):
                if s.value is not None:
                    _collect_var_refs(s.value, inner_bound, found)
                inner_bound.add(s.name)
            else:
                _collect_var_refs(s, inner_bound, found)
        return
    if isinstance(node, (ast.LetStmt, ast.VarStmt)):
        if node.value is not None:
            _collect_var_refs(node.value, bound, found)
        return
    if isinstance(node, ast.AssignStmt):
        _collect_var_refs(node.target, bound, found)
        _collect_var_refs(node.value, bound, found)
        return
    if isinstance(node, ast.ExprStmt):
        _collect_var_refs(node.expr, bound, found)
        return
    if isinstance(node, ast.ReturnStmt):
        _collect_var_refs(node.value, bound, found)
        return
    if isinstance(node, ast.IfStmt):
        for cond, body in node.branches:
            _collect_var_refs(cond, bound, found)
            _collect_var_refs(body, bound, found)
        _collect_var_refs(node.else_block, bound, found)
        return
    if isinstance(node, (ast.WhileStmt,)):
        _collect_var_refs(node.cond, bound, found)
        _collect_var_refs(node.body, bound, found)
        return
    if isinstance(node, (ast.LoopStmt,)):
        _collect_var_refs(node.body, bound, found)
        return
    if isinstance(node, ast.ForStmt):
        _collect_var_refs(node.iterable, bound, found)
        inner = set(bound)
        inner.add(node.value_name)
        if node.index_name:
            inner.add(node.index_name)
        _collect_var_refs(node.body, inner, found)
        return
    for attr in ("left", "right", "operand", "receiver", "index", "inner", "callee", "value", "target",
                 "scrutinee", "range", "start", "end", "step"):
        if hasattr(node, attr):
            _collect_var_refs(getattr(node, attr), bound, found)
    for attr in ("args", "elements"):
        if hasattr(node, attr):
            for item in getattr(node, attr):
                _collect_var_refs(getattr(item, "value", item), bound, found)


def check_module(module, diags, filename="<module>"):
    """Entry point used by the driver and by tests/sema golden tests."""
    sema = Sema(module, diags, filename)
    return sema.run()
