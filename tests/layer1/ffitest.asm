; =============================================================================
; libffitest.so: an "external" library for testing the FFI gate
; =============================================================================
format ELF64

public ffi_sum8
public ffi_mix
public ffi_neg32
public ffi_aligned

section '.text' executable align 16

; i64 sum8(a..h): weights 1..8 detect wrong argument order; g, h are on the stack
ffi_sum8:
    imul    rsi, 2
    imul    rdx, 3
    imul    rcx, 4
    imul    r8, 5
    imul    r9, 6
    lea     rax, [rdi + rsi]
    add     rax, rdx
    add     rax, rcx
    add     rax, r8
    add     rax, r9
    imul    rdx, [rsp + 8], 7
    add     rax, rdx
    imul    rdx, [rsp + 16], 8
    add     rax, rdx
    ret

; i64 sum10(a..j): g..j are on the stack
public ffi_sum10
ffi_sum10:
    imul    rsi, 2
    imul    rdx, 3
    imul    rcx, 4
    imul    r8, 5
    imul    r9, 6
    lea     rax, [rdi + rsi]
    add     rax, rdx
    add     rax, rcx
    add     rax, r8
    add     rax, r9
repeat 4
    imul    rdx, [rsp + % * 8], % + 6
    add     rax, rdx
end repeat
    ret

; double mix(i64 a, double x, i64 b, double y) = a*x + b*y
ffi_mix:
    cvtsi2sd xmm2, rdi
    cvtsi2sd xmm3, rsi
    mulsd   xmm0, xmm2
    mulsd   xmm1, xmm3
    addsd   xmm0, xmm1
    ret

; int neg32(void): returns -5 in EAX, upper 32 bits are 0
ffi_neg32:
    mov     eax, -5
    ret

; i64 aligned(void): 1 if RSP at entry is correct for System V
ffi_aligned:
    lea     rax, [rsp + 8]
    and     eax, 15
    cmp     eax, 1
    sbb     eax, eax
    and     eax, 1
    ret

section '.note.GNU-stack'
