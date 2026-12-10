; =============================================================================
; __axp_ffi for the Microsoft x64 convention: arguments are POSITIONAL (RCX/XMM0,
; RDX/XMM1, R8/XMM2, R9/XMM3, the rest on the stack after 32 bytes of shadow space).
; Both integer and XMM registers are loaded, so variadic functions work too.
; The caller (VM) side is still System V: rdi = fn, rsi = args, rdx = n, rcx = ret.
; =============================================================================

FFI_FRAME = AXP_FFI_MAX_ARGS * 8
assert FFI_FRAME mod 16 = 0

__axp_ffi:
    push    rbp
    mov     rbp, rsp
    push    rbx
    push    r12
    mov     r12, rdi                        ; fn
    mov     rbx, rcx                        ; ret_kind
    and     rsp, -16
    sub     rsp, FFI_FRAME
    cmp     rdx, AXP_FFI_MAX_ARGS
    jbe     .count_ok
    mov     rdx, AXP_FFI_MAX_ARGS
.count_ok:
    xor     eax, eax
    mov     ecx, FFI_FRAME / 8
    mov     rdi, rsp
    rep     stosq
    xor     ecx, ecx
.copy:
    cmp     rcx, rdx
    jae     .load
    mov     rax, [rsi + ZVAL_PAYLOAD]
    mov     [rsp + rcx*8], rax
    add     rsi, ZVAL_SIZE
    inc     rcx
    jmp     .copy
.load:
    mov     rcx, [rsp + 0]
    mov     rdx, [rsp + 8]
    mov     r8,  [rsp + 16]
    mov     r9,  [rsp + 24]
    movq    xmm0, rcx
    movq    xmm1, rdx
    movq    xmm2, r8
    movq    xmm3, r9
    call    r12

    cmp     rbx, AXP_FFI_RET_F64
    je      .ret_f64
    cmp     rbx, AXP_FFI_RET_I32
    jne     .done
    movsxd  rax, eax
    jmp     .done
.ret_f64:
    movq    rax, xmm0
.done:
    lea     rsp, [rbp - 16]
    pop     r12
    pop     rbx
    pop     rbp
    ret
