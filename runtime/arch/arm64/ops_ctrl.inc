// =============================================================================
// Branches and call frames (register window)
// =============================================================================

// VIP += imm32 instructions
.macro JUMP_IMM
    ldrsw   x9, [VIP, #4]
    add     VIP, VIP, x9, lsl #3
    DISPATCH
.endm

.balign 16
op_jmp:
    JUMP_IMM

.balign 16
op_jmp_if_false:
    RADDR   0, 1
    ldr     w1, [x0, #ZVAL_TYPE]
    ldr     x2, [x0]
    cmp     w1, #AXP_T_NULL
    b.eq    .Ljif_false
    cmp     w1, #AXP_T_FLOAT
    b.eq    .Ljif_float
    cmp     w1, #AXP_T_STR
    b.eq    .Ljif_string
    cbz     x2, .Ljif_false
.Ljif_true:
    NEXT
.Ljif_float:
    lsl     x2, x2, #1                      // drop the sign bit: +0.0 and -0.0
    cbnz    x2, .Ljif_true
    b       .Ljif_false
.Ljif_string:
    ldr     w2, [x0, #ZVAL_AUX]
    cbnz    w2, .Ljif_true
.Ljif_false:
    JUMP_IMM

.balign 16
op_call:
    ldr     x1, [VCTX, #CTX_CUR]
    ldr     x2, [x1, #FIB_FRAME_END]
    cmp     VFP, x2
    b.hs    vm_err_stack
    RADDR   0, 1                            // new window
    add     x3, x0, #(AXP_REG_COUNT * ZVAL_SIZE)
    ldr     x2, [x1, #FIB_REG_END]
    cmp     x3, x2
    b.hi    vm_err_stack
    add     x3, VIP, #AXP_INS_SIZE
    stp     x3, VREGS, [VFP], #FRAME_SIZE   // FRAME_RET_IP, FRAME_REGS
    mov     VREGS, x0
    JUMP_IMM

.balign 16
op_ret:
    RADDR   0, 1
    ldp     x2, x3, [x0]
    ldr     x1, [VCTX, #CTX_CUR]
    ldr     x4, [x1, #FIB_FRAME_BASE]
    cmp     VFP, x4
    b.eq    .Lret_bottom
    stp     x2, x3, [VREGS]                 // callee R0 = caller R[A]
    ldp     VIP, VREGS, [VFP, #-FRAME_SIZE]!
    DISPATCH
.Lret_bottom:
    ldr     x4, [VCTX, #CTX_MAIN]
    cmp     x1, x4
    b.ne    .Lret_fiber_done
    ldr     x9, [VCTX, #CTX_RESULT]
    cbz     x9, .Lret_bottom_exit
    ldr     w10, [x0, #ZVAL_TYPE]
    cmp     w10, #AXP_T_FLOAT
    b.hi    vm_err_type
    stp     x2, x3, [VCTX, #CTX_RETURN_VALUE]
    mov     x0, #0
    b       vm_finish
.Lret_bottom_exit:
    ldrb    w0, [x0]                        // RET at the bottom of the root fiber = HALT
    b       vm_finish
.Lret_fiber_done:                           // child fiber finished: return to the root fiber
    mov     x9, #1
    str     x9, [x1, #FIB_STATE]
    mov     x1, x4
    b       vm_resume

.balign 16
op_thread_spawn:
    RADDR   0, 2
    ldr     w9, [x0, #ZVAL_TYPE]
    cmp     w9, #AXP_T_FUNC
    b.ne    vm_err_type
    ldr     x3, [x0, #ZVAL_PAYLOAD]
    ldrb    w4, [VIP, #3]
    ldrsw   x5, [VIP, #4]
    mov     x0, VCTX
    mov     x1, VARENA
    mov     x2, VREGS
    bl      axp_thread_spawn_vm
    mov     x9, #-3
    cmp     x0, x9
    b.eq    vm_err_nomem
    cmp     x0, #0
    b.lt    vm_err_thread
    mov     x9, x0
    RADDR   0, 1
    str     x9, [x0, #ZVAL_PAYLOAD]
    ldr     x10, [x9, #THREAD_SEQ]
    mov     x9, #AXP_T_THREAD
    orr     x9, x9, x10, lsl #32            // aux = start sequence
    str     x9, [x0, #ZVAL_TYPE]
    NEXT

.balign 16
op_thread_join:
    RADDR   0, 2
    ldr     w9, [x0, #ZVAL_TYPE]
    cmp     w9, #AXP_T_THREAD
    b.ne    vm_err_type
    ldr     x1, [x0, #ZVAL_PAYLOAD]
    ldr     w3, [x0, #ZVAL_AUX]
    RADDR   2, 1
    mov     x0, VCTX
    bl      axp_thread_join_vm
    cmp     x0, #0
    b.lt    vm_err_thread
    NEXT
