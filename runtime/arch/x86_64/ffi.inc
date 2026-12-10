; Cổng FFI: handler OP_FFI_CALL (__axp_ffi nằm trong ffi_sysv.inc / ffi_win64.inc)
; =============================================================================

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
