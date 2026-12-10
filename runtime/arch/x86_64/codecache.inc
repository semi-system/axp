; =============================================================================
; W^X code cache: allocate RW pages, write the code, then switch to RX.
; =============================================================================

; void* axp_code_alloc(u64 len)   -> RW pages, 0 on failure
axp_code_alloc:
    mov     rdx, rdi                        ; a2 = len
    mov     rdi, AXP_SYS_MMAP
    xor     esi, esi
    mov     rcx, PROT_RW
    mov     r8, MAP_PRIVATE_ANON
    mov     r9, -1
    push    0
    call    axp_sys
    add     rsp, 8
    cmp     rax, -4095
    jb      .done
    xor     eax, eax
.done:
    ret

; int64 axp_code_seal(void* p, u64 len)   RW -> RX
axp_code_seal:
    mov     rdx, rsi
    mov     rsi, rdi
    mov     rdi, AXP_SYS_MPROTECT
    mov     rcx, PROT_RX
    jmp     axp_sys

; int64 axp_code_free(void* p, u64 len)
axp_code_free:
    mov     rdx, rsi
    mov     rsi, rdi
    mov     rdi, AXP_SYS_MUNMAP
    jmp     axp_sys
