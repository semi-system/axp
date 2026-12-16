"""Layout: size, alignment and offsets (docs/spec/layout.md).

A frontend-independent module, as the spec requires: every function
here takes resolved types (types.py) and returns plain numbers, with no
dependency on the parser or the AST. `tests/layout/*` golden-tests this
module directly.

Struct and enum layouts are memoised onto the type object itself
(`.layout`) the first time they are needed, with a "currently being
laid out" stack to turn a containment cycle *by value* into a clean
diagnostic instead of infinite recursion; a cycle through a pointer is
fine; the recursion never follows one (a pointer is always 8 bytes,
regardless of what it points to), so only countable by-value cycles can
ever call back into an in-progress layout.
"""

from bootstrap.axpc0 import types as t

CONTAINMENT_CYCLE = "E0300"

PTR_SIZE = 8
PTR_ALIGN = 8


class StructLayout:
    __slots__ = ("size", "align", "offsets")

    def __init__(self, size, align, offsets):
        self.size = size
        self.align = align
        self.offsets = offsets  # dict name -> int


class EnumLayout:
    __slots__ = ("size", "align", "tag_type", "tag_size", "payload_offset", "payload_size",
                 "variant_offsets")

    def __init__(self, size, align, tag_type, tag_size, payload_offset, payload_size, variant_offsets):
        self.size = size
        self.align = align
        self.tag_type = tag_type
        self.tag_size = tag_size
        self.payload_offset = payload_offset
        self.payload_size = payload_size
        self.variant_offsets = variant_offsets  # variant name -> {field name -> int, relative to payload_offset}


class SoaLayout:
    __slots__ = ("column_offset", "column_stride", "total_size", "align")

    def __init__(self, column_offset, column_stride, total_size, align):
        self.column_offset = column_offset  # field name -> base byte offset within one block
        self.column_stride = column_stride  # field name -> bytes per element's column entry
        self.total_size = total_size        # size of one allocation block for N elements (a function of N)
        self.align = align


def align_up(offset, align):
    if align <= 1:
        return offset
    return (offset + align - 1) // align * align


def _struct_layout(s, diags, span, in_progress):
    if s.layout is not None:
        return s.layout
    if s in in_progress:
        diags.error(CONTAINMENT_CYCLE, span,
                    "'{}' contains itself by value (through {})".format(
                        s.qualified_name, " -> ".join(x.qualified_name for x in in_progress)))
        s.layout = StructLayout(0, 1, {})
        return s.layout
    in_progress = in_progress + (s,)
    offset = 0
    align = 1
    offsets = {}
    field_align = 1 if s.is_packed else None
    for f in s.fields:
        a = field_align if field_align is not None else align_of(f.type, diags, span, in_progress)
        offset = align_up(offset, a)
        offsets[f.name] = offset
        offset += size_of(f.type, diags, span, in_progress)
        align = max(align, a)
    if s.align_override is not None:
        align = max(align, s.align_override)
    size = align_up(offset, align) if align > 1 else offset
    s.layout = StructLayout(size, align, offsets)
    return s.layout


def _smallest_tag_type(variant_count):
    if variant_count <= 256:
        return t.primitive("uint8")
    if variant_count <= 65536:
        return t.primitive("uint16")
    return t.primitive("uint32")


def _enum_layout(e, diags, span, in_progress):
    if e.layout is not None:
        return e.layout
    if e.is_integer_enum:
        size = t.INT_WIDTH[e.repr_type.name]
        e.layout = EnumLayout(size, size, e.repr_type, size, 0, 0, {})
        return e.layout
    if e in in_progress:
        diags.error(CONTAINMENT_CYCLE, span, "'{}' contains itself by value".format(e.qualified_name))
        e.layout = EnumLayout(0, 1, t.primitive("uint8"), 1, 0, 0, {})
        return e.layout
    in_progress = in_progress + (e,)
    tag_type = _smallest_tag_type(max(len(e.variants), 1))
    tag_size = t.INT_WIDTH[tag_type.name]
    palign = 1
    psize = 0
    variant_offsets = {}
    for variant in e.variants:
        voffset = 0
        valign = 1
        voffsets = {}
        for f in variant.fields:
            a = align_of(f.type, diags, span, in_progress)
            voffset = align_up(voffset, a)
            voffsets[f.name] = voffset
            voffset += size_of(f.type, diags, span, in_progress)
            valign = max(valign, a)
        vsize = align_up(voffset, valign) if valign > 1 else voffset
        variant_offsets[variant.name] = voffsets
        palign = max(palign, valign)
        psize = max(psize, vsize)
    payload_offset = align_up(tag_size, palign) if palign > 1 else tag_size
    align = max(tag_size, palign)
    size = align_up(payload_offset + psize, align) if align > 1 else payload_offset + psize
    e.layout = EnumLayout(size, align, tag_type, tag_size, payload_offset, psize, variant_offsets)
    return e.layout


def align_of(ty, diags=None, span=None, in_progress=()):
    if isinstance(ty, t.Primitive):
        if ty.name in t.INT_WIDTH:
            return t.INT_WIDTH[ty.name]
        if ty.name == "float32":
            return 4
        if ty.name == "float64":
            return 8
        if ty.name == "bool":
            return 1
        return 1  # void/never: no storage, but must not be zero for align_up
    if isinstance(ty, t.Pointer):
        return PTR_ALIGN
    if isinstance(ty, t.FunctionPtr):
        return PTR_ALIGN
    if isinstance(ty, t.Array):
        if ty.is_slice:
            return PTR_ALIGN  # {ptr, len}: align of the wider field
        return align_of(ty.inner, diags, span, in_progress)
    if isinstance(ty, t.Optional):
        if isinstance(ty.inner, (t.Pointer, t.FunctionPtr)):
            return PTR_ALIGN
        return _optional_layout(ty, diags, span, in_progress).align
    if isinstance(ty, t.ErrorUnion):
        return _error_union_layout(ty, diags, span, in_progress).align
    if isinstance(ty, t.Struct):
        return _struct_layout(ty, diags, span, in_progress).align
    if isinstance(ty, t.Enum):
        return _enum_layout(ty, diags, span, in_progress).align
    if isinstance(ty, t.Vec):
        n = size_of(ty.elem, diags, span, in_progress) * ty.lanes
        return min(64, max(1, n))
    if isinstance(ty, t.Mask):
        return 8
    if isinstance(ty, t.Atomic):
        return size_of(ty.inner, diags, span, in_progress)
    return 1


def size_of(ty, diags=None, span=None, in_progress=()):
    if isinstance(ty, t.Primitive):
        if ty.name in t.INT_WIDTH:
            return t.INT_WIDTH[ty.name]
        if ty.name == "float32":
            return 4
        if ty.name == "float64":
            return 8
        if ty.name == "bool":
            return 1
        return 0  # void/never
    if isinstance(ty, t.Pointer):
        return PTR_SIZE
    if isinstance(ty, t.FunctionPtr):
        return PTR_SIZE
    if isinstance(ty, t.Array):
        if ty.is_slice:
            return 16  # {ptr: *T, len: uint}
        size = ty.size if isinstance(ty.size, int) else 0
        return size * size_of(ty.inner, diags, span, in_progress)
    if isinstance(ty, t.Optional):
        if isinstance(ty.inner, (t.Pointer, t.FunctionPtr)):
            return PTR_SIZE
        return _optional_layout(ty, diags, span, in_progress).size
    if isinstance(ty, t.ErrorUnion):
        return _error_union_layout(ty, diags, span, in_progress).size
    if isinstance(ty, t.Struct):
        return _struct_layout(ty, diags, span, in_progress).size
    if isinstance(ty, t.Enum):
        return _enum_layout(ty, diags, span, in_progress).size
    if isinstance(ty, t.Vec):
        return size_of(ty.elem, diags, span, in_progress) * ty.lanes
    if isinstance(ty, t.Mask):
        return max(1, (ty.lanes + 7) // 8)
    if isinstance(ty, t.Atomic):
        return size_of(ty.inner, diags, span, in_progress)
    return 0


def _optional_layout(ty, diags, span, in_progress):
    """?T for a T with no null niche: {value: T, present: bool} (§2 rules)."""
    inner_align = align_of(ty.inner, diags, span, in_progress)
    inner_size = size_of(ty.inner, diags, span, in_progress)
    present_offset = align_up(inner_size, 1)
    align = max(inner_align, 1)
    size = align_up(present_offset + 1, align) if align > 1 else present_offset + 1
    return StructLayout(size, align, {"value": 0, "present": present_offset})


def _error_union_layout(ty, diags, span, in_progress):
    """T|E: { union { ok: T, err: E }, is_err: bool } (§6)."""
    ok_align = align_of(ty.ok, diags, span, in_progress)
    err_align = align_of(ty.err, diags, span, in_progress)
    ok_size = size_of(ty.ok, diags, span, in_progress)
    err_size = size_of(ty.err, diags, span, in_progress)
    union_align = max(ok_align, err_align, 1)
    union_size = max(ok_size, err_size)
    is_err_offset = union_size
    align = union_align
    size = align_up(is_err_offset + 1, align) if align > 1 else is_err_offset + 1
    return StructLayout(size, align, {"ok": 0, "err": 0, "is_err": is_err_offset})


def offset_of(s, field_name, diags=None, span=None):
    layout = _struct_layout(s, diags, span, ())
    return layout.offsets.get(field_name)


def ensure_struct_layout(s, diags, span):
    return _struct_layout(s, diags, span, ())


def ensure_enum_layout(e, diags, span):
    return _enum_layout(e, diags, span, ())


def soa_layout(s, n, diags=None, span=None, align_override=None):
    """Column layout for `[n]S` / an `alloc_slice<S>(n)` block where `S`
    is `@soa` (§5). `n` may be None to get only `column_offset` (relative
    byte order of columns within one row-equivalent unit is not meaningful
    for SoA; callers needing per-element addresses use column_stride and
    the field's own size instead)."""
    boundary = align_override if align_override is not None else s.soa_align
    offset = 0
    column_offset = {}
    column_stride = {}
    align = boundary
    for f in s.fields:
        fsize = size_of(f.type, diags, span, ())
        falign = align_of(f.type, diags, span, ())
        col_align = max(falign, boundary)
        offset = align_up(offset, col_align)
        column_offset[f.name] = offset
        column_stride[f.name] = fsize
        if n is not None:
            span_bytes = fsize * n
            offset += align_up(span_bytes, boundary)
    total_size = offset if n is not None else None
    return SoaLayout(column_offset, column_stride, total_size, boundary)
