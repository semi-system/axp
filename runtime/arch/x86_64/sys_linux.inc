; =============================================================================
; Logical syscall dispatcher for Linux x86-64
; =============================================================================

LINUX_ENOSYS = 38

; int64 axp_sys(u64 id, a1, a2, a3, a4, a5, a6)   (System V)
; Returns the kernel result; errors are -errno.
axp_sys:
    cmp     rdi, AXP_SYS_COUNT
    jae     .nosys
    lea     rax, [axp_sys_table]
    mov     eax, dword [rax + rdi*4]        ; native syscall number
    mov     rdi, rsi
    mov     rsi, rdx
    mov     rdx, rcx
    mov     r10, r8                         ; the kernel takes r10 instead of rcx
    mov     r8, r9
    mov     r9, [rsp + 8]                   ; a6 is on the stack
    syscall
    ret
.nosys:
    mov     rax, -LINUX_ENOSYS
    ret

; Order MUST match spec/sys_ids.inc
align 4
axp_sys_table:
    dd 0        ; READ
    dd 1        ; WRITE
    dd 257      ; OPENAT
    dd 3        ; CLOSE
    dd 9        ; MMAP
    dd 11       ; MUNMAP
    dd 10       ; MPROTECT
    dd 231      ; EXIT -> exit_group
    dd 41       ; SOCKET
    dd 425      ; URING_SETUP
    dd 426      ; URING_ENTER
    dd 435      ; CLONE3
    dd 247      ; WAITID
    dd 62       ; KILL
assert ($ - axp_sys_table) / 4 = AXP_SYS_COUNT
