; =============================================================================
; Branches and call frames (register window)
; =============================================================================

; VM_IP += imm32 instructions
macro JUMP_IMM
{
    movsxd  rax, dword [VM_IP + 4]
    lea     VM_IP, [VM_IP + rax*8]
    DISPATCH
}

align 16
op_jmp:
    JUMP_IMM

align 16
op_jmp_if_false:
    OPERAND eax, 1
    mov     edx, dword [VM_REGS + rax + ZVAL_TYPE]
    cmp     edx, AXP_T_NULL
    je      .false
    cmp     edx, AXP_T_FLOAT
    je      .float
    cmp     edx, AXP_T_STR
    je      .string
    cmp     qword [VM_REGS + rax], 0
    je      .false
.true:
    NEXT
.float:
    mov     rdx, [VM_REGS + rax]
    add     rdx, rdx                        ; drop the sign bit: +0.0 and -0.0
    jnz     .true
    jmp     .false
.string:
    cmp     dword [VM_REGS + rax + ZVAL_AUX], 0
    jne     .true
.false:
    JUMP_IMM

align 16
op_call:
    mov     rdx, [VM_CTX + CTX_CUR]
    cmp     VM_FP, [rdx + FIB_FRAME_END]
    jae     vm_err_stack
    OPERAND eax, 1
    add     rax, VM_REGS                    ; new window
    lea     rcx, [rax + AXP_REG_COUNT * ZVAL_SIZE]
    cmp     rcx, [rdx + FIB_REG_END]
    ja      vm_err_stack
    lea     rcx, [VM_IP + AXP_INS_SIZE]
    mov     [VM_FP + FRAME_RET_IP], rcx
    mov     [VM_FP + FRAME_REGS], VM_REGS
    add     VM_FP, FRAME_SIZE
    mov     VM_REGS, rax
    JUMP_IMM

align 16
op_ret:
    OPERAND eax, 1
    movups  xmm0, [VM_REGS + rax]
    mov     rdx, [VM_CTX + CTX_CUR]
    cmp     VM_FP, [rdx + FIB_FRAME_BASE]
    je      .bottom
    movups  [VM_REGS], xmm0                 ; callee R0 = caller R[A]
    sub     VM_FP, FRAME_SIZE
    mov     VM_REGS, [VM_FP + FRAME_REGS]
    mov     VM_IP, [VM_FP + FRAME_RET_IP]
    DISPATCH
.bottom:
    cmp     rdx, [VM_CTX + CTX_MAIN]
    jne     .fiber_done
    mov     r10, [VM_CTX + CTX_RESULT]
    test    r10, r10
    jz      .exit_code
    cmp     dword [VM_REGS + rax + ZVAL_TYPE], AXP_T_FLOAT
    ja      vm_err_type
    movups  xmm0, [VM_REGS + rax]
    movups  [VM_CTX + CTX_RETURN_VALUE], xmm0
    xor     eax, eax
    jmp     vm_finish
.exit_code:
    movzx   eax, byte [VM_REGS + rax]       ; RET at the bottom of the root fiber = HALT
    jmp     vm_finish
.fiber_done:                                ; child fiber finished: return to the root fiber
    mov     qword [rdx + FIB_STATE], 1
    mov     rdx, [VM_CTX + CTX_MAIN]
    jmp     vm_resume

align 16
op_make_func:
    movsxd  rdx, dword [VM_IP + 4]
    lea     rdx, [VM_IP + rdx*8]
    OPERAND eax, 1
    mov     [VM_REGS + rax + ZVAL_PAYLOAD], rdx
    mov     qword [VM_REGS + rax + ZVAL_TYPE], AXP_T_FUNC
    NEXT

align 16
op_thread_spawn:
    OPERAND eax, 2
    cmp     dword [VM_REGS + rax + ZVAL_TYPE], AXP_T_FUNC
    jne     vm_err_type
    mov     rcx, [VM_REGS + rax + ZVAL_PAYLOAD]
    movzx   r8d, byte [VM_IP + 3]          ; register index, scaled by the callee
    movsxd  r9, dword [VM_IP + 4]
    mov     rdi, VM_CTX
    mov     rsi, VM_ARENA
    mov     rdx, VM_REGS
    call    axp_thread_spawn_vm
    cmp     rax, AXP_ERR_NOMEM
    je      vm_err_nomem
    test    rax, rax
    js      vm_err_thread
    mov     rdx, rax
    OPERAND eax, 1
    mov     [VM_REGS + rax + ZVAL_PAYLOAD], rdx
    mov     rdx, [rdx + THREAD_SEQ]
    shl     rdx, 32                         ; aux = start sequence
    or      rdx, AXP_T_THREAD
    mov     [VM_REGS + rax + ZVAL_TYPE], rdx
    NEXT

align 16
op_thread_join:
    OPERAND eax, 2
    cmp     dword [VM_REGS + rax + ZVAL_TYPE], AXP_T_THREAD
    jne     vm_err_type
    mov     rsi, [VM_REGS + rax + ZVAL_PAYLOAD]
    mov     ecx, [VM_REGS + rax + ZVAL_AUX]
    OPERAND edx, 1
    lea     rdx, [VM_REGS + rdx]
    mov     rdi, VM_CTX
    call    axp_thread_join_vm
    test    rax, rax
    js      vm_err_thread
    NEXT
