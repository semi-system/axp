; =============================================================================
; Cổng FFI System V AMD64. Không dùng biến toàn cục nên gọi được từ mọi thread
; (dùng được cho Worker Thread Pool ở Tầng 2).
; =============================================================================

FFI_INT_AREA    = AXP_FFI_MAX_ARGS * 8      ; [0 .. FFI_INT_AREA) = tham số tràn
FFI_SSE_AREA    = FFI_INT_AREA + 6 * 8      ; 6 ô thanh ghi nguyên
FFI_FRAME       = FFI_SSE_AREA + 8 * 8      ; 8 ô XMM
assert FFI_FRAME mod 16 = 0

; u64 __axp_ffi(void* fn, const zval* args, u64 nargs, u64 ret_kind)
;   FLOAT -> XMM, còn lại -> thanh ghi nguyên (payload), dư thì lên stack.
;   Trả bit pattern của giá trị trả về.
__axp_ffi:
    push    rbp
    mov     rbp, rsp
    push    rbx
    push    r12
    push    r13
    push    r14
    mov     r12, rdi                        ; fn
    mov     rbx, rcx                        ; ret_kind
    mov     r13, rsi                        ; args
    mov     r14, rdx                        ; số tham số
    and     rsp, -16
    sub     rsp, FFI_FRAME
    cmp     r14, AXP_FFI_MAX_ARGS
    jbe     .count_ok
    mov     r14, AXP_FFI_MAX_ARGS
.count_ok:
    xor     eax, eax
    mov     ecx, (FFI_FRAME - FFI_INT_AREA) / 8
    lea     rdi, [rsp + FFI_INT_AREA]
    rep     stosq

    xor     r8d, r8d                        ; số nguyên đã dùng
    xor     r9d, r9d                        ; số XMM đã dùng
    xor     r10d, r10d                      ; số ô stack
.classify:
    test    r14, r14
    jz      .load
    mov     rax, [r13 + ZVAL_PAYLOAD]
    cmp     dword [r13 + ZVAL_TYPE], AXP_T_FLOAT
    je      .sse
    cmp     r8d, 6
    jae     .spill
    mov     [rsp + FFI_INT_AREA + r8*8], rax
    inc     r8d
    jmp     .advance
.sse:
    cmp     r9d, 8
    jae     .spill
    mov     [rsp + FFI_SSE_AREA + r9*8], rax
    inc     r9d
    jmp     .advance
.spill:
    mov     [rsp + r10*8], rax
    inc     r10d
.advance:
    add     r13, ZVAL_SIZE
    dec     r14
    jmp     .classify

.load:
    movsd   xmm0, qword [rsp + FFI_SSE_AREA + 0]
    movsd   xmm1, qword [rsp + FFI_SSE_AREA + 8]
    movsd   xmm2, qword [rsp + FFI_SSE_AREA + 16]
    movsd   xmm3, qword [rsp + FFI_SSE_AREA + 24]
    movsd   xmm4, qword [rsp + FFI_SSE_AREA + 32]
    movsd   xmm5, qword [rsp + FFI_SSE_AREA + 40]
    movsd   xmm6, qword [rsp + FFI_SSE_AREA + 48]
    movsd   xmm7, qword [rsp + FFI_SSE_AREA + 56]
    mov     eax, r9d                        ; AL = số XMM (hàm variadic)
    mov     rdi, [rsp + FFI_INT_AREA + 0]
    mov     rsi, [rsp + FFI_INT_AREA + 8]
    mov     rdx, [rsp + FFI_INT_AREA + 16]
    mov     rcx, [rsp + FFI_INT_AREA + 24]
    mov     r8,  [rsp + FFI_INT_AREA + 32]
    mov     r9,  [rsp + FFI_INT_AREA + 40]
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
    lea     rsp, [rbp - 32]
    pop     r14
    pop     r13
    pop     r12
    pop     rbx
    pop     rbp
    ret

align 16
op_ffi_call:
    OPERAND eax, 1
    mov     rdi, [VM_REGS + rax]            ; địa chỉ hàm
    test    rdi, rdi
    jz      vm_err_type
    OPERAND esi, 2
    add     rsi, VM_REGS
    movzx   edx, byte [VM_IP + 3]
    mov     ecx, dword [VM_IP + 4]
    call    __axp_ffi
    OPERAND edx, 1
    mov     [VM_REGS + rdx], rax
    mov     ecx, AXP_T_INT
    cmp     dword [VM_IP + 4], AXP_FFI_RET_F64
    jne     .tag
    mov     ecx, AXP_T_FLOAT
.tag:
    mov     [VM_REGS + rdx + ZVAL_TYPE], rcx
    NEXT
