; =============================================================================
; x86-64 HAL: VM register allocation
; All are callee-saved (System V) and survive syscalls and FFI
; =============================================================================

VM_JT       equ r12         ; Jump Table
VM_IP       equ r13         ; bytecode instruction pointer
VM_REGS     equ r14         ; current register window
VM_ARENA    equ r15         ; root arena of the VM
VM_CTX      equ rbx         ; VM context
VM_FP       equ rbp         ; next free call-frame slot

; Jump to the handler of the instruction at VM_IP
macro DISPATCH
{
    movzx   ecx, byte [VM_IP]
    jmp     qword [VM_JT + rcx*8]
}

; Advance to the next instruction
macro NEXT
{
    add     VM_IP, AXP_INS_SIZE
    DISPATCH
}

; reg = byte offset of the operand zval at [VM_IP + pos]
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
