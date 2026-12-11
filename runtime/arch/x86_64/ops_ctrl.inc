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
