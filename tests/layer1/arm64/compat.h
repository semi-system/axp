// Khác biệt giữa ELF (Linux), Mach-O (macOS) và COFF (Windows) cho test ARM64
#ifdef __APPLE__
#define C(name) _##name
#else
#define C(name) name
#endif

// reg = địa chỉ của symbol
.macro ADDR reg, sym
#ifdef __APPLE__
    adrp    \reg, \sym\()@PAGE
    add     \reg, \reg, \sym\()@PAGEOFF
#else
    adrp    \reg, \sym
    add     \reg, \reg, :lo12:\sym
#endif
.endm

// reg = hằng 64 bit
.macro MOV64 reg, value
    movz    \reg, #((\value) & 0xFFFF)
    movk    \reg, #(((\value) >> 16) & 0xFFFF), lsl #16
    movk    \reg, #(((\value) >> 32) & 0xFFFF), lsl #32
    movk    \reg, #(((\value) >> 48) & 0xFFFF), lsl #48
.endm
