; =============================================================================
; Unboxed arithmetic and comparisons
; =============================================================================

macro I64_OP name, instr
{
align 16
name:
    OPERANDS3
    mov     rdx, [VM_REGS + r8]
    instr   rdx, [VM_REGS + r9]
    mov     [VM_REGS + rax], rdx
    mov     qword [VM_REGS + rax + ZVAL_TYPE], AXP_T_INT
    NEXT
}

I64_OP op_add_i64, add
I64_OP op_sub_i64, sub
I64_OP op_mul_i64, imul

align 16
op_div_i64:
    OPERAND r10d, 1
    OPERAND r8d, 2
    OPERAND r9d, 3
    mov     rax, [VM_REGS + r8]
    mov     rcx, [VM_REGS + r9]
    test    rcx, rcx
    jz      vm_err_div0
    cmp     rcx, -1                         ; INT64_MIN / -1 makes the CPU raise #DE
    jne     .divide
    neg     rax
    jmp     .store
.divide:
    cqo
    idiv    rcx
.store:
    mov     [VM_REGS + r10], rax
    mov     qword [VM_REGS + r10 + ZVAL_TYPE], AXP_T_INT
    NEXT

macro F64_OP name, instr
{
align 16
name:
    OPERANDS3
    movsd   xmm0, qword [VM_REGS + r8]
    instr   xmm0, qword [VM_REGS + r9]
    movsd   qword [VM_REGS + rax], xmm0
    mov     qword [VM_REGS + rax + ZVAL_TYPE], AXP_T_FLOAT
    NEXT
}

F64_OP op_add_f64, addsd
F64_OP op_sub_f64, subsd
F64_OP op_mul_f64, mulsd
F64_OP op_div_f64, divsd

; xmm = f64 value of the zval at offset (INT is converted)
macro LOAD_AS_F64 xmm, off
{
    local isfloat, done
    cmp     dword [VM_REGS + off + ZVAL_TYPE], AXP_T_FLOAT
    je      isfloat
    cvtsi2sd xmm, qword [VM_REGS + off]
    jmp     done
isfloat:
    movsd   xmm, qword [VM_REGS + off]
done:
}

; set_int: setcc for signed integers; set_flt: setcc after ucomisd lhs, rhs
; ordered = 1: the result must be false with NaN (ucomisd sets PF)
macro CMP_OP name, set_int, set_flt, lhs, rhs, ordered
{
local float_path, store
align 16
name:
    OPERANDS3
    cmp     dword [VM_REGS + r8 + ZVAL_TYPE], AXP_T_FLOAT
    je      float_path
    cmp     dword [VM_REGS + r9 + ZVAL_TYPE], AXP_T_FLOAT
    je      float_path
    mov     rdx, [VM_REGS + r8]
    cmp     rdx, [VM_REGS + r9]
    set_int dl
    jmp     store
float_path:
    LOAD_AS_F64 xmm0, r8
    LOAD_AS_F64 xmm1, r9
    ucomisd lhs, rhs
    set_flt dl
if ordered
    setnp   cl
    and     dl, cl
end if
store:
    movzx   edx, dl
    mov     [VM_REGS + rax], rdx
    mov     qword [VM_REGS + rax + ZVAL_TYPE], AXP_T_BOOL
    NEXT
}

CMP_OP op_cmp_eq, sete,  sete,  xmm0, xmm1, 1
CMP_OP op_cmp_lt, setl,  seta,  xmm1, xmm0, 0       ; b < c  <=>  c > b
CMP_OP op_cmp_le, setle, setae, xmm1, xmm0, 0

align 16
op_mod_i64:
    OPERAND r10d, 1
    OPERAND r8d, 2
    OPERAND r9d, 3
    mov     rax, [VM_REGS + r8]
    mov     rcx, [VM_REGS + r9]
    test    rcx, rcx
    jz      vm_err_div0
    xor     edx, edx                        ; x % -1 = 0 (idiv would raise #DE)
    cmp     rcx, -1
    je      .store
    cqo
    idiv    rcx
.store:
    mov     [VM_REGS + r10], rdx
    mov     qword [VM_REGS + r10 + ZVAL_TYPE], AXP_T_INT
    NEXT

I64_OP op_and_i64, and
I64_OP op_or_i64, or
I64_OP op_xor_i64, xor

macro SHIFT_OP name, instr
{
align 16
name:
    OPERANDS3
    mov     rcx, [VM_REGS + r9]
    mov     rdx, [VM_REGS + r8]
    instr   rdx, cl
    mov     [VM_REGS + rax], rdx
    mov     qword [VM_REGS + rax + ZVAL_TYPE], AXP_T_INT
    NEXT
}

SHIFT_OP op_shl_i64, shl
SHIFT_OP op_shr_i64, shr
SHIFT_OP op_sar_i64, sar

align 16
op_i2f:
    OPERAND eax, 1
    OPERAND edx, 2
    cvtsi2sd xmm0, qword [VM_REGS + rdx]
    movsd   qword [VM_REGS + rax], xmm0
    mov     qword [VM_REGS + rax + ZVAL_TYPE], AXP_T_FLOAT
    NEXT

; cvttsd2si returns INT64_MIN for NaN and overflow; match ARM64 (0 / saturate)
align 16
op_f2i:
    OPERAND eax, 1
    OPERAND edx, 2
    movsd   xmm0, qword [VM_REGS + rdx]
    xor     edx, edx
    ucomisd xmm0, xmm0
    jp      .store                          ; NaN -> 0
    cvttsd2si rdx, xmm0
    mov     rcx, 0x8000000000000000
    cmp     rdx, rcx
    jne     .store
    pxor    xmm1, xmm1
    ucomisd xmm0, xmm1
    jbe     .store
    dec     rdx                             ; positive overflow -> INT64_MAX
.store:
    mov     [VM_REGS + rax], rdx
    mov     qword [VM_REGS + rax + ZVAL_TYPE], AXP_T_INT
    NEXT
