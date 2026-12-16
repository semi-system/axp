"""`axp fmt`: canonical formatting from an AST.

Implements docs/spec/syntax.md §8: one style, no options. The printer is
a pure function of the AST (comments are not part of the AST at all, so
they play no role here), which makes idempotency follow directly from
being deterministic: formatting once yields canonical text; parsing that
text back and formatting again walks the same kind of AST through the
same printing rules, so it produces the same text. Literal tokens
(numbers, strings, characters) are printed from their original source
spelling (`.text`), which the lexer already normalises on the way in
(see lexer.py's module docstring for the specific normalisations), so
round-tripping a literal never changes its spelling.

Indentation is tracked as mutable state on the `Printer` (`p.indent`),
not as a parameter threaded through every function. A block pushes it on
entry and pops it on exit; everything else, including a one-off string
rendering of a sub-expression that might itself contain a block (a
`catch { }`, an anonymous function body, a `match` arm), reads whatever
`p.indent` currently is. Threading an extra `indent` integer parameter
through dozens of small helpers is exactly the kind of place a stale or
default value quietly slips in -- which is how the first version of
this file mis-indented a `catch { }` block nested inside a `let`.

This printer always fully expands blocks (one statement per line); it
does not yet try to collapse short bodies onto one line or wrap long
lines at the 100-column soft limit from the spec -- both are purely
cosmetic refinements that can be added later without changing what is
semantically correct output.
"""

from bootstrap.axpc0 import ast

INDENT = "    "


class Printer:
    def __init__(self):
        self.lines = [""]
        self.indent = 0

    def write(self, text):
        self.lines[-1] += text

    def newline(self):
        self.lines.append(INDENT * self.indent)

    def text(self):
        return "\n".join(line.rstrip() if line.strip() == "" else line for line in self.lines) + "\n"

    def sub(self):
        """A fresh buffer that starts at this printer's current indent,
        for building a one-off string (e.g. a comma-joined list element)
        that may itself contain an indent-sensitive block."""
        buf = Printer()
        buf.indent = self.indent
        return buf


def format_module(module):
    p = Printer()
    if module.path:
        p.write("module " + ".".join(module.path) + ";")
        p.newline()
        if module.uses or module.items:
            p.newline()
    for i, use in enumerate(module.uses):
        _write_use(p, use)
        p.newline()
        if i == len(module.uses) - 1 and module.items:
            p.newline()
    for i, item in enumerate(module.items):
        _write_item(p, item)
        if i != len(module.items) - 1:
            p.newline()
            p.newline()
    return p.text()


def _write_use(p, use):
    p.write("use " + ".".join(use.path))
    if use.group is not None:
        p.write(".{")
        p.write(", ".join(_use_item_text(item) for item in use.group))
        p.write("}")
    elif use.alias:
        p.write(" as " + use.alias)
    p.write(";")


def _use_item_text(item):
    return item.name + (" as " + item.alias if item.alias else "")


def _write_attrs(p, attrs):
    for attr in attrs:
        p.write("@" + attr.name)
        if attr.args:
            p.write("(")
            p.write(", ".join(_attr_arg_text(p, arg) for arg in attr.args))
            p.write(")")
        p.newline()


def _attr_arg_text(p, arg):
    value = _expr_text(p, arg.value)
    return (arg.name + ": " + value) if arg.name else value


def _write_item(p, item):
    if isinstance(item, ast.Function):
        _write_function(p, item)
    elif isinstance(item, ast.Struct):
        _write_struct(p, item)
    elif isinstance(item, ast.Enum):
        _write_enum(p, item)
    elif isinstance(item, ast.Interface):
        _write_interface(p, item)
    elif isinstance(item, ast.ConstDecl):
        _write_const(p, item)
    elif isinstance(item, ast.StaticDecl):
        _write_static(p, item)
    elif isinstance(item, ast.GlobalAsm):
        p.write('global_asm("{}");'.format(_escape_string_body(item.code.value)))
    else:
        p.write("/* unsupported item: {} */".format(type(item).__name__))


def _generics_text(generics):
    if not generics:
        return ""
    parts = []
    for g in generics:
        if g.is_const:
            parts.append("const {}: {}".format(g.name, _type_text(g.const_type)))
        elif g.bounds:
            parts.append(g.name + ": " + " and ".join(_type_text(b) for b in g.bounds))
        else:
            parts.append(g.name)
    return "<" + ", ".join(parts) + ">"


def _params_text(p, params):
    parts = []
    for param in params:
        if param.is_variadic:
            parts.append("...")
            continue
        text = "{}: {}".format(param.name, _type_text(param.type))
        if param.default is not None:
            text += " = " + _expr_text(p, param.default)
        parts.append(text)
    return ", ".join(parts)


def _write_function(p, fn, keyword="function"):
    _write_attrs(p, fn.attributes)
    if fn.is_private:
        p.write("private ")
    if fn.is_static:
        p.write("static ")
    p.write("{} {}{}({})".format(keyword, fn.name, _generics_text(fn.generics), _params_text(p, fn.params)))
    if fn.return_type is not None:
        p.write(": " + _type_text(fn.return_type))
    if fn.body is None:
        p.write(";")
    else:
        p.write(" ")
        _write_block(p, fn.body)


def _write_struct(p, s):
    _write_attrs(p, s.attributes)
    if s.is_private:
        p.write("private ")
    p.write("struct " + s.name + _generics_text(s.generics))
    if s.bounds:
        p.write(": " + ", ".join(_type_text(b) for b in s.bounds))
    p.write(" {")
    if not s.fields and not s.methods:
        p.write("}")
        return
    p.indent += 1
    p.newline()
    for i, field in enumerate(s.fields):
        _write_attrs(p, field.attributes)
        p.write("{}: {}".format(field.name, _type_text(field.type)))
        if field.default is not None:
            p.write(" = " + _expr_text(p, field.default))
        p.write(";")
        if i != len(s.fields) - 1 or s.methods:
            p.newline()
    for i, method in enumerate(s.methods):
        if i == 0 and s.fields:
            p.newline()
        _write_function(p, method)
        if i != len(s.methods) - 1:
            p.newline()
            p.newline()
    p.indent -= 1
    p.newline()
    p.write("}")


def _write_enum(p, e):
    _write_attrs(p, e.attributes)
    if e.is_private:
        p.write("private ")
    p.write("enum " + e.name + _generics_text(e.generics))
    if e.repr_type is not None:
        p.write(": " + _type_text(e.repr_type))
    p.write(" {")
    if not e.variants:
        p.write("}")
        return
    p.indent += 1
    p.newline()
    for i, variant in enumerate(e.variants):
        p.write(variant.name)
        if variant.fields:
            p.write("(" + ", ".join(
                "{}: {}".format(f.name, _type_text(f.type)) for f in variant.fields) + ")")
        if variant.value is not None:
            p.write(" = " + _expr_text(p, variant.value))
        if i != len(e.variants) - 1:
            p.write(",")
            p.newline()
    p.indent -= 1
    p.newline()
    p.write("}")


def _write_interface(p, iface):
    if iface.is_private:
        p.write("private ")
    p.write("interface " + iface.name + _generics_text(iface.generics) + " {")
    if not iface.methods:
        p.write("}")
        return
    p.indent += 1
    p.newline()
    for i, method in enumerate(iface.methods):
        sig = "{}function {}{}({})".format(
            "static " if method.is_static else "", method.name,
            _generics_text(method.generics), _params_text(p, method.params))
        if method.return_type is not None:
            sig += ": " + _type_text(method.return_type)
        p.write(sig + ";")
        if i != len(iface.methods) - 1:
            p.newline()
    p.indent -= 1
    p.newline()
    p.write("}")


def _write_const(p, decl):
    if decl.is_private:
        p.write("private ")
    p.write("const " + decl.name)
    if decl.type is not None:
        p.write(": " + _type_text(decl.type))
    p.write(" = " + _expr_text(p, decl.value) + ";")


def _write_static(p, decl):
    if decl.is_private:
        p.write("private ")
    p.write("static {}: {}".format(decl.name, _type_text(decl.type)))
    if decl.value is not None:
        p.write(" = " + _expr_text(p, decl.value))
    p.write(";")


# ----------------------------------------------------------------- types --
# Types never contain a block (a loop, a match arm, a catch body, ...), so
# unlike expressions they need no indent context at all.
def _type_text(t):
    if isinstance(t, ast.TypePath):
        text = ".".join(t.segments)
        if t.type_args:
            text += "<" + ", ".join(_type_arg_text(a) for a in t.type_args) + ">"
        return text
    if isinstance(t, ast.OptionalType):
        return "?" + _type_text(t.inner)
    if isinstance(t, ast.PointerType):
        return "*" + ("volatile " if t.is_volatile else "") + _type_text(t.inner)
    if isinstance(t, ast.ArrayType):
        size = _type_level_expr_text(t.size) if t.size is not None else ""
        return "[{}]{}".format(size, _type_text(t.inner))
    if isinstance(t, ast.FunctionType):
        ret = (": " + _type_text(t.return_type)) if t.return_type is not None else ""
        return "function({}){}".format(", ".join(_type_text(p) for p in t.params), ret)
    if isinstance(t, ast.NeverType):
        return "never"
    if isinstance(t, ast.ErrorUnionType):
        return "{}|{}".format(_type_text(t.ok), _type_text(t.err))
    return "/* type: {} */".format(type(t).__name__)


def _type_arg_text(arg):
    if isinstance(arg, (ast.TypePath, ast.OptionalType, ast.PointerType, ast.ArrayType,
                         ast.FunctionType, ast.NeverType, ast.ErrorUnionType)):
        return _type_text(arg)
    return _type_level_expr_text(arg)


def _type_level_expr_text(e):
    """An expression in a type position: an array size or a const-generic
    argument (e.g. the `8` in `vec<float32, 8>`). Always a compile-time
    constant in practice (an integer literal or a path), never a block,
    so it needs no real indent context; this stays separate from
    `_expr_text` (which does carry one) so that stays true by construction."""
    buf = Printer()
    _write_expr(buf, e)
    return buf.text().rstrip("\n")


# ------------------------------------------------------------- statements --
def _write_block(p, block):
    p.write("{")
    if not block.statements:
        p.write("}")
        return
    p.indent += 1
    p.newline()
    for i, stmt in enumerate(block.statements):
        _write_stmt(p, stmt)
        if i != len(block.statements) - 1:
            p.newline()
    p.indent -= 1
    p.newline()
    p.write("}")


def _write_stmt(p, stmt):
    if isinstance(stmt, ast.LetStmt):
        p.write("let " + stmt.name)
        if stmt.type is not None:
            p.write(": " + _type_text(stmt.type))
        p.write(" = " + _expr_text(p, stmt.value) + ";")
    elif isinstance(stmt, ast.VarStmt):
        p.write("var " + stmt.name)
        if stmt.type is not None:
            p.write(": " + _type_text(stmt.type))
        if stmt.value is not None:
            p.write(" = " + _expr_text(p, stmt.value))
        p.write(";")
    elif isinstance(stmt, ast.AssignStmt):
        p.write("{} {} {};".format(_expr_text(p, stmt.target), stmt.op, _expr_text(p, stmt.value)))
    elif isinstance(stmt, ast.ExprStmt):
        if isinstance(stmt.expr, ast.MatchExpr):
            _write_match(p, stmt.expr)
        elif isinstance(stmt.expr, ast.EllipsisPlaceholder):
            p.write("...")
        else:
            p.write(_expr_text(p, stmt.expr) + ";")
    elif isinstance(stmt, ast.ReturnStmt):
        p.write("return")
        if stmt.is_become:
            p.write(" become")
        if stmt.value is not None:
            p.write(" " + _expr_text(p, stmt.value))
        p.write(";")
    elif isinstance(stmt, ast.IfStmt):
        _write_if(p, stmt)
    elif isinstance(stmt, ast.WhileStmt):
        if stmt.label:
            p.write(stmt.label + ": ")
        p.write("while " + _expr_text(p, stmt.cond) + " ")
        _write_block(p, stmt.body)
    elif isinstance(stmt, ast.LoopStmt):
        if stmt.label:
            p.write(stmt.label + ": ")
        p.write("loop ")
        _write_block(p, stmt.body)
    elif isinstance(stmt, ast.ForStmt):
        _write_for(p, stmt)
    elif isinstance(stmt, ast.BreakStmt):
        p.write("break" + (" " + stmt.label if stmt.label else "") + ";")
    elif isinstance(stmt, ast.ContinueStmt):
        p.write("continue" + (" " + stmt.label if stmt.label else "") + ";")
    elif isinstance(stmt, ast.DeferStmt):
        p.write("errdefer " if stmt.is_err else "defer ")
        if isinstance(stmt.body, ast.Block):
            _write_block(p, stmt.body)
        else:
            p.write(_expr_text(p, stmt.body.expr) + ";")
    elif isinstance(stmt, ast.UsingStmt):
        p.write("using " + ("temp " if stmt.is_temp else "") + _expr_text(p, stmt.target) + " ")
        _write_block(p, stmt.body)
    elif isinstance(stmt, ast.TempStmt):
        p.write("temp ")
        _write_block(p, stmt.body)
    elif isinstance(stmt, ast.Block):
        _write_block(p, stmt)
    else:
        p.write("/* stmt: {} */".format(type(stmt).__name__))


def _write_if(p, stmt):
    for i, (cond, body) in enumerate(stmt.branches):
        if i == 0:
            p.write("if " + _expr_text(p, cond) + " ")
        else:
            p.write(" else if " + _expr_text(p, cond) + " ")
        _write_block(p, body)
    if stmt.else_block is not None:
        p.write(" else ")
        _write_block(p, stmt.else_block)


def _write_for(p, stmt):
    if stmt.label:
        p.write(stmt.label + ": ")
    if stmt.is_parallel:
        p.write("parallel ")
    p.write("for ")
    if stmt.index_name:
        p.write(stmt.index_name + ", ")
    p.write(stmt.value_name + " in " + _expr_text(p, stmt.iterable) + " ")
    _write_block(p, stmt.body)


# ------------------------------------------------------------- expressions --
def _expr_text(p, e):
    """Render `e` as a string at `p`'s current indent (see the module
    docstring for why this reads `p.indent` instead of taking one)."""
    buf = p.sub()
    _write_expr(buf, e)
    return buf.text().rstrip("\n")


def _write_expr(p, e):
    if isinstance(e, (ast.IntLit, ast.FloatLit, ast.CharLit, ast.StringLit)):
        p.write(e.text)
    elif isinstance(e, ast.BoolLit):
        p.write("true" if e.value else "false")
    elif isinstance(e, ast.NullLit):
        p.write("null")
    elif isinstance(e, ast.VarRef):
        p.write(e.name)
    elif isinstance(e, ast.PathExpr):
        p.write(".".join(e.segments))
    elif isinstance(e, ast.GroupExpr):
        p.write("(" + _expr_text(p, e.inner) + ")")
    elif isinstance(e, ast.ArrayLit):
        p.write("[" + ", ".join(_expr_text(p, x) for x in e.elements) + "]")
    elif isinstance(e, ast.CallExpr):
        p.write(_expr_text(p, e.callee) + "(" + _args_text(p, e.args) + ")")
    elif isinstance(e, ast.GenericCallExpr):
        type_args = ", ".join(_type_arg_text(a) for a in e.type_args)
        p.write("{}<{}>({})".format(_expr_text(p, e.callee), type_args, _args_text(p, e.args)))
    elif isinstance(e, ast.FieldExpr):
        p.write(_expr_text(p, e.receiver) + "." + e.name)
    elif isinstance(e, ast.OptFieldExpr):
        p.write(_expr_text(p, e.receiver) + "?." + e.name)
    elif isinstance(e, ast.IndexExpr):
        p.write(_expr_text(p, e.receiver) + "[" + _expr_text(p, e.index) + "]")
    elif isinstance(e, ast.UnaryExpr):
        p.write(("not " if e.op == "not" else e.op) + _expr_text(p, e.operand))
    elif isinstance(e, ast.TryExpr):
        p.write("try " + _expr_text(p, e.operand))
    elif isinstance(e, ast.CastExpr):
        p.write(_expr_text(p, e.operand) + " as " + _type_text(e.type))
    elif isinstance(e, ast.BinaryExpr):
        p.write(_expr_text(p, e.left) + " " + e.op + " " + _expr_text(p, e.right))
    elif isinstance(e, ast.IsExpr):
        p.write(_expr_text(p, e.scrutinee) + " is " + _pattern_text(p, e.pattern))
    elif isinstance(e, ast.InExpr):
        p.write(_expr_text(p, e.value) + " in " + _expr_text(p, e.range))
    elif isinstance(e, ast.RangeExpr):
        p.write(_expr_text(p, e.start) + (" to " if e.inclusive else " until ") + _expr_text(p, e.end))
        if e.step is not None:
            p.write(" step " + _expr_text(p, e.step))
    elif isinstance(e, ast.NullCoalesceExpr):
        p.write(_expr_text(p, e.left) + " ?? " + _expr_text(p, e.right))
    elif isinstance(e, ast.CatchExpr):
        p.write(_expr_text(p, e.operand) + " catch " + e.err_name)
        if e.block is not None:
            p.write(" ")
            _write_block(p, e.block)
        else:
            p.write(" => " + _expr_text(p, e.value))
    elif isinstance(e, ast.AnonFn):
        p.write("function(" + _params_text(p, e.params) + ")")
        if e.return_type is not None:
            p.write(": " + _type_text(e.return_type))
        if e.expr_body is not None:
            p.write(" => " + _expr_text(p, e.expr_body))
        else:
            p.write(" ")
            _write_block(p, e.block_body)
    elif isinstance(e, ast.MatchExpr):
        _write_match(p, e)
    elif isinstance(e, ast.AsmExpr):
        _write_asm(p, e)
    elif isinstance(e, ast.EllipsisPlaceholder):
        p.write("...")
    elif isinstance(e, ast.ErrorExpr):
        p.write("/* error */")
    else:
        p.write("/* expr: {} */".format(type(e).__name__))


def _args_text(p, args):
    parts = []
    for a in args:
        parts.append((a.name + ": " if a.name else "") + _expr_text(p, a.value))
    return ", ".join(parts)


def _write_match(p, m):
    p.write("match " + _expr_text(p, m.scrutinee) + " {")
    if not m.arms:
        p.write("}")
        return
    p.indent += 1
    p.newline()
    for i, arm in enumerate(m.arms):
        if arm.is_else:
            p.write("else => ")
        else:
            p.write(_pattern_text(p, arm.pattern) + " => ")
        if isinstance(arm.body, ast.Block):
            _write_block(p, arm.body)
        else:
            p.write(_expr_text(p, arm.body))
        if i != len(m.arms) - 1:
            p.write(",")
            p.newline()
    p.indent -= 1
    p.newline()
    p.write("}")


def _pattern_text(p, pat):
    if isinstance(pat, ast.WildcardPattern):
        return "_"
    if isinstance(pat, ast.NullPattern):
        return "null"
    if isinstance(pat, ast.LiteralPattern):
        return _expr_text(p, pat.value)
    if isinstance(pat, ast.RangePattern):
        return _expr_text(p, pat.start) + (" to " if pat.inclusive else " until ") + _expr_text(p, pat.end)
    if isinstance(pat, ast.BindPattern):
        return ("&" if pat.by_ref else "") + pat.name
    if isinstance(pat, ast.CtorPattern):
        text = ".".join(pat.path)
        if pat.args:
            text += "(" + ", ".join(_pattern_text(p, a) for a in pat.args) + ")"
        return text
    if isinstance(pat, ast.OrPattern):
        return " | ".join(_pattern_text(p, a) for a in pat.alternatives)
    if isinstance(pat, ast.ErrorPattern):
        return "/* error pattern */"
    return "/* pattern: {} */".format(type(pat).__name__)


def _write_asm(p, a):
    p.write("asm(" + a.template.text)
    for operand in a.operands:
        p.write(", " + _asm_operand_text(p, operand))
    p.write(")")


def _asm_operand_text(p, op):
    if isinstance(op, ast.AsmClobber):
        return "clobber(" + ", ".join('"{}"'.format(r) for r in op.regs) + ")"
    if isinstance(op, ast.AsmOptions):
        return "options(" + ", ".join(op.names) + ")"
    if isinstance(op, ast.AsmConst):
        return "const " + _expr_text(p, op.value)
    if isinstance(op, ast.AsmSym):
        return "sym " + ".".join(op.path)
    if isinstance(op, ast.AsmRegOperand):
        prefix = (op.name + ": ") if op.name else ""
        reg = op.reg if _looks_like_reg_class(op.reg) else '"{}"'.format(op.reg)
        value = _expr_text(p, op.expr) if op.expr is not None else _type_text(op.type)
        return "{}{}({}) {}".format(prefix, op.direction, reg, value)
    return "/* asm operand */"


def _looks_like_reg_class(name):
    return name in ("reg", "reg32", "reg8", "xmm", "ymm", "zmm", "kreg")


def _escape_string_body(data):
    return data.decode("latin-1").replace("\\", "\\\\").replace('"', '\\"')


def format_source(text, filename, diags, snippet_mode=False):
    """Parse `text` and format it; callers check `diags` for parse errors."""
    from bootstrap.axpc0.parser import parse
    module = parse(text, filename, diags, snippet_mode=snippet_mode)
    return format_module(module)
