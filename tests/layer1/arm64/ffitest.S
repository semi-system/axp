// =============================================================================
// libffitest (ARM64, every OS): same functions as tests/layer1/ffitest.asm
// =============================================================================
#include "compat.h"

.text

#ifdef __ELF__
#define EXPORT(name) .global C(name); .type C(name), %function
#else
#define EXPORT(name) .global C(name)
#endif

// i64 sum8(a..h): weights 1..8 detect wrong argument order
EXPORT(ffi_sum8)
C(ffi_sum8):
.irp n, 1, 2, 3, 4, 5, 6, 7
    mov     x9, #(\n + 1)
    madd    x0, x\n, x9, x0
.endr
    ret

// i64 sum10(a..j): i and j are on the stack
EXPORT(ffi_sum10)
C(ffi_sum10):
.irp n, 1, 2, 3, 4, 5, 6, 7
    mov     x9, #(\n + 1)
    madd    x0, x\n, x9, x0
.endr
    ldp     x10, x11, [sp]
    mov     x9, #9
    madd    x0, x10, x9, x0
    mov     x9, #10
    madd    x0, x11, x9, x0
    ret

// double mix(i64 a, double x, i64 b, double y) = a*x + b*y
EXPORT(ffi_mix)
C(ffi_mix):
    scvtf   d2, x0
    scvtf   d3, x1
    fmul    d0, d0, d2
    fmadd   d0, d1, d3, d0
    ret

// int neg32(void): returns -5 in w0, upper 32 bits are 0
EXPORT(ffi_neg32)
C(ffi_neg32):
    mov     w0, #-5
    ret

// i64 aligned(void): 1 if SP is correct for AAPCS64
EXPORT(ffi_aligned)
C(ffi_aligned):
    mov     x9, sp
    tst     x9, #15
    cset    x0, eq
    ret

#ifdef __ELF__
.section .note.GNU-stack, "", %progbits
#endif

#ifdef _WIN32
.section .drectve,"yn"
.ascii " -export:ffi_sum8 -export:ffi_sum10 -export:ffi_mix"
.ascii " -export:ffi_neg32 -export:ffi_aligned"
#endif
