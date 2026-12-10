; =============================================================================
; Fiber
;   1. Fiber của VM: chỉ tráo IP / cửa sổ thanh ghi / FP (OP_FIBER_SWITCH).
;   2. Fiber native: tráo thanh ghi callee-saved và stack (cho code JIT/host).
; =============================================================================

; fiber* vm_fiber_new(u64 frames, u64 regs)   -> 0 nếu thất bại
vm_fiber_new:
    push    r12
    push    r13
    push    rbp
    mov     r12, rdi
    shl     r12, 4                          ; byte cho frame (FRAME_SIZE = 16)
    mov     r13, rsi
    shl     r13, ZVAL_SHIFT                 ; byte cho thanh ghi
    lea     rdi, [r12 + r13 + FIB_SIZE]
    call    vm_arena_new
    test    rax, rax
    jz      .done
    mov     rbp, [rax + ARENA_BASE]         ; struct fiber nằm đầu arena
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
    movzx   eax, byte [VM_IP + 3]           ; chế độ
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
    movups  [rdx], xmm0                     ; R0 của fiber mới
    OPERAND edx, 1
    mov     [VM_REGS + rdx], rax
    mov     qword [VM_REGS + rdx + ZVAL_TYPE], AXP_T_FIBER
    NEXT

.swap:
    OPERAND eax, 2
    cmp     dword [VM_REGS + rax + ZVAL_TYPE], AXP_T_FIBER
    jne     vm_err_type
    mov     rdx, [VM_REGS + rax]            ; đích
    cmp     qword [rdx + FIB_STATE], 0
    jne     vm_err_fiber
    mov     rsi, [VM_CTX + CTX_CUR]
    cmp     rdx, rsi
    je      .same
    OPERAND eax, 1
    movups  xmm0, [VM_REGS + rax]           ; giá trị gửi đi
    add     rax, VM_REGS
    mov     [rsi + FIB_RESUME], rax
    lea     rax, [VM_IP + AXP_INS_SIZE]
    mov     [rsi + FIB_IP], rax
    mov     [rsi + FIB_REGS], VM_REGS
    mov     [rsi + FIB_FP], VM_FP
    jmp     vm_resume
.same:
    NEXT

; rdx = fiber đích, xmm0 = giá trị gửi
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

; --- Fiber native ------------------------------------------------------------

; void axp_fiber_switch(void** save_sp, void* load_sp)
axp_fiber_switch:
    push    rbp
    push    rbx
    push    r12
    push    r13
    push    r14
    push    r15
    mov     [rdi], rsp
    mov     rsp, rsi
    pop     r15
    pop     r14
    pop     r13
    pop     r12
    pop     rbx
    pop     rbp
    ret

; void* axp_fiber_make(void* stack_top, void (*entry)(void*), void* arg)
;   Trả sp để đưa vào axp_fiber_switch. entry không được return.
axp_fiber_make:
    and     rdi, -16
    lea     rax, [rdi - 56]
    mov     qword [rax + 0], 0              ; r15
    mov     qword [rax + 8], 0              ; r14
    mov     [rax + 16], rdx                 ; r13 = arg
    mov     [rax + 24], rsi                 ; r12 = entry
    mov     qword [rax + 32], 0             ; rbx
    mov     qword [rax + 40], 0             ; rbp
    lea     rcx, [axp_fiber_trampoline]
    mov     [rax + 48], rcx
    ret

axp_fiber_trampoline:
    mov     rdi, r13
    call    r12
    ud2
