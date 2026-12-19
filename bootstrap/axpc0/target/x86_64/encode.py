"""x86-64 instruction encoder (PLAN §4.3, M4: base + SSE2 + VEX; EVEX
waits for M8). Byte-exact, data-driven where that keeps things
readable, and deliberately narrow: it only encodes the specific
instruction forms `codegen.py`'s naive tier actually emits, plus a
small SSE2/VEX sample proven correct against `objdump` by
`tests/encode/` -- M4's own gate is that encoding, not full codegen
for floats/vectors (that lands with ISel in M5, SIMD in M8).

Every function here takes already-concrete operands (register
numbers, a resolved displacement, an immediate, or -- for the few
forms whose last 4 bytes are a RIP-relative/branch displacement not
yet known -- a placeholder `0`) and returns `bytes`. Forms that need a
later-patched displacement also return the byte offset of that
field *within the returned bytes*, always its last 4 bytes (every
such form here ends with the disp32, never followed by an immediate),
which is what `codegen.py`'s two-pass assembler patches once real
addresses are known.
"""

import struct

from bootstrap.axpc0.target.x86_64 import regs as R

# ----------------------------------------------------------- prefixes --
def rex(w=0, r=0, x=0, b=0, force=False):
    byte = 0x40 | (w << 3) | (r << 2) | (x << 1) | b
    if byte != 0x40 or force:
        return bytes([byte])
    return b""


def _modrm(mod, reg, rm):
    return bytes([(mod << 6) | ((reg & 7) << 3) | (rm & 7)])


def _reg_ext(reg):
    return 1 if reg >= 8 else 0


# --------------------------------------------------------- operands --
class Reg:
    __slots__ = ("num",)

    def __init__(self, num):
        self.num = num


class Mem:
    """`[base + disp]`, `base` a GP register number."""
    __slots__ = ("base", "disp")

    def __init__(self, base, disp):
        self.base = base
        self.disp = disp


class RipMem:
    """`[rip + disp32]`; `disp` is a placeholder (0) until patched."""
    __slots__ = ("disp",)

    def __init__(self, disp=0):
        self.disp = disp


def _disp_bytes(disp):
    if -128 <= disp <= 127:
        return 1, struct.pack("<b", disp)
    return 2, struct.pack("<i", disp)  # mod field 2 = disp32


def _encode_modrm_sib(reg_field, rm):
    """Returns `(prefix_ext_bits_for_rex, modrm+sib+disp bytes, disp32_patch_offset_or_None)`.
    `reg_field` is the raw 3-bit reg (caller already masked); the REX.R
    bit for it is handled by the caller, since it also needs REX.B/X
    folded in alongside whatever else the instruction's REX carries."""
    if isinstance(rm, Reg):
        return _modrm(0b11, reg_field, rm.num), None
    if isinstance(rm, RipMem):
        out = _modrm(0b00, reg_field, 0b101) + struct.pack("<i", rm.disp)
        return out, 1  # disp32 starts right after the 1-byte ModRM
    if isinstance(rm, Mem):
        base = rm.base & 7
        needs_sib = base == R.RSP % 8 and (rm.base in (R.RSP, R.R12))
        if rm.disp == 0 and base != R.RBP % 8:
            mod = 0b00
            disp_bytes = b""
        else:
            mod_tag, disp_bytes = _disp_bytes(rm.disp)
            mod = 0b01 if mod_tag == 1 else 0b10
        if needs_sib:
            out = _modrm(mod, reg_field, 0b100) + bytes([0x24]) + disp_bytes
        else:
            out = _modrm(mod, reg_field, base) + disp_bytes
        return out, None
    raise TypeError("unsupported operand: {!r}".format(rm))


def _rm_ext_bits(rm):
    """`(REX.B bit, REX.X bit)`. REX.X only ever extends a SIB *index*
    register, and nothing this encoder emits ever uses a scaled index
    (every `Mem` is a plain `[base+disp]`), so X is always 0 here --
    it has nothing to do with whether `base` happens to need a SIB
    byte at all (that's `rsp`/`r12` forcing one, handled separately in
    `_encode_modrm_sib`)."""
    if isinstance(rm, Reg):
        return _reg_ext(rm.num), 0
    if isinstance(rm, Mem):
        return _reg_ext(rm.base), 0
    return 0, 0  # RipMem: no base/index register to extend


# --------------------------------------------------------------- mov --
def mov_imm64(dst, value):
    """`mov r64, imm64` (B8+rd, REX.W, 8-byte immediate) -- always the
    full 8-byte-immediate form, even for small constants, so the
    encoder never has to reason about sign-extension ambiguity
    between the `C7 /0 id` and `B8+r io` forms."""
    value &= (1 << 64) - 1
    return rex(w=1, b=_reg_ext(dst), force=True) + bytes([0xB8 + (dst & 7)]) + struct.pack("<Q", value)


def mov_rr(width, dst, src):
    """`mov dst, src` (register to register), at `width` bytes."""
    return _mov_r_rm(width, dst, Reg(src))


def mov_load(width, dst, rm, signed=False):
    """`dst(64-bit reg) <- [rm]`, sign/zero-extended from `width` bytes."""
    if width == 8:
        return _mov_r_rm(8, dst, rm)
    if width == 4:
        if signed:
            return _movsxd(dst, rm)
        return _mov_r_rm(4, dst, rm)  # a 32-bit load auto zero-extends into the 64-bit reg
    if width in (1, 2):
        op = {1: (0xBE if signed else 0xB6), 2: (0xBF if signed else 0xB7)}[width]
        return _two_byte(op, 8, dst, rm, src_width=width)
    raise ValueError(width)


def _movsxd(dst, rm):
    """`movsxd r64, r/m32` -- a *one*-byte opcode (0x63), not a `0F`
    two-byte one; it does not go through `_two_byte`."""
    rm_ext, idx_ext = _rm_ext_bits(rm)
    rex_byte = rex(w=1, r=_reg_ext(dst), x=idx_ext, b=rm_ext, force=True)
    body, _ = _encode_modrm_sib(dst & 7, rm)
    return rex_byte + bytes([0x63]) + body


def mov_store(width, rm, src):
    """`[rm](width) <- src`, truncated to `width` bytes."""
    return _mov_rm_r(width, rm, src)


def _mov_r_rm(width, reg, rm):
    opcode = 0x8A if width == 1 else 0x8B
    return _rr_or_rm(opcode, width, reg, rm, reg_is_dst=True)


def _mov_rm_r(width, rm, reg):
    opcode = 0x88 if width == 1 else 0x89
    return _rr_or_rm(opcode, width, reg, rm, reg_is_dst=False)


def _two_byte(opcode, width, reg, rm, src_width=None):
    w = 1 if width == 8 else 0
    rm_ext, idx_ext = _rm_ext_bits(rm)
    rex_byte = rex(w=w, r=_reg_ext(reg), x=idx_ext, b=rm_ext,
                    force=(src_width == 1 and isinstance(rm, Reg) and R.needs_rex_for_low_byte(rm.num)))
    body, _patch = _encode_modrm_sib(reg & 7, rm)
    return rex_byte + bytes([0x0F, opcode]) + body


def _rr_or_rm(opcode, width, reg, rm, reg_is_dst):
    prefix = b"\x66" if width == 2 else b""
    w = 1 if width == 8 else 0
    rm_ext, idx_ext = _rm_ext_bits(rm)
    force_rex = width == 1 and (
        R.needs_rex_for_low_byte(reg) or (isinstance(rm, Reg) and R.needs_rex_for_low_byte(rm.num)))
    rex_byte = rex(w=w, r=_reg_ext(reg), x=idx_ext, b=rm_ext, force=force_rex)
    body, _patch = _encode_modrm_sib(reg & 7, rm)
    return prefix + rex_byte + bytes([opcode]) + body


def lea(width, dst, rm):
    """`lea dst, [rm]`."""
    w = 1 if width == 8 else 0
    rm_ext, idx_ext = _rm_ext_bits(rm)
    rex_byte = rex(w=w, r=_reg_ext(dst), x=idx_ext, b=rm_ext, force=True)
    body, patch = _encode_modrm_sib(dst & 7, rm)
    out = rex_byte + bytes([0x8D]) + body
    if patch is not None:
        return out, len(rex_byte) + 1 + patch
    return out, None


# --------------------------------------------------------------- alu --
# "op reg, r/m" forms (dst is always the architectural `reg`, matching
# codegen.py's convention of always materialising both operands into
# registers first -- see the module docstring). Each is the 32/64-bit
# "Gv,Ev" opcode; the 8-bit "Gb,Eb" opcode is always exactly one less
# (00/08/20/28/30/38 start the Eb,Gb/Ev,Gv/Gb,Eb/Gv,Ev family in that
# fixed order for every one of these six ops).
_ALU_OPCODE = {"add": 0x03, "or": 0x0B, "and": 0x23, "sub": 0x2B, "xor": 0x33, "cmp": 0x3B}


def alu_rr(op, width, dst, src):
    if op == "imul":
        return _two_byte(0xAF, width, dst, Reg(src))
    prefix = b"\x66" if width == 2 else b""
    w = 1 if width == 8 else 0
    opcode = _ALU_OPCODE[op] - 1 if width == 1 else _ALU_OPCODE[op]
    rex_byte = rex(w=w, r=_reg_ext(dst), b=_reg_ext(src),
                    force=(width == 1 and (R.needs_rex_for_low_byte(dst) or R.needs_rex_for_low_byte(src))))
    body, _ = _encode_modrm_sib(dst & 7, Reg(src))
    return prefix + rex_byte + bytes([opcode]) + body


_ALU_IMM_EXT = {"add": 0, "or": 1, "and": 4, "sub": 5, "xor": 6, "cmp": 7}


def alu_imm32(op, width, dst, imm32):
    """`op r/m(width), imm32` (81 /n id, sign-extended to `width` for
    64/32-bit; codegen.py only ever uses this at width 8, for prologue/
    epilogue stack-pointer arithmetic, so the 8-bit-immediate size
    optimisation is not worth the extra code path)."""
    ext = _ALU_IMM_EXT[op]
    w = 1 if width == 8 else 0
    rex_byte = rex(w=w, b=_reg_ext(dst))
    body, _ = _encode_modrm_sib(ext, Reg(dst))
    return rex_byte + b"\x81" + body + struct.pack("<i", imm32)


def leave():
    return b"\xC9"


def int3():
    return b"\xCC"


def stc():
    return b"\xF9"


def clc():
    return b"\xF8"


def mfence():
    return b"\x0F\xAE\xF0"


def _lock_two_byte(opcode, width, rm, reg):
    """`lock <mnemonic> r/m, r` for `width` in (4, 8) -- M5's atomics
    only ever operate on `int32`/`int64`-sized storage (same scope
    narrowing `div`/`mul` already use), so there is no 8/16-bit path
    to get the lock-prefix-vs-66-prefix ordering right for."""
    if width not in (4, 8):
        raise ValueError("atomics are only encoded at 32/64-bit width in M5: {}".format(width))
    w = 1 if width == 8 else 0
    rm_ext, idx_ext = _rm_ext_bits(rm)
    rex_byte = rex(w=w, r=_reg_ext(reg), x=idx_ext, b=rm_ext)
    body, _ = _encode_modrm_sib(reg & 7, rm)
    return b"\xF0" + rex_byte + bytes([0x0F, opcode]) + body


def lock_xadd(width, rm, reg):
    """`lock xadd r/m, reg` -- atomic fetch-and-add: adds `reg` into
    `[rm]`, and leaves `[rm]`'s *old* value in `reg`."""
    return _lock_two_byte(0xC1, width, rm, reg)


def lock_cmpxchg(width, rm, reg):
    """`lock cmpxchg r/m, reg` -- compares `rax`/`eax` against `[rm]`;
    on a match, `ZF=1` and `[rm] := reg`; otherwise `ZF=0` and
    `rax`/`eax := [rm]`. The dividend-style fixed use of `rax` is the
    instruction's own ABI, not a `codegen.py` convention."""
    return _lock_two_byte(0xB1, width, rm, reg)


def xchg(width, rm, reg):
    """`xchg r/m, reg` -- always atomic against memory, with no `lock`
    prefix needed (x86 guarantees this for XCHG specifically); used
    for a SeqCst atomic store (PLAN §1.8: "store SeqCst dung xchg")."""
    if width not in (4, 8):
        raise ValueError("atomics are only encoded at 32/64-bit width in M5: {}".format(width))
    w = 1 if width == 8 else 0
    rm_ext, idx_ext = _rm_ext_bits(rm)
    rex_byte = rex(w=w, r=_reg_ext(reg), x=idx_ext, b=rm_ext)
    body, _ = _encode_modrm_sib(reg & 7, rm)
    return rex_byte + bytes([0x87]) + body


def neg_or_not(op, width, dst):
    ext = {"not": 2, "neg": 3}[op]
    opcode = 0xF6 if width == 1 else 0xF7
    prefix = b"\x66" if width == 2 else b""
    w = 1 if width == 8 else 0
    rex_byte = rex(w=w, b=_reg_ext(dst), force=(width == 1 and R.needs_rex_for_low_byte(dst)))
    body, _ = _encode_modrm_sib(ext, Reg(dst))
    return prefix + rex_byte + bytes([opcode]) + body


def div_or_idiv(op, width, divisor):
    ext = {"div": 6, "idiv": 7}[op]
    opcode = 0xF6 if width == 1 else 0xF7
    prefix = b"\x66" if width == 2 else b""
    w = 1 if width == 8 else 0
    rex_byte = rex(w=w, b=_reg_ext(divisor))
    body, _ = _encode_modrm_sib(ext, Reg(divisor))
    return prefix + rex_byte + bytes([opcode]) + body


def ldmxcsr(rm):
    """`ldmxcsr m32` (0F AE /2, abi.md §1.8): loads MXCSR from a 32-bit
    memory operand -- `_start`'s own step 3 (PLAN §4.6) uses this with
    a `RipMem` operand pointing at a `.rodata` constant (`0x1F80`),
    the same way `lea`/`movsd_load` already reference `.rodata`/RIP-
    relative data. No REX.W: MXCSR is always loaded as 32 bits."""
    rm_ext, idx_ext = _rm_ext_bits(rm)
    rex_byte = rex(x=idx_ext, b=rm_ext)
    body, patch = _encode_modrm_sib(2, rm)
    out = rex_byte + b"\x0F\xAE" + body
    if patch is not None:
        return out, len(rex_byte) + 2 + patch
    return out, None


def stmxcsr(rm):
    """`stmxcsr m32` (0F AE /3) -- the store form of `ldmxcsr`, same
    shape, `/3` instead of `/2`. `@denormal(fast|ieee)`'s own entry
    sequence (M6 checkpoint 16) uses this to save the caller's MXCSR
    before changing it, so it can restore exactly that value on
    every exit (abi.md §1: MXCSR control bits are preserved across
    calls)."""
    rm_ext, idx_ext = _rm_ext_bits(rm)
    rex_byte = rex(x=idx_ext, b=rm_ext)
    body, patch = _encode_modrm_sib(3, rm)
    out = rex_byte + b"\x0F\xAE" + body
    if patch is not None:
        return out, len(rex_byte) + 2 + patch
    return out, None


def cqo_cdq(width):
    if width == 8:
        return rex(w=1, force=True) + b"\x99"
    if width == 4:
        return b"\x99"
    if width == 2:
        return b"\x66\x99"
    raise ValueError(width)


def shift(op, width, dst):
    """`op dst, cl` -- the shift amount is always in CL (codegen.py
    moves it there first)."""
    ext = {"shl": 4, "shr": 5, "sar": 7}[op]
    opcode = 0xD2 if width == 1 else 0xD3
    prefix = b"\x66" if width == 2 else b""
    w = 1 if width == 8 else 0
    rex_byte = rex(w=w, b=_reg_ext(dst), force=(width == 1 and R.needs_rex_for_low_byte(dst)))
    body, _ = _encode_modrm_sib(ext, Reg(dst))
    return prefix + rex_byte + bytes([opcode]) + body


_SETCC = {"e": 0x94, "ne": 0x95, "l": 0x9C, "le": 0x9E, "g": 0x9F, "ge": 0x9D,
          "b": 0x92, "be": 0x96, "a": 0x97, "ae": 0x93, "p": 0x9A, "np": 0x9B}


def setcc(cc, dst8):
    rex_byte = rex(b=_reg_ext(dst8), force=R.needs_rex_for_low_byte(dst8))
    body, _ = _encode_modrm_sib(0, Reg(dst8))
    return rex_byte + bytes([0x0F, _SETCC[cc]]) + body


# -------------------------------------------------------- control flow --
_JCC = {"e": 0x84, "ne": 0x85, "l": 0x8C, "le": 0x8E, "g": 0x8F, "ge": 0x8D,
        "b": 0x82, "be": 0x86, "a": 0x87, "ae": 0x83}


def jmp_rel32(disp=0):
    out = b"\xE9" + struct.pack("<i", disp)
    return out, 1


def jcc_rel32(cc, disp=0):
    out = bytes([0x0F, _JCC[cc]]) + struct.pack("<i", disp)
    return out, 2


def call_rel32(disp=0):
    out = b"\xE8" + struct.pack("<i", disp)
    return out, 1


def call_r64(reg):
    """`call r/m64` (`FF /2`, near indirect) -- the register already
    holds the absolute target address (M9 self-host checkpoint:
    closures/function values, the first caller needing a call whose
    target is a runtime value, not a fixed symbol). No REX.W needed:
    like `jmp r/m64`/`push`/`pop`, this defaults to 64-bit operand
    size in long mode."""
    rex_byte = rex(b=_reg_ext(reg))
    return rex_byte + b"\xFF" + _modrm(0b11, 2, reg)


def ret():
    return b"\xC3"


def push(reg):
    return rex(b=_reg_ext(reg)) + bytes([0x50 + (reg & 7)])


def pop(reg):
    return rex(b=_reg_ext(reg)) + bytes([0x58 + (reg & 7)])


def syscall():
    return b"\x0F\x05"


def nop():
    return b"\x90"


# ------------------------------------------------------- SSE2 / VEX --
# M4's gate (PLAN §7) is "byte encode matches objdump", checked by
# tests/encode/; real float/vector codegen was M5/M8 at the time that
# comment was written -- M6 checkpoint 14 is scalar `f32`/`f64`
# arithmetic's own real codegen, so this family grows for real here.
# Every function below is generic over `width` (4 = scalar single/
# `ss`/`f32`, 8 = scalar double/`sd`/`f64`): the *only* encoding
# difference between the two scalar forms is the mandatory prefix
# byte (`F3` vs `F2`), everything else -- REX, opcode, ModRM/SIB,
# displacement -- is identical.
_SCALAR_PREFIX = {4: b"\xF3", 8: b"\xF2"}


def movs_load(width, xmm_dst, rm):
    """`movss`/`movsd xmm, m32/m64` (F3/F2 0F 10 /r). Returns `(bytes,
    patch_offset)` like `lea` -- M4's own version of this function
    (then `movsd`-only) discarded `_encode_modrm_sib`'s patch offset,
    which was never a problem until a `RipMem` operand (a float
    constant in `.rodata`) needed one."""
    rm_ext, idx_ext = _rm_ext_bits(rm)
    rex_byte = rex(r=_reg_ext(xmm_dst), x=idx_ext, b=rm_ext)
    body, patch = _encode_modrm_sib(xmm_dst & 7, rm)
    out = _SCALAR_PREFIX[width] + rex_byte + b"\x0F\x10" + body
    if patch is not None:
        return out, len(rex_byte) + 1 + 2 + patch  # prefix(1) + rex + opcode(2) precede `body`
    return out, None


def movs_store(width, rm, xmm_src):
    """`movss`/`movsd m32/m64, xmm` (F3/F2 0F 11 /r) -- the store form
    of `movs_load`, same operand encoding (the ModRM `reg` field is
    still the XMM register either way), opcode `0x11` instead of
    `0x10`."""
    rm_ext, idx_ext = _rm_ext_bits(rm)
    rex_byte = rex(r=_reg_ext(xmm_src), x=idx_ext, b=rm_ext)
    body, patch = _encode_modrm_sib(xmm_src & 7, rm)
    out = _SCALAR_PREFIX[width] + rex_byte + b"\x0F\x11" + body
    if patch is not None:
        return out, len(rex_byte) + 1 + 2 + patch
    return out, None


def movsd_load(xmm_dst, rm):
    """`movsd xmm, m64` (F2 0F 10 /r) -- kept as the `width=8` case of
    `movs_load`, named for the existing golden test that already
    calls it."""
    return movs_load(8, xmm_dst, rm)


def addsd_rr(xmm_dst, xmm_src):
    """`addsd xmm_dst, xmm_src` (F2 0F 58 /r) -- kept as the `width=8`
    case of `s_binop_rr`, named for the existing golden test."""
    return s_binop_rr("add", 8, xmm_dst, xmm_src)


_S_BINOP = {"add": 0x58, "mul": 0x59, "sub": 0x5C, "div": 0x5E, "min": 0x5D, "max": 0x5F}


def s_binop_rr(op, width, xmm_dst, xmm_src):
    """`{add,sub,mul,div,min,max}s{s,d} xmm_dst, xmm_src` (F3/F2 0F
    {58,5C,59,5E,5D,5F} /r) -- the scalar arithmetic ops, plus `min`/
    `max` (M6 checkpoint 15's `std.math` functions), `f32`/`f64` need."""
    rex_byte = rex(r=_reg_ext(xmm_dst), b=_reg_ext(xmm_src))
    body, _ = _encode_modrm_sib(xmm_dst & 7, Reg(xmm_src))
    return _SCALAR_PREFIX[width] + rex_byte + bytes([0x0F, _S_BINOP[op]]) + body


def sqrts_rr(width, xmm_dst, xmm_src):
    """`sqrtss`/`sqrtsd xmm_dst, xmm_src` (F3/F2 0F 51 /r) -- a single
    correctly-rounded instruction, `std.math.sqrt`'s entire
    implementation (M6 checkpoint 15)."""
    rex_byte = rex(r=_reg_ext(xmm_dst), b=_reg_ext(xmm_src))
    body, _ = _encode_modrm_sib(xmm_dst & 7, Reg(xmm_src))
    return _SCALAR_PREFIX[width] + rex_byte + b"\x0F\x51" + body


def andp_rr(width, xmm_dst, xmm_src):
    """`andps`/`andpd xmm_dst, xmm_src` (0F 54 / 66 0F 54 /r) -- `abs`'s
    entire implementation (M6 checkpoint 15): AND against a
    clear-sign-bit mask loaded into a scratch register first, the same
    "never `xorp*`'s own memory form" reasoning `fneg` already
    established (16-byte alignment `.rodata` cannot guarantee)."""
    prefix = b"\x66" if width == 8 else b""
    rex_byte = rex(r=_reg_ext(xmm_dst), b=_reg_ext(xmm_src))
    body, _ = _encode_modrm_sib(xmm_dst & 7, Reg(xmm_src))
    return prefix + rex_byte + b"\x0F\x54" + body


_ROUND_MODE = {"floor": 1, "ceil": 2}


def rounds_rr(mode, width, xmm_dst, xmm_src):
    """`roundss`/`roundsd xmm_dst, xmm_src, imm8` (66 0F 3A {0A,0B} /r
    ib) -- SSE4.1, `floor`/`ceil`'s entire implementation (M6
    checkpoint 15). `imm8` bit 0-1 select the rounding mode (1 =
    toward `-inf`, i.e. `floor`; 2 = toward `+inf`, i.e. `ceil`); bit 3
    (`0x8`, always set here) suppresses the inexact-result FP
    exception, matching every compiler's own default lowering for
    these two builtins."""
    opcode = 0x0A if width == 4 else 0x0B
    rex_byte = rex(r=_reg_ext(xmm_dst), b=_reg_ext(xmm_src))
    body, _ = _encode_modrm_sib(xmm_dst & 7, Reg(xmm_src))
    return b"\x66" + rex_byte + bytes([0x0F, 0x3A, opcode]) + body + bytes([_ROUND_MODE[mode] | 0x8])


def ucomis_rr(width, xmm_a, xmm_b):
    """`ucomiss`/`ucomisd xmm_a, xmm_b` (0F 2E / 66 0F 2E /r) --
    ordered-comparison flags (ZF/PF/CF; unordered sets all three).
    Unlike the scalar-arithmetic forms, the `width=8` (`sd`) variant's
    prefix is the legacy mandatory `66`, not `F2`."""
    prefix = b"\x66" if width == 8 else b""
    rex_byte = rex(r=_reg_ext(xmm_a), b=_reg_ext(xmm_b))
    body, _ = _encode_modrm_sib(xmm_a & 7, Reg(xmm_b))
    return prefix + rex_byte + b"\x0F\x2E" + body


def xorp_rr(width, xmm_dst, xmm_src):
    """`xorps`/`xorpd xmm_dst, xmm_src` (0F 57 / 66 0F 57 /r),
    register-to-register -- negation flips just the sign bit via a
    mask loaded into a scratch XMM register first (`movs_load`, which
    has no alignment requirement), rather than `xorp*`'s own memory
    form directly against `.rodata`: that form requires its memory
    operand 16-byte *aligned*, which an arbitrary `.rodata` offset is
    not guaranteed to be, and violating it raises `#GP` (a real
    `SIGSEGV` with a nonsensical faulting address, not a clean
    "unmapped page" one) -- found by actually running the negation
    path, not by reasoning about the encoding alone."""
    prefix = b"\x66" if width == 8 else b""
    rex_byte = rex(r=_reg_ext(xmm_dst), b=_reg_ext(xmm_src))
    body, _ = _encode_modrm_sib(xmm_dst & 7, Reg(xmm_src))
    return prefix + rex_byte + b"\x0F\x57" + body


def cvtsi2s_rr(width, xmm_dst, gpr_src):
    """`cvtsi2ss`/`cvtsi2sd xmm_dst, gpr_src` (F3/F2 REX.W 0F 2A /r)
    -- `int64 -> f32`/`f64`, always the 64-bit GPR form (`sitofp`'s
    own scope here: AXP's `int`/`int64` source operand)."""
    rex_byte = rex(w=1, r=_reg_ext(xmm_dst), b=_reg_ext(gpr_src), force=True)
    body, _ = _encode_modrm_sib(xmm_dst & 7, Reg(gpr_src))
    return _SCALAR_PREFIX[width] + rex_byte + b"\x0F\x2A" + body


def cvttsi2s_rr(width, gpr_dst, xmm_src):
    """`cvttss2si`/`cvttsd2si gpr_dst, xmm_src` (F3/F2 REX.W 0F 2C /r)
    -- `f32`/`f64 -> int64`, truncating toward zero (`fptosi`'s own
    scope here)."""
    rex_byte = rex(w=1, r=_reg_ext(gpr_dst), b=_reg_ext(xmm_src), force=True)
    body, _ = _encode_modrm_sib(gpr_dst & 7, Reg(xmm_src))
    return _SCALAR_PREFIX[width] + rex_byte + b"\x0F\x2C" + body


def cvts2s_rr(src_width, xmm_dst, xmm_src):
    """`cvtss2sd`/`cvtsd2ss xmm_dst, xmm_src` (F3/F2 0F 5A /r) --
    `f32 -> f64` (`fpext`, `src_width=4`) or `f64 -> f32` (`fptrunc`,
    `src_width=8`); the prefix names the *source* width, the opposite
    convention from every other function here, because that is what
    the opcode itself keys on."""
    rex_byte = rex(r=_reg_ext(xmm_dst), b=_reg_ext(xmm_src))
    body, _ = _encode_modrm_sib(xmm_dst & 7, Reg(xmm_src))
    return _SCALAR_PREFIX[src_width] + rex_byte + b"\x0F\x5A" + body


def _vex3(rxb, map_select, w, vvvv_reg, l, pp):
    """`vvvv_reg` is the *logical* register number; VEX stores it (and
    R/X/B) one's-complemented, so the inversion happens once, here."""
    byte1 = 0xC4
    byte2 = (rxb << 5) | map_select
    byte3 = (w << 7) | ((~vvvv_reg & 0xF) << 3) | (l << 2) | pp
    return bytes([byte1, byte2, byte3])


def vaddsd_rr(dst, src1, src2):
    """`vaddsd xmm_dst, xmm_src1, xmm_src2` -- VEX.LIG.F2.0F.WIG 58 /r.
    A 3-byte VEX prefix (always, for simplicity: the 2-byte form is
    only a size optimisation when R/X/B and W are all unset, not a
    semantic difference) proving the VEX encoding path end to end."""
    # R/B are stored inverted (1 = not extended); X is unused here (no
    # SIB index), so it is always 1 ("not extended").
    rxb = ((~(dst >> 3) & 1) << 2) | (1 << 1) | (~(src2 >> 3) & 1)
    vex = _vex3(rxb, 0b00001, 0, src1, 0, 0b11)
    body, _ = _encode_modrm_sib(dst & 7, Reg(src2))
    return vex + b"\x58" + body
