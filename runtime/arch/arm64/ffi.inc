// =============================================================================
// AAPCS64 FFI gate. No global state, so it is callable from any thread.
// =============================================================================

.equ FFI_INT_AREA, AXP_FFI_MAX_ARGS * 8     // [0 .. FFI_INT_AREA) = spilled arguments
.equ FFI_FP_AREA,  FFI_INT_AREA + 8 * 8     // 8 slots for x0-x7
.equ FFI_FRAME,    FFI_FP_AREA + 8 * 8      // 8 slots for d0-d7
.if FFI_FRAME % 16
    .error "FFI_FRAME must be 16-byte aligned"
.endif

// u64 __axp_ffi(void* fn, const zval* args, u64 nargs, u64 ret_kind)
//   FLOAT -> d0-d7, everything else -> x0-x7 (payload), overflow goes on the stack.
//   Returns the bit pattern of the return value.
FUNC __axp_ffi
    stp     x29, x30, [sp, #-48]!
    mov     x29, sp
    stp     x19, x20, [sp, #16]
    str     x21, [sp, #32]
    mov     x19, x3                         // ret_kind
    sub     sp, sp, #FFI_FRAME
    mov     x9, #AXP_FFI_MAX_ARGS
    cmp     x2, x9
    csel    x2, x2, x9, ls
    mov     x9, #0
1:  str     xzr, [sp, x9]
    add     x9, x9, #8
    cmp     x9, #FFI_FRAME
    b.lo    1b

    mov     x16, x0                         // fn
    mov     x20, #0                         // integer registers used
    mov     x21, #0                         // FP registers used
    mov     x10, #0                         // stack slots used
    add     x11, sp, #FFI_INT_AREA
    add     x12, sp, #FFI_FP_AREA
2:  cbz     x2, 6f
    ldr     x13, [x1]
    ldr     w14, [x1, #ZVAL_TYPE]
    cmp     w14, #AXP_T_FLOAT
    b.eq    3f
    cmp     x20, #8
    b.hs    4f
    str     x13, [x11, x20, lsl #3]
    add     x20, x20, #1
    b       5f
3:  cmp     x21, #8
    b.hs    4f
    str     x13, [x12, x21, lsl #3]
    add     x21, x21, #1
    b       5f
4:  str     x13, [sp, x10, lsl #3]
    add     x10, x10, #1
5:  add     x1, x1, #ZVAL_SIZE
    sub     x2, x2, #1
    b       2b

6:  ldp     d0, d1, [x12, #0]
    ldp     d2, d3, [x12, #16]
    ldp     d4, d5, [x12, #32]
    ldp     d6, d7, [x12, #48]
    ldp     x0, x1, [x11, #0]
    ldp     x2, x3, [x11, #16]
    ldp     x4, x5, [x11, #32]
    ldp     x6, x7, [x11, #48]
    blr     x16

    cmp     x19, #AXP_FFI_RET_F64
    b.eq    7f
    cmp     x19, #AXP_FFI_RET_I32
    b.ne    8f
    sxtw    x0, w0
    b       8f
7:  fmov    x0, d0
8:  mov     sp, x29
    ldp     x19, x20, [sp, #16]
    ldr     x21, [sp, #32]
    ldp     x29, x30, [sp], #48
    ret

.balign 16
op_ffi_call:
    RADDR   0, 1
    ldr     x0, [x0]                        // function address
    cbz     x0, vm_err_type
    RADDR   1, 2
    ldrb    w2, [VIP, #3]
    ldr     w3, [VIP, #4]
    bl      __axp_ffi
    RADDR   1, 1
    str     x0, [x1]
    ldr     w2, [VIP, #4]
    mov     x3, #AXP_T_INT
    mov     x4, #AXP_T_FLOAT
    cmp     w2, #AXP_FFI_RET_F64
    csel    x3, x4, x3, eq
    str     x3, [x1, #ZVAL_TYPE]
    NEXT
