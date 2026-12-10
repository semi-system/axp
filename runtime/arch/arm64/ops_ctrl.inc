// =============================================================================
// Rẽ nhánh và call frame (register window)
// =============================================================================

// VIP += imm32 lệnh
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
    lsl     x2, x2, #1                      // bỏ bit dấu: +0.0 và -0.0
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
    RADDR   0, 1                            // cửa sổ mới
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
    stp     x2, x3, [VREGS]                 // R0 của callee = R[A] của caller
    ldp     VIP, VREGS, [VFP, #-FRAME_SIZE]!
    DISPATCH
.Lret_bottom:
    ldr     x4, [VCTX, #CTX_MAIN]
    cmp     x1, x4
    b.ne    .Lret_fiber_done
    ldrb    w0, [x0]                        // RET ở đáy fiber gốc = HALT
    b       vm_finish
.Lret_fiber_done:                           // fiber con kết thúc: về fiber gốc
    mov     x9, #1
    str     x9, [x1, #FIB_STATE]
    mov     x1, x4
    b       vm_resume
