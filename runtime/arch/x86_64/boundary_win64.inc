; =============================================================================
; Host -> core boundary: Microsoft x64 to System V.
; The core only clobbers RDI and RSI among Microsoft's callee-saved registers
; (XMM6-15 are untouched; FFI callees and Windows APIs preserve them).
; =============================================================================

macro WIN_THUNK name, target
{
align 16
name:
    push    rdi
    push    rsi
    sub     rsp, 24                         ; [rsp] = 7th argument, 16-byte aligned
    mov     rax, [rsp + 96]                 ; a7
    mov     [rsp], rax
    mov     rdi, rcx
    mov     rsi, rdx
    mov     rdx, r8
    mov     rcx, r9
    mov     r8, [rsp + 80]                  ; a5
    mov     r9, [rsp + 88]                  ; a6
    call    target
    add     rsp, 24
    pop     rsi
    pop     rdi
    ret
}

WIN_THUNK w_ffi,            __axp_ffi
WIN_THUNK w_arena_alloc,    axp_arena_alloc
WIN_THUNK w_arena_create,   axp_arena_create
WIN_THUNK w_arena_destroy,  axp_arena_destroy
WIN_THUNK w_arena_reset,    axp_arena_reset
WIN_THUNK w_code_alloc,     axp_code_alloc
WIN_THUNK w_code_free,      axp_code_free
WIN_THUNK w_code_seal,      axp_code_seal
WIN_THUNK w_fiber_make,     axp_fiber_make
WIN_THUNK w_fiber_switch,   axp_fiber_switch
WIN_THUNK w_sys,            axp_sys
WIN_THUNK w_uring_close,    axp_uring_close
WIN_THUNK w_uring_init,     axp_uring_init
WIN_THUNK w_uring_submit,   axp_uring_submit
WIN_THUNK w_uring_wait,     axp_uring_wait
WIN_THUNK w_vm_run,         axp_vm_run
WIN_THUNK w_vm_run_ex,      axp_vm_run_ex
WIN_THUNK w_vm_run_at,      axp_vm_run_at
WIN_THUNK w_vm_run_func,    axp_vm_run_func
