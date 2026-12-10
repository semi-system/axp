; --- Fiber native (Windows x64) ----------------------------------------------
; Must preserve RBP, RBX, R12-R15, XMM6-15 and the stack limits in the TEB.
; (RDI and RSI are pushed on the fiber's own stack by the thunks in boundary_win64.inc.)

TEB_STACK_BASE  = 0x8
TEB_STACK_LIMIT = 0x10
TEB_DEALLOC     = 0x1478
XMM_AREA        = 10 * 16
NATIVE_FRAME    = XMM_AREA + 80             ; 3 TEB slots, 6 registers, return address

; void axp_fiber_switch(void** save_sp, void* load_sp)
axp_fiber_switch:
    push    rbp
    push    rbx
    push    r12
    push    r13
    push    r14
    push    r15
    push    qword [gs:TEB_STACK_BASE]
    push    qword [gs:TEB_STACK_LIMIT]
    push    qword [gs:TEB_DEALLOC]
    sub     rsp, XMM_AREA
    movups  [rsp + 0], xmm6
    movups  [rsp + 16], xmm7
    movups  [rsp + 32], xmm8
    movups  [rsp + 48], xmm9
    movups  [rsp + 64], xmm10
    movups  [rsp + 80], xmm11
    movups  [rsp + 96], xmm12
    movups  [rsp + 112], xmm13
    movups  [rsp + 128], xmm14
    movups  [rsp + 144], xmm15
    mov     [rdi], rsp
    mov     rsp, rsi
    movups  xmm6, [rsp + 0]
    movups  xmm7, [rsp + 16]
    movups  xmm8, [rsp + 32]
    movups  xmm9, [rsp + 48]
    movups  xmm10, [rsp + 64]
    movups  xmm11, [rsp + 80]
    movups  xmm12, [rsp + 96]
    movups  xmm13, [rsp + 112]
    movups  xmm14, [rsp + 128]
    movups  xmm15, [rsp + 144]
    add     rsp, XMM_AREA
    pop     qword [gs:TEB_DEALLOC]
    pop     qword [gs:TEB_STACK_LIMIT]
    pop     qword [gs:TEB_STACK_BASE]
    pop     r15
    pop     r14
    pop     r13
    pop     r12
    pop     rbx
    pop     rbp
    ret

; void* axp_fiber_make(void* stack_top, void (*entry)(void*), void* arg)
axp_fiber_make:
    and     rdi, -16
    lea     rax, [rdi - NATIVE_FRAME]
    xor     ecx, ecx
.clear:
    mov     qword [rax + rcx], 0            ; dealloc, limit = 0: never probe
    add     rcx, 8
    cmp     rcx, NATIVE_FRAME
    jb      .clear
    mov     [rax + XMM_AREA + 16], rdi      ; StackBase
    mov     [rax + XMM_AREA + 40], rdx      ; r13 = arg
    mov     [rax + XMM_AREA + 48], rsi      ; r12 = entry
    lea     rcx, [axp_fiber_trampoline]
    mov     [rax + XMM_AREA + 72], rcx
    ret

axp_fiber_trampoline:                       ; entry follows the Microsoft convention
    mov     rcx, r13
    sub     rsp, 32
    call    r12
    int3
