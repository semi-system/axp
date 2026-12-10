; =============================================================================
; Fiber
;   1. VM fibers: only swap IP / register window / FP (OP_FIBER_SWITCH).
;   2. Native fibers: swap callee-saved registers and the stack (for JIT code / hosts).
; =============================================================================

; fiber* vm_fiber_new(u64 frames, u64 regs)   -> 0 on failure
vm_fiber_new:
    push    r12
    push    r13
    push    rbp
    mov     r12, rdi
    shl     r12, 4                          ; bytes for frames (FRAME_SIZE = 16)
    mov     r13, rsi
    shl     r13, ZVAL_SHIFT                 ; bytes for registers
    lea     rdi, [r12 + r13 + FIB_SIZE]
    call    vm_arena_new
    test    rax, rax
    jz      .done
    mov     rbp, [rax + ARENA_BASE]         ; the fiber struct sits at the start of the arena
    lea     rdx, [rbp + FIB_SIZE]
    mov     [rbp + FIB_FRAME_BASE], rdx
    mov     [rbp + FIB_FP], rdx
    add     rdx, r12
    mov     [rbp + FIB_FRAME_END], rdx
    mov     [rbp + FIB_REGS], rdx
    add     rdx, r13
    mov     [rbp + FIB_REG_END], rdx
    mov     rax, rbp
.done:
    pop     rbp
    pop     r13
    pop     r12
    ret

align 16
op_fiber_switch:
    movzx   eax, byte [VM_IP + 3]           ; mode
    cmp     eax, AXP_FIBER_SWAP
    je      .swap
    cmp     eax, AXP_FIBER_SPAWN
    je      .spawn
    cmp     eax, AXP_FIBER_SELF
    je      .self

    ; AXP_FIBER_FREE
    OPERAND eax, 2
    cmp     dword [VM_REGS + rax + ZVAL_TYPE], AXP_T_FIBER
    jne     vm_err_type
    mov     rdi, [VM_REGS + rax]
    cmp     rdi, [VM_CTX + CTX_CUR]
    je      vm_err_fiber
    cmp     rdi, [VM_CTX + CTX_MAIN]
    je      vm_err_fiber
    mov     qword [VM_REGS + rax], 0
    mov     qword [VM_REGS + rax + ZVAL_TYPE], AXP_T_NULL
    sub     rdi, ARENA_HEADER_SIZE
    call    vm_arena_free
    NEXT

.self:
    OPERAND eax, 1
    mov     rdx, [VM_CTX + CTX_CUR]
    mov     [VM_REGS + rax], rdx
    mov     qword [VM_REGS + rax + ZVAL_TYPE], AXP_T_FIBER
    NEXT

.spawn:
    mov     edi, FIBER_FRAMES
    mov     esi, FIBER_REGS
    call    vm_fiber_new
    test    rax, rax
    jz      vm_err_nomem
    movsxd  rdx, dword [VM_IP + 4]
    lea     rdx, [VM_IP + rdx*8]
    mov     [rax + FIB_IP], rdx
    OPERAND edx, 2
    movups  xmm0, [VM_REGS + rdx]
    mov     rdx, [rax + FIB_REGS]
    movups  [rdx], xmm0                     ; R0 of the new fiber
    OPERAND edx, 1
    mov     [VM_REGS + rdx], rax
    mov     qword [VM_REGS + rdx + ZVAL_TYPE], AXP_T_FIBER
    NEXT

.swap:
    OPERAND eax, 2
    cmp     dword [VM_REGS + rax + ZVAL_TYPE], AXP_T_FIBER
    jne     vm_err_type
    mov     rdx, [VM_REGS + rax]            ; target
    cmp     qword [rdx + FIB_STATE], 0
    jne     vm_err_fiber
    mov     rsi, [VM_CTX + CTX_CUR]
    cmp     rdx, rsi
    je      .same
    OPERAND eax, 1
    movups  xmm0, [VM_REGS + rax]           ; value being sent
    add     rax, VM_REGS
    mov     [rsi + FIB_RESUME], rax
    lea     rax, [VM_IP + AXP_INS_SIZE]
    mov     [rsi + FIB_IP], rax
    mov     [rsi + FIB_REGS], VM_REGS
    mov     [rsi + FIB_FP], VM_FP
    jmp     vm_resume
.same:
    NEXT

; rdx = target fiber, xmm0 = value being sent
vm_resume:
    mov     [VM_CTX + CTX_CUR], rdx
    mov     VM_IP, [rdx + FIB_IP]
    mov     VM_REGS, [rdx + FIB_REGS]
    mov     VM_FP, [rdx + FIB_FP]
    mov     rax, [rdx + FIB_RESUME]
    test    rax, rax
    jz      .fresh
    movups  [rax], xmm0
.fresh:
    DISPATCH

