; =============================================================================
; HAL x86-64: phân bổ thanh ghi VM
; Tất cả đều là callee-saved (System V), sống sót qua syscall và FFI
; =============================================================================

VM_JT       equ r12         ; Jump Table
VM_IP       equ r13         ; con trỏ lệnh bytecode
VM_REGS     equ r14         ; cửa sổ thanh ghi hiện tại
VM_ARENA    equ r15         ; arena gốc của VM
VM_CTX      equ rbx         ; VM context
VM_FP       equ rbp         ; ô call frame trống kế tiếp

; Nhảy tới handler của lệnh tại VM_IP
macro DISPATCH
{
    movzx   ecx, byte [VM_IP]
    jmp     qword [VM_JT + rcx*8]
}

; Sang lệnh kế tiếp
macro NEXT
{
    add     VM_IP, AXP_INS_SIZE
    DISPATCH
}

; reg = offset (byte) của zval ứng với toán hạng tại [VM_IP + pos]
macro OPERAND reg32, pos
{
    movzx   reg32, byte [VM_IP + pos]
    shl     reg32, ZVAL_SHIFT
}

; rax = A, r8 = B, r9 = C
macro OPERANDS3
{
    OPERAND eax, 1
    OPERAND r8d, 2
    OPERAND r9d, 3
}
