; =============================================================================
; Register-based VM: direct dispatch through a jump table. Basic handlers.
; Bytecode has been verified (verify.inc), so handlers do not re-check bounds.
; =============================================================================

align 16
op_nop:
    NEXT

align 16
op_loadi:
    OPERAND eax, 1
    movsxd  rdx, dword [VM_IP + 4]
    mov     [VM_REGS + rax + ZVAL_PAYLOAD], rdx
    mov     qword [VM_REGS + rax + ZVAL_TYPE], AXP_T_INT    ; type + aux = 0
    NEXT

align 16
op_loadk:
    OPERAND eax, 1
    mov     edx, dword [VM_IP + 4]
    shl     rdx, ZVAL_SHIFT
    add     rdx, [VM_CTX + CTX_CONSTS]
    movups  xmm0, [rdx]
    movups  [VM_REGS + rax], xmm0
    NEXT

align 16
op_mov:
    OPERAND eax, 1
    OPERAND edx, 2
    movups  xmm0, [VM_REGS + rdx]
    movups  [VM_REGS + rax], xmm0
    NEXT

align 16
op_syscall:
    mov     eax, dword [VM_IP + 4]          ; AXP_SYS id
    movzx   ecx, byte [VM_IP + 3]           ; argument count
    OPERAND edx, 2
    add     rdx, VM_REGS                    ; &R[B]
    ; Push all 6 slots (missing = 0). Only registers in [B, B+C) are read.
    sub     rsp, AXP_SYS_MAX_ARGS * 8
    xor     esi, esi
.collect:
    xor     edi, edi
    cmp     esi, ecx
    jae     .store
    mov     rdi, [rdx + ZVAL_PAYLOAD]
    add     rdx, ZVAL_SIZE
.store:
    mov     [rsp + rsi*8], rdi
    inc     esi
    cmp     esi, AXP_SYS_MAX_ARGS
    jb      .collect

    mov     edi, eax                        ; id
    pop     rsi                             ; a1
    pop     rdx                             ; a2
    pop     rcx                             ; a3
    pop     r8                              ; a4
    pop     r9                              ; a5   (a6 stays at [rsp])
    call    axp_sys
    add     rsp, 8

    OPERAND edx, 1
    mov     [VM_REGS + rdx + ZVAL_PAYLOAD], rax
    mov     qword [VM_REGS + rdx + ZVAL_TYPE], AXP_T_INT
    NEXT

align 16
op_halt:
    OPERAND eax, 1
    movzx   eax, byte [VM_REGS + rax + ZVAL_PAYLOAD]
    jmp     vm_finish

vm_err_nomem:
    mov     rax, AXP_ERR_NOMEM
    jmp     vm_leave
vm_err_div0:
    mov     rax, AXP_ERR_DIV0
    jmp     vm_leave
vm_err_stack:
    mov     rax, AXP_ERR_STACK
    jmp     vm_leave
vm_err_type:
    mov     rax, AXP_ERR_TYPE
    jmp     vm_leave
vm_err_align:
    mov     rax, AXP_ERR_ALIGN
    jmp     vm_leave
vm_err_fiber:
    mov     rax, AXP_ERR_FIBER
    jmp     vm_leave
vm_err_thread:
    mov     rax, AXP_ERR_THREAD
    jmp     vm_leave

; Jump table: order MUST match spec/isa.inc
DATA_SECTION
vm_jump_table:
    dq op_halt, op_nop, op_loadi, op_loadk, op_mov
    dq op_add_i64, op_sub_i64, op_mul_i64, op_div_i64
    dq op_add_f64, op_sub_f64, op_mul_f64, op_div_f64
    dq op_cmp_eq, op_cmp_lt, op_cmp_le
    dq op_jmp, op_jmp_if_false, op_call, op_ret
    dq op_arena_new, op_arena_alloc, op_arena_reset
    dq op_mem_load, op_mem_store
    dq op_fiber_switch, op_syscall, op_ffi_call
    dq op_mod_i64, op_and_i64, op_or_i64, op_xor_i64
    dq op_shl_i64, op_shr_i64, op_sar_i64, op_i2f, op_f2i
    dq op_atomic_load, op_atomic_store, op_atomic_cas
    dq op_tag, op_global, op_make_func
    dq op_thread_spawn, op_thread_join
assert ($ - vm_jump_table) / 8 = AXP_OP_COUNT

TEXT_SECTION
