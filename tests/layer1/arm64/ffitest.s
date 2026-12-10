// =============================================================================
// libffitest.so (ARM64): cùng hàm với tests/layer1/ffitest.asm
// =============================================================================
.text

// i64 sum8(a..h): trọng số 1..8 để phát hiện sai thứ tự
.global ffi_sum8
.type ffi_sum8, %function
ffi_sum8:
.irp n, 1, 2, 3, 4, 5, 6, 7
    mov     x9, #(\n + 1)
    madd    x0, x\n, x9, x0
.endr
    ret

// i64 sum10(a..j): i, j nằm trên stack
.global ffi_sum10
.type ffi_sum10, %function
ffi_sum10:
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
.global ffi_mix
.type ffi_mix, %function
ffi_mix:
    scvtf   d2, x0
    scvtf   d3, x1
    fmul    d0, d0, d2
    fmadd   d0, d1, d3, d0
    ret

// int neg32(void): trả -5 trong w0, 32 bit cao là 0
.global ffi_neg32
.type ffi_neg32, %function
ffi_neg32:
    mov     w0, #-5
    ret

// i64 aligned(void): 1 nếu SP đúng chuẩn AAPCS64
.global ffi_aligned
.type ffi_aligned, %function
ffi_aligned:
    mov     x9, sp
    tst     x9, #15
    cset    x0, eq
    ret

.section .note.GNU-stack, "", %progbits
