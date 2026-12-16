"""Resolved types (docs/spec/types.md).

These are distinct from the *syntax* types in ast.py (TypePath,
PointerType, ...): a syntax type is "whatever the parser wrote down",
still needing name resolution (M2 pass 2, sema.py); a resolved Type
here is the thing name resolution produces, ready for layout (layout.py)
and type checking (sema.py pass 5).

Nominal types (Struct, Enum, Interface) are compared **by identity**,
never structurally: each declaration is turned into exactly one object,
interned in the symbol table, and every reference to it (a field's
type, a parameter's type, ...) points at that same object. This also
sidesteps a real hazard: a self-referential struct (`struct Node {
$next: *Node; }`) would make a structural `__eq__` or `__hash__` recurse
forever. Structural types (pointers, arrays, functions, optionals,
error unions, ...) compare component-wise, which is safe here because
that recursion always bottoms out at a primitive or at a nominal type
(compared by identity, not expanded).
"""

from dataclasses import dataclass, field

# ------------------------------------------------------------ primitives --
PRIMITIVE_NAMES = {
    "int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64",
    "float32", "float64", "bool", "byte", "void", "never",
}
# Aliases resolve to exactly one of the names above (types.md §1; elf.md §6:
# aliases are normalised before mangling, so there is never a second name
# for the same type).
ALIASES = {"int": "int64", "uint": "uint64", "float": "float64", "byte": "uint8"}

INTEGER_NAMES = {"int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64"}
SIGNED_NAMES = {"int8", "int16", "int32", "int64"}
UNSIGNED_NAMES = {"uint8", "uint16", "uint32", "uint64"}
FLOAT_NAMES = {"float32", "float64"}

INT_WIDTH = {"int8": 1, "int16": 2, "int32": 4, "int64": 8,
             "uint8": 1, "uint16": 2, "uint32": 4, "uint64": 8}


@dataclass(frozen=True)
class Primitive:
    name: str  # always a canonical name, never an alias (see normalise())

    def __repr__(self):
        return self.name


def normalise_name(name):
    return ALIASES.get(name, name)


def primitive(name):
    return Primitive(normalise_name(name))


BOOL = primitive("bool")
BYTE = primitive("byte")
VOID = primitive("void")
NEVER = primitive("never")
INT = primitive("int")
UINT = primitive("uint")
FLOAT = primitive("float")


# ------------------------------------------------------------- structural --
@dataclass(frozen=True)
class Pointer:
    inner: object
    volatile: bool = False

    def __repr__(self):
        return "*" + ("volatile " if self.volatile else "") + repr(self.inner)


@dataclass(frozen=True)
class Array:
    inner: object
    size: object  # an int (resolved) or None for a slice `[]T`

    def __repr__(self):
        return "[{}]{}".format("" if self.size is None else self.size, repr(self.inner))

    @property
    def is_slice(self):
        return self.size is None


@dataclass(frozen=True)
class FunctionPtr:
    params: tuple
    return_type: object  # VOID when the syntax type omitted ": T"

    def __repr__(self):
        return "function({}): {}".format(", ".join(repr(p) for p in self.params), repr(self.return_type))


@dataclass(frozen=True)
class Optional:
    inner: object

    def __repr__(self):
        return "?" + repr(self.inner)


@dataclass(frozen=True)
class ErrorUnion:
    ok: object
    err: object

    def __repr__(self):
        return "{}|{}".format(repr(self.ok), repr(self.err))


@dataclass(frozen=True)
class Vec:
    elem: object
    lanes: int

    def __repr__(self):
        return "vec<{}, {}>".format(repr(self.elem), self.lanes)


@dataclass(frozen=True)
class Mask:
    lanes: int

    def __repr__(self):
        return "mask<{}>".format(self.lanes)


@dataclass(frozen=True)
class Atomic:
    inner: object

    def __repr__(self):
        return "atomic<{}>".format(repr(self.inner))


@dataclass(frozen=True)
class TypeVar:
    """An unbound generic parameter, used while checking a generic
    definition's own body against its declared bounds (types.md §8):
    body type-checking works against the bound, not against any one
    instantiation, so monomorphisation is not a prerequisite for it."""
    name: str
    bounds: tuple = ()  # tuple of Interface

    def __repr__(self):
        return self.name


# ------------------------------------------------------------------ error --
@dataclass(frozen=True)
class ErrorType:
    """Stands in for a type Sema could not resolve, so checking can keep
    going after one bad type reference instead of cascading."""
    note: str = ""

    def __repr__(self):
        return "<error>"


# -------------------------------------------------------------- nominal --
class Field:
    __slots__ = ("name", "type", "default", "attributes")

    def __init__(self, name, type_, default=None, attributes=()):
        self.name = name
        self.type = type_
        self.default = default
        self.attributes = attributes

    def __repr__(self):
        return "{}: {}".format(self.name, repr(self.type))


class Method:
    """A resolved method/function signature plus its AST body (still
    unchecked bodies are filled in during pass 5)."""
    __slots__ = ("name", "is_static", "generics", "params", "return_type",
                 "attributes", "ast_node", "mutates_self")

    def __init__(self, name, is_static, generics, params, return_type, attributes, ast_node):
        self.name = name
        self.is_static = is_static
        self.generics = generics
        self.params = params  # list[Field] (reusing Field for name+type+default)
        self.return_type = return_type
        self.attributes = attributes
        self.ast_node = ast_node
        self.mutates_self = False  # filled in by sema.py pass 5

    def __repr__(self):
        return "function {}({}): {}".format(
            self.name, ", ".join(repr(p) for p in self.params), repr(self.return_type))


class Struct:
    """Nominal; compared and hashed by qualified name only (see module
    docstring). `layout` is filled in by pass 3 (layout.py)."""
    __slots__ = ("qualified_name", "generics", "bounds", "fields", "methods",
                 "is_soa", "is_packed", "align_override", "soa_align",
                 "layout", "ast_node", "module")

    def __init__(self, qualified_name, ast_node, module):
        self.qualified_name = qualified_name
        self.generics = []
        self.bounds = []          # list[Interface]
        self.fields = []          # list[Field]
        self.methods = {}         # name -> Method
        self.is_soa = False
        self.is_packed = False
        self.align_override = None
        self.soa_align = 64
        self.layout = None        # layout.StructLayout, set by pass 3
        self.ast_node = ast_node
        self.module = module

    def __repr__(self):
        return self.qualified_name

    def __eq__(self, other):
        return isinstance(other, Struct) and self.qualified_name == other.qualified_name

    def __hash__(self):
        return hash(("Struct", self.qualified_name))


class EnumVariant:
    __slots__ = ("name", "fields", "value", "tag")

    def __init__(self, name, fields, value=None, tag=None):
        self.name = name
        self.fields = fields  # list[Field], no defaults
        self.value = value    # resolved int, for an integer enum
        self.tag = tag         # assigned tag index for a payload enum


class Enum:
    __slots__ = ("qualified_name", "generics", "repr_type", "variants",
                 "layout", "ast_node", "module")

    def __init__(self, qualified_name, ast_node, module):
        self.qualified_name = qualified_name
        self.generics = []
        self.repr_type = None   # a Primitive for an integer enum, else None
        self.variants = []      # list[EnumVariant]
        self.layout = None
        self.ast_node = ast_node
        self.module = module

    def __repr__(self):
        return self.qualified_name

    def __eq__(self, other):
        return isinstance(other, Enum) and self.qualified_name == other.qualified_name

    def __hash__(self):
        return hash(("Enum", self.qualified_name))

    @property
    def is_integer_enum(self):
        return self.repr_type is not None

    def variant(self, name):
        for v in self.variants:
            if v.name == name:
                return v
        return None


class Interface:
    __slots__ = ("qualified_name", "generics", "methods", "ast_node", "module")

    def __init__(self, qualified_name, ast_node, module):
        self.qualified_name = qualified_name
        self.generics = []
        self.methods = {}  # name -> Method (bodies always None)
        self.ast_node = ast_node
        self.module = module

    def __repr__(self):
        return self.qualified_name

    def __eq__(self, other):
        return isinstance(other, Interface) and self.qualified_name == other.qualified_name

    def __hash__(self):
        return hash(("Interface", self.qualified_name))


# ------------------------------------------------------------------ utils --
def is_integer(t):
    return isinstance(t, Primitive) and t.name in INTEGER_NAMES


def is_signed_integer(t):
    return isinstance(t, Primitive) and t.name in SIGNED_NAMES


def is_unsigned_integer(t):
    return isinstance(t, Primitive) and t.name in UNSIGNED_NAMES


def is_float(t):
    return isinstance(t, Primitive) and t.name in FLOAT_NAMES


def is_numeric(t):
    return is_integer(t) or is_float(t)


def is_bool(t):
    return isinstance(t, Primitive) and t.name == "bool"


def is_void(t):
    return isinstance(t, Primitive) and t.name == "void"


def is_never(t):
    return isinstance(t, Primitive) and t.name == "never"


def is_error(t):
    return isinstance(t, ErrorType)


def struct_of(t):
    """The Struct behind `t`, following at most one pointer -- used for
    `.field`/method lookup, which auto-derefs (syntax.md §5.2)."""
    if isinstance(t, Pointer):
        t = t.inner
    return t if isinstance(t, Struct) else None


def pointee(t):
    return t.inner if isinstance(t, Pointer) else None


def display(t):
    # `string`/`zstring` are both Array(byte, None) once resolved (types.md
    # §1); showing that as "string" in diagnostics reads far better than
    # the structurally-correct but user-facing-confusing "[]uint8".
    if isinstance(t, Array) and t.is_slice and t.inner == BYTE:
        return "string"
    return repr(t)
