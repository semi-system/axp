// =============================================================================
// Register-based VM: direct dispatch through a jump table. Basic handlers.
// Bytecode has been verified (verify.inc), so handlers do not re-check bounds.
// =============================================================================

.balign 16
op_nop:
    NEXT

.balign 16
op_loadi:
    RADDR   0, 1
    ldrsw   x1, [VIP, #4]
    str     x1, [x0]
    SETTYPE x0, AXP_T_INT
    NEXT

.balign 16
op_loadk:
    RADDR   0, 1
    ldr     w1, [VIP, #4]
    ldr     x2, [VCTX, #CTX_CONSTS]
    add     x1, x2, x1, lsl #ZVAL_SHIFT
    ldp     x2, x3, [x1]
    stp     x2, x3, [x0]
    NEXT

.balign 16
op_mov:
    RADDR   0, 1
    RADDR   1, 2
    ldp     x2, x3, [x1]
    stp     x2, x3, [x0]
    NEXT

.balign 16
op_syscall:
    ldr     w0, [VIP, #4]                   // AXP_SYS id
    ldrb    w9, [VIP, #3]                   // argument count
    RADDR   10, 2                           // &R[B]
    // Only registers in [B, B+C) are read; missing arguments are 0
    mov     x1, #0
    mov     x2, #0
    mov     x3, #0
    mov     x4, #0
    mov     x5, #0
    mov     x6, #0
.irp n, 1, 2, 3, 4, 5, 6
    cmp     w9, #\n
    b.lo    1f
    ldr     x\n, [x10, #((\n - 1) * ZVAL_SIZE)]
.endr
1:  bl      axp_sys
    RADDR   1, 1
    str     x0, [x1]
    SETTYPE x1, AXP_T_INT
    NEXT

.balign 16
op_halt:
    RADDR   0, 1
    ldrb    w0, [x0]
    b       vm_finish

.balign 16
op_make_func:
    ldrsw   x11, [VIP, #4]
    add     x11, VIP, x11, lsl #3
    RADDR   0, 1
    str     x11, [x0, #ZVAL_PAYLOAD]
    mov     w1, #AXP_T_FUNC
    str     w1, [x0, #ZVAL_TYPE]
    str     wzr, [x0, #ZVAL_AUX]
    NEXT

vm_err_nomem:
    mov     x0, #AXP_ERR_NOMEM
    b       vm_leave
vm_err_div0:
    mov     x0, #AXP_ERR_DIV0
    b       vm_leave
vm_err_stack:
    mov     x0, #AXP_ERR_STACK
    b       vm_leave
vm_err_type:
    mov     x0, #AXP_ERR_TYPE
    b       vm_leave
vm_err_align:
    mov     x0, #AXP_ERR_ALIGN
    b       vm_leave
vm_err_fiber:
    mov     x0, #AXP_ERR_FIBER
    b       vm_leave
vm_err_thread:
    mov     x0, #AXP_ERR_THREAD
    b       vm_leave

// Jump table: order MUST match spec/isa.inc
.data
.balign 8
vm_jump_table:
    .quad op_halt, op_nop, op_loadi, op_loadk, op_mov
    .quad op_add_i64, op_sub_i64, op_mul_i64, op_div_i64
    .quad op_add_f64, op_sub_f64, op_mul_f64, op_div_f64
    .quad op_cmp_eq, op_cmp_lt, op_cmp_le
    .quad op_jmp, op_jmp_if_false, op_call, op_ret
    .quad op_arena_new, op_arena_alloc, op_arena_reset
    .quad op_mem_load, op_mem_store
    .quad op_fiber_switch, op_syscall, op_ffi_call
    .quad op_mod_i64, op_and_i64, op_or_i64, op_xor_i64
    .quad op_shl_i64, op_shr_i64, op_sar_i64, op_i2f, op_f2i
    .quad op_atomic_load, op_atomic_store, op_atomic_cas
    .quad op_tag, op_global, op_make_func
    .quad op_thread_spawn, op_thread_join
#ifdef __ELF__
.if (. - vm_jump_table) / 8 != AXP_OP_COUNT
    .error "jump table does not match spec/isa.inc"
.endif
#endif
.text
