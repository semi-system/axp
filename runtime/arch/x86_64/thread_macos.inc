; libSystem pthreads provide the platform TLS required by arbitrary FFI calls.
axp_thread_start_native:
    push    r12
    sub     rsp, 32
    mov     r12, rdi
    lea     rdi, [r12 + THREAD_OS_HANDLE]
    xor     esi, esi                        ; default attributes
    lea     rdx, [axp_thread_entry_sysv]
    mov     rcx, r12
    call    pthread_create
    test    eax, eax
    jnz     .thread_start_failed
    xor     eax, eax
    add     rsp, 32
    pop     r12
    ret
.thread_start_failed:
    mov     rax, -1
    add     rsp, 32
    pop     r12
    ret

axp_thread_join_native:
    push    r12
    sub     rsp, 32
    mov     r12, rdi
    mov     rdi, [r12 + THREAD_OS_HANDLE]
    xor     esi, esi                        ; discard pthread return value
    call    pthread_join
    test    eax, eax
    jnz     .thread_join_failed
    mov     qword [r12 + THREAD_OS_HANDLE], 0
    xor     eax, eax
    add     rsp, 32
    pop     r12
    ret
.thread_join_failed:
    mov     rax, -1
    add     rsp, 32
    pop     r12
    ret
