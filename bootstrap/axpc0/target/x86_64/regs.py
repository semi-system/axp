"""x86-64 general-purpose register encodings (abi.md §1).

Register numbers are the architectural 0-15 encoding (the same number
is used whether or not a REX prefix is needed; REX just carries the
extra high bit for 8-15). `r14`/`r15` are AXP-ABI's reserved globals
(Context pointer / temp-arena cursor, abi.md §1) and are never handed
out by anything in `codegen.py`'s register pool.
"""

RAX, RCX, RDX, RBX, RSP, RBP, RSI, RDI, R8, R9, R10, R11, R12, R13, R14, R15 = range(16)

NAMES_64 = ["rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi",
            "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15"]
NAMES_32 = ["eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi",
            "r8d", "r9d", "r10d", "r11d", "r12d", "r13d", "r14d", "r15d"]
NAMES_16 = ["ax", "cx", "dx", "bx", "sp", "bp", "si", "di",
            "r8w", "r9w", "r10w", "r11w", "r12w", "r13w", "r14w", "r15w"]
# 8-bit encoding without any REX prefix reuses the legacy ah/ch/dh/bh
# encoding for registers 4-7 (spl/bpl/sil/dil need a REX prefix, even
# a REX of plain 0x40, to select the low-byte form instead) -- the
# encoder (encode.py) always emits a REX byte for 8-bit operands on
# rsp/rbp/rsi/rdi for exactly this reason.
NAMES_8 = ["al", "cl", "dl", "bl", "spl", "bpl", "sil", "dil",
           "r8b", "r9b", "r10b", "r11b", "r12b", "r13b", "r14b", "r15b"]

# AXP-ABI v1 integer argument registers, in order (abi.md §1).
ARG_REGS = [RDI, RSI, RDX, RCX, R8, R9, R10, R11]
RETURN_REG = RAX

# AXP-ABI v1 float/vector argument registers (abi.md §1: "xmm0-xmm15"),
# and the one xmm register floats return in. M6 checkpoint 14 scopes
# scalar `f64` to its own always-on-the-stack convention (no float
# register allocation yet, the same simplification M4's naive integer
# tier used before M5's real RegAlloc) -- XMM0/XMM1 are its scratch
# registers, never persistently "allocated" to any value.
XMM_ARG_REGS = [0, 1, 2, 3, 4, 5, 6, 7]
XMM_RETURN_REG = 0
XMM_SCRATCH_A = 0
XMM_SCRATCH_B = 1

RESERVED = {R14, R15}  # Context pointer / temp cursor -- never allocated
CALLER_SAVED = {RAX, RCX, RDX, RSI, RDI, R8, R9, R10, R11}
CALLEE_SAVED = {RBX, RBP, R12, R13}

# codegen.py's scratch pool for its "every value lives on the stack"
# naive tier (never r14/r15, never rsp/rbp which are the frame).
SCRATCH = [RAX, RCX, RDX, RBX, RSI, RDI, R8, R9, R10, R11, R12, R13]


def name(reg, width):
    return {1: NAMES_8, 2: NAMES_16, 4: NAMES_32, 8: NAMES_64}[width][reg]


def needs_rex_for_low_byte(reg):
    """spl/bpl/sil/dil (4-7) are only reachable with a REX prefix; without
    one those encodings mean ah/ch/dh/bh instead."""
    return reg in (RSP, RBP, RSI, RDI)
