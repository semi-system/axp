; Shared worker VM bookkeeping. The platform include provides:
;   axp_thread_start_native(record) -> 0 / negative error
;   axp_thread_join_native(record)  -> 0 / negative error

axp_thread_spawn_vm:
    push    rbx
    push    rbp
    push    r12
    push    r13
    push    r14
    push    r15
    sub     rsp, 8
    mov     rbx, rdi                        ; VM context (= VM_CTX)
    mov     r12, r8                         ; first argument register
    mov     r14, rdx                        ; register window
    mov     r15, rcx                        ; function entry
    mov     rbp, r9                         ; argument count

    mov     r13, [rbx + CTX_THREADS]        ; reuse a joined record
.thread_find_free:
    test    r13, r13
    jz      .thread_new_record
    cmp     qword [r13 + THREAD_JOINED], 0
    jne     .thread_have_record
    mov     r13, [r13 + THREAD_NEXT]
    jmp     .thread_find_free
.thread_new_record:
    mov     edi, THREAD_RECORD_SIZE
    call    vm_arena_new
    test    rax, rax
    jz      .thread_nomem
    mov     rdi, rax
    mov     esi, THREAD_RECORD_SIZE
    call    axp_arena_alloc
    mov     r13, rax
    mov     rax, [rbx + CTX_THREADS]
    mov     [r13 + THREAD_NEXT], rax
    mov     [rbx + CTX_THREADS], r13
.thread_have_record:
    mov     qword [r13 + THREAD_JOINED], 1  ; stays free until the thread runs
    inc     qword [rbx + CTX_THREAD_SEQ]
    mov     rax, [rbx + CTX_THREAD_SEQ]
    mov     [r13 + THREAD_SEQ], rax
    mov     qword [r13 + THREAD_OS_HANDLE], 0
    mov     qword [r13 + THREAD_OS_ID], 0
    mov     qword [r13 + THREAD_OS_STACK], 0
    mov     rdx, [rbx + CTX_IMAGE]
    mov     [r13 + THREAD_IMAGE], rdx
    mov     rdx, [rbx + CTX_IMAGE_LEN]
    mov     [r13 + THREAD_IMAGE_LEN], rdx
    lea     rdi, [r13 + THREAD_HEADER_SIZE]
    mov     [r13 + THREAD_ARGS], rdi
    mov     [r13 + THREAD_ARG_COUNT], rbp
    mov     [r13 + THREAD_ENTRY], r15
    mov     qword [r13 + THREAD_STATUS], 0
    mov     qword [r13 + THREAD_RESULT], 0
    mov     qword [r13 + THREAD_RESULT + 8], 0

    mov     rsi, r12
    shl     rsi, ZVAL_SHIFT
    add     rsi, r14
    mov     rcx, rbp
    shl     rcx, 1
    rep     movsq

    mov     rdi, r13
    call    axp_thread_start_native
    test    rax, rax
    js      .thread_start_error
    mov     qword [r13 + THREAD_JOINED], 0
    mov     rax, r13
    jmp     .thread_spawn_return
.thread_nomem:
    mov     rax, AXP_ERR_NOMEM
    jmp     .thread_spawn_return
.thread_start_error:
    mov     rax, AXP_ERR_THREAD
.thread_spawn_return:
    add     rsp, 8
    pop     r15
    pop     r14
    pop     r13
    pop     r12
    pop     rbp
    pop     rbx
    ret

; (context, handle record, output zval, handle sequence) -> 0 / AXP_ERR_THREAD
axp_thread_join_vm:
    push    rbx
    push    rbp
    push    r12
    push    r13
    push    r14
    push    r15
    sub     rsp, 8
    mov     r12, rdi
    mov     r13, rsi                        ; requested handle
    mov     r14, rdx                        ; result register
    mov     rbx, rcx                        ; handle sequence
    mov     r15, [r12 + CTX_THREADS]
.thread_find:
    test    r15, r15
    jz      .thread_join_error
    cmp     r15, r13
    je      .thread_found
    mov     r15, [r15 + THREAD_NEXT]
    jmp     .thread_find
.thread_found:
    cmp     [r15 + THREAD_SEQ], rbx
    jne     .thread_join_error
    cmp     qword [r15 + THREAD_JOINED], 0
    jne     .thread_join_error
    mov     rdi, r15
    call    axp_thread_join_native
    test    rax, rax
    js      .thread_join_error
    mov     qword [r15 + THREAD_JOINED], 1
    mov     rax, [r15 + THREAD_STATUS]
    test    rax, rax
    jnz     .thread_worker_error
    movups  xmm0, [r15 + THREAD_RESULT]
    movups  [r14], xmm0
    xor     eax, eax
    jmp     .thread_join_return
.thread_worker_error:
    mov     [r14 + ZVAL_PAYLOAD], rax
    mov     qword [r14 + ZVAL_TYPE], AXP_T_INT
    xor     eax, eax
    jmp     .thread_join_return
.thread_join_error:
    mov     rax, AXP_ERR_THREAD
.thread_join_return:
    add     rsp, 8
    pop     r15
    pop     r14
    pop     r13
    pop     r12
    pop     rbp
    pop     rbx
    ret

; Join all unjoined workers before their owning VM arena is released.
axp_thread_join_all:
    push    r12
    push    r13
    sub     rsp, 8
    mov     r12, rdi
.thread_join_all_restart:
    mov     r13, [r12 + CTX_THREADS]
.thread_join_all_scan:
    test    r13, r13
    jz      .thread_join_all_done
    cmp     qword [r13 + THREAD_JOINED], 0
    jne     .thread_join_all_next
    mov     rdi, r13
    call    axp_thread_join_native
    test    rax, rax
    js      .thread_join_all_error
    mov     qword [r13 + THREAD_JOINED], 1
    jmp     .thread_join_all_restart
.thread_join_all_next:
    mov     r13, [r13 + THREAD_NEXT]
    jmp     .thread_join_all_scan
.thread_join_all_done:
    xor     eax, eax
    jmp     .thread_join_all_return
.thread_join_all_error:
    mov     rax, AXP_ERR_THREAD
.thread_join_all_return:
    add     rsp, 8
    pop     r13
    pop     r12
    ret

; POSIX thread entry. Only copied scalar values cross the VM boundary.
axp_thread_entry_sysv:
    push    r12
    mov     r12, rdi
    mov     rdi, [r12 + THREAD_IMAGE]
    mov     rsi, [r12 + THREAD_IMAGE_LEN]
    mov     rdx, [r12 + THREAD_ARGS]
    mov     rcx, [r12 + THREAD_ARG_COUNT]
    mov     r8, [r12 + THREAD_ENTRY]
    lea     r9, [r12 + THREAD_RESULT]
    call    axp_vm_run_func
    mov     [r12 + THREAD_STATUS], rax
    pop     r12
    ret
