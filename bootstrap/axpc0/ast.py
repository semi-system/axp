"""AST node definitions (docs/spec/syntax.md §3-§7).

Every node is a plain dataclass with a leading `span: Span` field. There
is no enforced node hierarchy (Python has no sealed unions); "Expr",
"Stmt", "Type" and "Pattern" below are documentation for which concrete
classes may appear in a given field, checked only by `isinstance` where
code actually needs to branch on it.

`dump()` renders a node as deterministic, indented text for golden tests
(tests/parse/*.expected) -- it always skips `span`, so a golden file is
not sensitive to incidental column shifts in an otherwise-unchanged
fixture.
"""

import json
from dataclasses import dataclass, field, fields, is_dataclass
from typing import Optional

from bootstrap.axpc0.diag import Span

# Documentation-only aliases; see the module docstring.
Expr = object
Stmt = object
Item = object
Type = object
Pattern = object


# ---------------------------------------------------------------- module --
@dataclass
class UseItem:
    span: Span
    name: str
    alias: Optional[str] = None


@dataclass
class Use:
    span: Span
    path: list
    alias: Optional[str] = None            # `use a.b.C as D;`
    group: Optional[list] = None           # `use a.b.{x, y as z};` -> list[UseItem]


@dataclass
class Module:
    span: Span
    path: list
    uses: list
    items: list


# ------------------------------------------------------------- attributes --
@dataclass
class AttrArg:
    span: Span
    name: Optional[str]
    value: Expr


@dataclass
class Attribute:
    span: Span
    name: str
    args: list


# ------------------------------------------------------------------ types --
@dataclass
class TypePath:
    span: Span
    segments: list
    type_args: list = field(default_factory=list)


@dataclass
class OptionalType:
    span: Span
    inner: Type


@dataclass
class PointerType:
    span: Span
    inner: Type
    is_volatile: bool = False


@dataclass
class ArrayType:
    """`[N]T` when `size` is set, `[]T` (a slice) when `size` is None."""
    span: Span
    size: Optional[Expr]
    inner: Type


@dataclass
class FunctionType:
    span: Span
    params: list
    return_type: Optional[Type]


@dataclass
class NeverType:
    span: Span


@dataclass
class ErrorUnionType:
    span: Span
    ok: Type
    err: Type


# -------------------------------------------------------------- generics --
@dataclass
class GenericParam:
    span: Span
    name: str
    bounds: list = field(default_factory=list)      # list[TypePath]
    is_const: bool = False
    const_type: Optional[Type] = None


# ------------------------------------------------------------------ items --
@dataclass
class Param:
    span: Span
    name: Optional[str]            # includes leading '$'; None for the '...' marker
    type: Optional[Type]
    default: Optional[Expr] = None
    is_variadic: bool = False


@dataclass
class Block:
    span: Span
    statements: list


@dataclass
class Function:
    span: Span
    attributes: list
    is_private: bool
    is_static: bool
    name: str
    generics: list
    params: list
    return_type: Optional[Type]
    body: Optional[Block]          # None for a ';'-bodied declaration


@dataclass
class Field:
    span: Span
    attributes: list
    name: str                      # includes leading '$'
    type: Type
    default: Optional[Expr] = None


@dataclass
class Struct:
    span: Span
    attributes: list
    is_private: bool
    name: str
    generics: list
    bounds: list                   # list[TypePath]
    fields: list
    methods: list                  # list[Function]


@dataclass
class EnumVariant:
    span: Span
    name: str
    fields: list                   # payload fields, list[Field] (no defaults)
    value: Optional[Expr] = None   # '= value' on an integer enum


@dataclass
class Enum:
    span: Span
    attributes: list
    is_private: bool
    name: str
    generics: list
    repr_type: Optional[Type]
    variants: list


@dataclass
class Interface:
    span: Span
    is_private: bool
    name: str
    generics: list
    methods: list                  # list[Function], every body is None


@dataclass
class ConstDecl:
    span: Span
    is_private: bool
    name: str
    type: Optional[Type]
    value: Expr


@dataclass
class StaticDecl:
    span: Span
    is_private: bool
    name: str                      # includes leading '$'
    type: Type
    value: Optional[Expr] = None


@dataclass
class GlobalAsm:
    span: Span
    code: "StringLit"


# -------------------------------------------------------------- patterns --
@dataclass
class WildcardPattern:
    span: Span


@dataclass
class LiteralPattern:
    span: Span
    value: Expr


@dataclass
class RangePattern:
    span: Span
    start: Expr
    end: Expr
    inclusive: bool


@dataclass
class BindPattern:
    span: Span
    name: str                      # includes leading '$'
    by_ref: bool = False


@dataclass
class NullPattern:
    span: Span


@dataclass
class CtorPattern:
    span: Span
    path: list
    args: list                     # list[Pattern]


@dataclass
class OrPattern:
    span: Span
    alternatives: list             # list[Pattern]


# ----------------------------------------------------------- statements --
@dataclass
class LetStmt:
    span: Span
    name: str
    type: Optional[Type]
    value: Expr


@dataclass
class VarStmt:
    span: Span
    name: str
    type: Optional[Type]
    value: Optional[Expr]


@dataclass
class AssignStmt:
    span: Span
    op: str
    target: Expr
    value: Expr


@dataclass
class ExprStmt:
    span: Span
    expr: Expr


@dataclass
class ReturnStmt:
    span: Span
    is_become: bool
    value: Optional[Expr]


@dataclass
class IfStmt:
    span: Span
    branches: list                 # list[(Expr, Block)]
    else_block: Optional[Block] = None


@dataclass
class WhileStmt:
    span: Span
    label: Optional[str]
    cond: Expr
    body: Block


@dataclass
class LoopStmt:
    span: Span
    label: Optional[str]
    body: Block


@dataclass
class RangeExpr:
    """Only valid in a `for ... in`, a match-pattern range, or after `in`."""
    span: Span
    start: Expr
    end: Expr
    inclusive: bool                # True for 'to', False for 'until'
    step: Optional[Expr] = None


@dataclass
class ForStmt:
    span: Span
    label: Optional[str]
    is_parallel: bool
    index_name: Optional[str]      # the '$i' in 'for $i, $v in ...'
    value_name: str
    iterable: Expr
    body: Block


@dataclass
class BreakStmt:
    span: Span
    label: Optional[str] = None


@dataclass
class ContinueStmt:
    span: Span
    label: Optional[str] = None


@dataclass
class DeferStmt:
    span: Span
    is_err: bool                   # True for 'errdefer'
    body: Stmt                     # a Block or an ExprStmt


@dataclass
class UsingStmt:
    span: Span
    is_temp: bool                  # True for 'using temp $arena { }'
    target: Expr
    body: Block


@dataclass
class TempStmt:
    span: Span
    body: Block


# ---------------------------------------------------------- match + expr --
@dataclass
class MatchArm:
    span: Span
    pattern: Optional[Pattern]     # None for the 'else =>' arm
    is_else: bool
    body: object                  # Expr, or Block


@dataclass
class MatchExpr:
    span: Span
    scrutinee: Expr
    arms: list


@dataclass
class IntLit:
    span: Span
    text: str
    value: int


@dataclass
class FloatLit:
    span: Span
    text: str
    value: float


@dataclass
class CharLit:
    span: Span
    text: str
    value: bytes


@dataclass
class StringLit:
    span: Span
    text: str
    value: bytes


@dataclass
class BoolLit:
    span: Span
    value: bool


@dataclass
class NullLit:
    span: Span


@dataclass
class VarRef:
    span: Span
    name: str                      # includes leading '$'


@dataclass
class PathExpr:
    span: Span
    segments: list


@dataclass
class GroupExpr:
    span: Span
    inner: Expr


@dataclass
class ArrayLit:
    span: Span
    elements: list


@dataclass
class Arg:
    span: Span
    name: Optional[str]
    value: Expr


@dataclass
class CallExpr:
    span: Span
    callee: Expr
    args: list


@dataclass
class GenericCallExpr:
    span: Span
    callee: Expr
    type_args: list
    args: list


@dataclass
class FieldExpr:
    span: Span
    receiver: Expr
    name: str


@dataclass
class OptFieldExpr:
    span: Span
    receiver: Expr
    name: str


@dataclass
class IndexExpr:
    span: Span
    receiver: Expr
    index: Expr


@dataclass
class UnaryExpr:
    span: Span
    op: str                        # '-', '~', '&', '*', 'not'
    operand: Expr


@dataclass
class TryExpr:
    span: Span
    operand: Expr


@dataclass
class CastExpr:
    span: Span
    operand: Expr
    type: Type


@dataclass
class BinaryExpr:
    span: Span
    op: str
    left: Expr
    right: Expr


@dataclass
class IsExpr:
    span: Span
    scrutinee: Expr
    pattern: Pattern


@dataclass
class InExpr:
    span: Span
    value: Expr
    range: RangeExpr


@dataclass
class NullCoalesceExpr:
    span: Span
    left: Expr
    right: Expr


@dataclass
class CatchExpr:
    span: Span
    operand: Expr
    err_name: str
    value: Optional[Expr] = None
    block: Optional[Block] = None


@dataclass
class AnonFn:
    span: Span
    params: list
    return_type: Optional[Type]
    expr_body: Optional[Expr] = None
    block_body: Optional[Block] = None


# ----------------------------------------------------------- inline asm --
@dataclass
class AsmRegOperand:
    span: Span
    name: Optional[str]
    direction: str                  # in / out / lateout / inout / inlateout
    reg: str
    expr: Optional[Expr] = None
    type: Optional[Type] = None


@dataclass
class AsmClobber:
    span: Span
    regs: list


@dataclass
class AsmOptions:
    span: Span
    names: list


@dataclass
class AsmConst:
    span: Span
    value: Expr


@dataclass
class AsmSym:
    span: Span
    path: list


@dataclass
class AsmExpr:
    span: Span
    template: StringLit
    operands: list


# -------------------------------------------------------- error recovery --
@dataclass
class EllipsisPlaceholder:
    """Snippet-mode '...' standing in for elided content (syntax.md §10)."""
    span: Span


@dataclass
class ErrorExpr:
    """Stands in for an expression the parser could not make sense of."""
    span: Span
    note: str = ""


@dataclass
class ErrorStmt:
    span: Span
    note: str = ""


@dataclass
class ErrorType:
    span: Span
    note: str = ""


@dataclass
class ErrorPattern:
    span: Span
    note: str = ""


@dataclass
class ErrorItem:
    span: Span
    note: str = ""


def dump(node, indent=0):
    """Deterministic textual form of an AST node, skipping every `span`."""
    pad = "  " * indent
    if node is None:
        return "null"
    if isinstance(node, bool):
        return "true" if node else "false"
    if isinstance(node, (int, float)):
        return repr(node)
    if isinstance(node, bytes):
        return repr(node)
    if isinstance(node, str):
        return json.dumps(node)
    if isinstance(node, tuple):
        return "(" + ", ".join(dump(item, indent) for item in node) + ")"
    if isinstance(node, list):
        if not node:
            return "[]"
        body = ",\n".join(pad + "  " + dump(item, indent + 1) for item in node)
        return "[\n" + body + "\n" + pad + "]"
    if is_dataclass(node):
        name = type(node).__name__
        parts = []
        for f in fields(node):
            if f.name == "span":
                continue
            parts.append(pad + "  ." + f.name + " = " + dump(getattr(node, f.name), indent + 1))
        if not parts:
            return name + " {}"
        return name + " {\n" + ",\n".join(parts) + "\n" + pad + "}"
    return repr(node)
