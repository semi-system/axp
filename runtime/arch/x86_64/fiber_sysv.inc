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
;   Returns the sp to pass to axp_fiber_switch. entry must not return.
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
