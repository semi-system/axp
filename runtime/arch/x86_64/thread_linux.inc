THREAD_STACK_SIZE = 1048576
THREAD_GUARD_SIZE = 65536                   ; covers every supported page size
THREAD_MAP_SIZE   = THREAD_STACK_SIZE + THREAD_GUARD_SIZE
THREAD_CLONE_FLAGS = 0x00350F00

; Linux clone keeps the worker in the VM's address space but gives it a new stack.
axp_thread_start_native:
    push    r12
    mov     r12, rdi
    mov     eax, 9                          ; mmap
    xor     edi, edi
    mov     esi, THREAD_MAP_SIZE
    mov     edx, 3                          ; PROT_READ | PROT_WRITE
    mov     r10d, 0x22                      ; MAP_PRIVATE | MAP_ANONYMOUS
    mov     r8, -1
    xor     r9d, r9d
    syscall
    cmp     rax, -4095
    jae     .thread_start_failed
    mov     [r12 + THREAD_OS_STACK], rax
    mov     rdi, rax
    mov     esi, THREAD_GUARD_SIZE
    xor     edx, edx                        ; PROT_NONE
    mov     eax, 10                         ; mprotect
    syscall
    test    rax, rax
    js      .thread_clone_failed
    mov     rsi, [r12 + THREAD_OS_STACK]
    add     rsi, THREAD_MAP_SIZE
    and     rsi, -16
    mov     eax, 56                         ; clone
    mov     edi, THREAD_CLONE_FLAGS
    lea     rdx, [r12 + THREAD_OS_ID]       ; parent_tid
    mov     r10, rdx                        ; child-cleared tid
    xor     r8d, r8d                        ; no TLS change
    syscall
    test    rax, rax
    js      .thread_clone_failed
    jz      .thread_child
    xor     eax, eax
    pop     r12
    ret
.thread_child:
    mov     rdi, r12
    call    axp_thread_entry_sysv
    xor     edi, edi
    mov     eax, 60                         ; exit this thread, not the process
    syscall
    ud2
.thread_clone_failed:
    mov     rdi, [r12 + THREAD_OS_STACK]
    mov     esi, THREAD_MAP_SIZE
    mov     eax, 11                         ; munmap
    syscall
    mov     qword [r12 + THREAD_OS_STACK], 0
.thread_start_failed:
    mov     rax, -1
    pop     r12
    ret

axp_thread_join_native:
    push    r12
    mov     r12, rdi
.thread_futex_wait:
    cmp     dword [r12 + THREAD_OS_ID], 0
    je      .thread_futex_done
    mov     eax, 202                        ; futex
    lea     rdi, [r12 + THREAD_OS_ID]
    xor     esi, esi                        ; FUTEX_WAIT
    mov     edx, dword [r12 + THREAD_OS_ID]
    xor     r10d, r10d                      ; no timeout
    syscall
    test    rax, rax
    jz      .thread_futex_wait
    cmp     rax, -4                         ; EINTR
    je      .thread_futex_wait
    cmp     rax, -11                        ; EAGAIN: child cleared tid before wait
    je      .thread_futex_wait
    js      .thread_join_failed
    jmp     .thread_futex_wait
.thread_futex_done:
    mov     rdi, [r12 + THREAD_OS_STACK]
    test    rdi, rdi
    jz      .thread_join_ok
    mov     esi, THREAD_MAP_SIZE
    mov     eax, 11                         ; munmap
    syscall
    test    rax, rax
    js      .thread_join_failed
    mov     qword [r12 + THREAD_OS_STACK], 0
.thread_join_ok:
    xor     eax, eax
    pop     r12
    ret
.thread_join_failed:
    mov     rax, -1
    pop     r12
    ret
