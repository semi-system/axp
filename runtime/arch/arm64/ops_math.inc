// =============================================================================
// Unboxed arithmetic and comparisons
// =============================================================================

// x0 = &R[A], x1 = &R[B], x2 = &R[C]
.macro OPERANDS3
    RADDR   0, 1
    RADDR   1, 2
    RADDR   2, 3
.endm

.macro I64_OP name, instr
.balign 16
\name:
    OPERANDS3
    ldr     x3, [x1]
    ldr     x4, [x2]
    \instr  x3, x3, x4
    str     x3, [x0]
    SETTYPE x0, AXP_T_INT
    NEXT
.endm

I64_OP op_add_i64, add
I64_OP op_sub_i64, sub
I64_OP op_mul_i64, mul

.balign 16
op_div_i64:
    OPERANDS3
    ldr     x3, [x1]
    ldr     x4, [x2]
    cbz     x4, vm_err_div0
    sdiv    x3, x3, x4                      // INT64_MIN / -1 = INT64_MIN, no trap
    str     x3, [x0]
    SETTYPE x0, AXP_T_INT
    NEXT

.macro F64_OP name, instr
.balign 16
\name:
    OPERANDS3
    ldr     d0, [x1]
    ldr     d1, [x2]
    \instr  d0, d0, d1
    str     d0, [x0]
    SETTYPE x0, AXP_T_FLOAT
    NEXT
.endm

F64_OP op_add_f64, fadd
F64_OP op_sub_f64, fsub
F64_OP op_mul_f64, fmul
F64_OP op_div_f64, fdiv

// d<d> = f64 value of the zval at x<src> (INT is converted)
.macro LOAD_AS_F64 d, src
    ldr     w9, [x\src, #ZVAL_TYPE]
    ldr     x10, [x\src]
    cmp     w9, #AXP_T_FLOAT
    fmov    d\d, x10
    b.eq    .Lisfloat\@
    scvtf   d\d, x10
.Lisfloat\@:
.endm

// Conditions after fcmp are chosen so that NaN yields false
.macro CMP_OP name, cond_int, cond_flt
.balign 16
\name:
    OPERANDS3
    ldr     w3, [x1, #ZVAL_TYPE]
    ldr     w4, [x2, #ZVAL_TYPE]
    cmp     w3, #AXP_T_FLOAT
    ccmp    w4, #AXP_T_FLOAT, #4, ne        // Z=1 if either side is FLOAT
    b.eq    .Lfloat\@
    ldr     x3, [x1]
    ldr     x4, [x2]
    cmp     x3, x4
    cset    w3, \cond_int
    b       .Lstore\@
.Lfloat\@:
    LOAD_AS_F64 0, 1
    LOAD_AS_F64 1, 2
    fcmp    d0, d1
    cset    w3, \cond_flt
.Lstore\@:
    str     x3, [x0]
    SETTYPE x0, AXP_T_BOOL
    NEXT
.endm

CMP_OP op_cmp_eq, eq, eq
CMP_OP op_cmp_lt, lt, mi
CMP_OP op_cmp_le, le, ls

.balign 16
op_mod_i64:
    OPERANDS3
    ldr     x3, [x1]
    ldr     x4, [x2]
    cbz     x4, vm_err_div0
    sdiv    x5, x3, x4
    msub    x3, x5, x4, x3                  // INT64_MIN % -1 = 0
    str     x3, [x0]
    SETTYPE x0, AXP_T_INT
    NEXT

I64_OP op_and_i64, and
I64_OP op_or_i64, orr
I64_OP op_xor_i64, eor
I64_OP op_shl_i64, lsl                      // register shifts use the count modulo 64
I64_OP op_shr_i64, lsr
I64_OP op_sar_i64, asr

.balign 16
op_i2f:
    RADDR   0, 1
    RADDR   1, 2
    ldr     x2, [x1]
    scvtf   d0, x2
    str     d0, [x0]
    SETTYPE x0, AXP_T_FLOAT
    NEXT

.balign 16
op_f2i:
    RADDR   0, 1
    RADDR   1, 2
    ldr     d0, [x1]
    fcvtzs  x2, d0                          // saturates, NaN -> 0
    str     x2, [x0]
    SETTYPE x0, AXP_T_INT
    NEXT
