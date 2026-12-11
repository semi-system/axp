; Internal helpers use the System V ABI; Windows APIs use the Microsoft ABI.
axp_thread_start_native:
    push    r12
    sub     rsp, 48
    mov     r12, rdi
    xor     ecx, ecx                        ; default security attributes
    mov     edx, 65536                      ; 64 KiB initial commit (axp_sys uses >2 KiB locals)
    lea     r8, [axp_thread_entry_win64]
    mov     r9, r12
    mov     qword [rsp + 32], 0             ; creation flags
    lea     rax, [r12 + THREAD_OS_ID]
    mov     [rsp + 40], rax
    call    [CreateThread]
    test    rax, rax
    jz      .thread_start_failed
    mov     [r12 + THREAD_OS_HANDLE], rax
    xor     eax, eax
    add     rsp, 48
    pop     r12
    ret
.thread_start_failed:
    mov     rax, -1
    add     rsp, 48
    pop     r12
    ret

axp_thread_join_native:
    push    r12
    sub     rsp, 32
    mov     r12, rdi
    mov     rcx, [r12 + THREAD_OS_HANDLE]
    mov     edx, -1                         ; INFINITE
    call    [WaitForSingleObject]
    test    eax, eax                        ; WAIT_OBJECT_0
    jnz     .thread_join_failed
    mov     rcx, [r12 + THREAD_OS_HANDLE]
    call    [CloseHandle]
    test    eax, eax
    jz      .thread_join_failed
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

axp_thread_entry_win64:
    push    rdi
    push    rsi
    sub     rsp, 40
    mov     rdi, rcx
    call    axp_thread_entry_sysv
    add     rsp, 40
    pop     rsi
    pop     rdi
    ret
