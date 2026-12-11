// =============================================================================
// Verifier: same rules as x86_64/verify.inc. NOT a sandbox.
//
// In: x0 = image, x1 = len. Out: x0 = 0 / AXP_ERR_*. Leaf, uses only x0-x15.
// =============================================================================
axbc_verify:
    cmp     x1, #AXBC_HEADER_SIZE
    b.lo    .Lv_format
    tst     x0, #7
    b.ne    .Lv_format
    ldr     w2, [x0, #AXBC_H_MAGIC]
    movz    w3, #(AXBC_MAGIC & 0xFFFF)
    movk    w3, #(AXBC_MAGIC >> 16), lsl #16
    cmp     w2, w3
    b.ne    .Lv_format
    ldrh    w2, [x0, #AXBC_H_VERSION]
    cmp     w2, #AXBC_VERSION
    b.ne    .Lv_format

    // constant pool
    ldr     w2, [x0, #AXBC_H_CONST_OFF]
    tst     w2, #7
    b.ne    .Lv_format
    ldr     w3, [x0, #AXBC_H_CONST_COUNT]
    add     x4, x2, x3, lsl #ZVAL_SHIFT
    cmp     x4, x1
    b.hi    .Lv_format
    // code
    ldr     w2, [x0, #AXBC_H_CODE_OFF]
    tst     w2, #7
    b.ne    .Lv_format
    ldr     w3, [x0, #AXBC_H_CODE_COUNT]
    cbz     w3, .Lv_format
    add     x4, x2, x3, lsl #3
    cmp     x4, x1
    b.hi    .Lv_format
    // data
    ldr     w2, [x0, #AXBC_H_DATA_OFF]
    ldr     w3, [x0, #AXBC_H_DATA_SIZE]
    add     x4, x2, x3
    cmp     x4, x1
    b.hi    .Lv_format

    // constants: only NULL/BOOL/INT/FLOAT/STR (a file must not smuggle pointers)
    ldr     w2, [x0, #AXBC_H_CONST_OFF]
    add     x2, x0, x2
    ldr     w3, [x0, #AXBC_H_CONST_COUNT]
    ldr     w4, [x0, #AXBC_H_DATA_SIZE]
.Lv_const:
    cbz     w3, .Lv_consts_ok
    ldr     w5, [x2, #ZVAL_TYPE]
    cmp     w5, #AXP_T_STR
    b.hi    .Lv_bad
    b.ne    .Lv_const_next
    ldr     x5, [x2, #ZVAL_PAYLOAD]         // offset
    cmp     x5, x4
    b.hi    .Lv_bad
    sub     x6, x4, x5                      // remaining bytes
    ldr     w5, [x2, #ZVAL_AUX]
    cmp     x5, x6
    b.hi    .Lv_bad
.Lv_const_next:
    add     x2, x2, #ZVAL_SIZE
    sub     w3, w3, #1
    b       .Lv_const

.Lv_consts_ok:
    ldr     w2, [x0, #AXBC_H_CODE_OFF]
    add     x2, x0, x2                      // current instruction
    ldr     w8, [x0, #AXBC_H_CONST_COUNT]
    ldr     w10, [x0, #AXBC_H_CODE_COUNT]
    mov     x11, #0                         // instruction index
.Lv_code:
    ldrb    w3, [x2]                        // op
    ldrb    w4, [x2, #3]                    // C
    ldr     w5, [x2, #4]                    // imm
    cmp     w3, #AXP_OP_COUNT
    b.hs    .Lv_bad
    cmp     w3, #OP_TAG
    b.eq    .Lv_tag
    cmp     w3, #OP_GLOBAL
    b.eq    .Lv_global
    cmp     w3, #OP_LOADK
    b.eq    .Lv_loadk
    cmp     w3, #OP_JMP
    b.eq    .Lv_target
    cmp     w3, #OP_JMP_IF_FALSE
    b.eq    .Lv_target
    cmp     w3, #OP_CALL
    b.eq    .Lv_target
    cmp     w3, #OP_MAKE_FUNC
    b.eq    .Lv_target
    cmp     w3, #OP_ARENA_RESET
    b.eq    .Lv_reset
    cmp     w3, #OP_MEM_LOAD
    b.eq    .Lv_load
    cmp     w3, #OP_MEM_STORE
    b.eq    .Lv_store
    cmp     w3, #OP_FIBER_SWITCH
    b.eq    .Lv_fiber
    cmp     w3, #OP_SYSCALL
    b.eq    .Lv_syscall
    cmp     w3, #OP_FFI_CALL
    b.eq    .Lv_ffi
    cmp     w3, #OP_THREAD_START
    b.eq    .Lv_thread_start
    cmp     w3, #OP_THREAD_JOIN
    b.eq    .Lv_thread_join
    b       .Lv_next

.Lv_tag:
    cmp     w4, #1
    b.hi    .Lv_bad
    b       .Lv_next
.Lv_global:
    cmp     w4, #1
    b.hi    .Lv_bad
    cmp     w5, #AXP_GLOBAL_COUNT
    b.hs    .Lv_bad
    b       .Lv_next
.Lv_loadk:
    cmp     w5, w8
    b.hs    .Lv_bad
    b       .Lv_next
.Lv_fiber:
    cmp     w4, #AXP_FIBER_FREE
    b.hi    .Lv_bad
    cmp     w4, #AXP_FIBER_SPAWN
    b.ne    .Lv_next
.Lv_target:                                 // 0 <= i + imm < count
    add     x6, x11, w5, sxtw
    cmp     x6, x10                         // unsigned compare: also catches negatives
    b.hs    .Lv_bad
    b       .Lv_next
.Lv_reset:
    ldrb    w6, [x2, #2]
    cmp     w6, #1
    b.hi    .Lv_bad
    b       .Lv_next
.Lv_load:
    cmp     w4, #AXP_WF64
    b.eq    .Lv_next
.Lv_store:
    cmp     w4, #AXP_W8
    b.eq    .Lv_next
    cmp     w4, #AXP_W16
    b.eq    .Lv_next
    cmp     w4, #AXP_W32
    b.eq    .Lv_next
    cmp     w4, #AXP_W64
    b.eq    .Lv_next
    cmp     w4, #AXP_WZVAL
    b.eq    .Lv_next
    b       .Lv_bad
.Lv_syscall:
    cmp     w5, #AXP_SYS_COUNT
    b.hs    .Lv_bad
    cmp     w4, #AXP_SYS_MAX_ARGS
    b.hi    .Lv_bad
    b       .Lv_arg_range
.Lv_ffi:
    cmp     w5, #AXP_FFI_RET_I32
    b.hi    .Lv_bad
    cmp     w4, #AXP_FFI_MAX_ARGS
    b.hi    .Lv_bad
.Lv_arg_range:                              // B + C <= 256
    ldrb    w6, [x2, #2]
    add     w6, w6, w4
    cmp     w6, #AXP_REG_COUNT
    b.hi    .Lv_bad
    b       .Lv_next
.Lv_thread_start:
    tbnz    w5, #31, .Lv_bad
    ldrb    w6, [x2, #3]                    // C = first argument register
    add     w6, w6, w5
    cmp     w6, #AXP_REG_COUNT
    b.hi    .Lv_bad
    b       .Lv_next
.Lv_thread_join:
    cbnz    w4, .Lv_bad
    cbnz    w5, .Lv_bad
.Lv_next:
    add     x2, x2, #AXP_INS_SIZE
    add     x11, x11, #1
    cmp     x11, x10
    b.lo    .Lv_code

    // the last instruction must end control flow so IP cannot run off the end
    ldurb   w3, [x2, #-AXP_INS_SIZE]
    cmp     w3, #OP_HALT
    b.eq    .Lv_ok
    cmp     w3, #OP_JMP
    b.eq    .Lv_ok
    cmp     w3, #OP_RET
    b.ne    .Lv_bad
.Lv_ok:
    mov     x0, #0
    ret
.Lv_format:
    mov     x0, #AXP_ERR_FORMAT
    ret
.Lv_bad:
    mov     x0, #AXP_ERR_VERIFY
    ret
