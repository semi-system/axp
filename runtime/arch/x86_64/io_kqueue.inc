; =============================================================================
; axp_uring_* on macOS: wait for readiness with kqueue, then read/write.
; Same API and SQE/CQE layout as io_uring. Seekable fds (regular files) complete
; at submit time.
; =============================================================================

KQ_FD           = 0
KQ_CAP          = 8
KQ_NPENDING     = 16
KQ_NDONE        = 24
KQ_PENDING      = 32        ; cap SQE copies (64 bytes each), in submit order
KQ_DONE         = 40        ; cap CQE
KQ_NEXT         = 48        ; last timer identifier

; Canonical opcodes are the io_uring ones
OP_RING_TIMEOUT = 11
OP_RING_ACCEPT  = 13
OP_RING_CONNECT = 16
SQE_IDENT       = 40        ; timer identifier, in our copy of the SQE
EVFILT_TIMER    = -7
NOTE_NSECONDS   = 4
MAC_SO_ERROR    = 0x1007

SQE_FD          = 4
SQE_OFF         = 8
SQE_ADDR        = 16
SQE_LEN         = 24
SQE_USER_DATA   = 32
OP_RING_READ    = 22
OP_RING_WRITE   = 23

EVFILT_READ     = -1
EVFILT_WRITE    = -2
EV_ADD_ONESHOT  = 0x11
KEVENT_SIZE     = 32

; Frame: saves rbx, r12-r14, aligns to 16, `locals` bytes at [rsp]
macro KQ_ENTER locals
{
    push    rbp
    mov     rbp, rsp
    push    rbx
    push    r12
    push    r13
    push    r14
    sub     rsp, locals
    and     rsp, -16
}

macro KQ_LEAVE
{
    lea     rsp, [rbp - 32]
    pop     r14
    pop     r13
    pop     r12
    pop     rbx
    pop     rbp
    ret
}

; int64 axp_uring_init(ring*, u32 entries, u32 flags)   flags are ignored
axp_uring_init:
    KQ_ENTER 16
    mov     rbx, rdi
    mov     r12d, esi
    xor     eax, eax
    mov     ecx, AXP_URING_SIZE / 8
    rep     stosq
    lea     eax, [r12 - 1]
    cmp     eax, 4096
    jae     .invalid
    mov     [rbx + KQ_CAP], r12

    xor     edi, edi                        ; pending (64) + done (16)
    imul    rsi, r12, 64 + 16
    mov     edx, PROT_RW
    mov     ecx, 0x1002                     ; MAP_ANON | MAP_PRIVATE (macOS)
    mov     r8, -1
    xor     r9d, r9d
    call    mmap
    cmp     rax, -1
    je      .nomem
    mov     [rbx + KQ_PENDING], rax
    mov     rcx, r12
    shl     rcx, 6
    add     rax, rcx
    mov     [rbx + KQ_DONE], rax

    call    kqueue
    test    eax, eax
    js      .nomem
    mov     [rbx + KQ_FD], rax
    xor     eax, eax
    jmp     .done
.invalid:
    mov     rax, -22
    jmp     .done
.nomem:
    mov     rax, -12
.done:
    KQ_LEAVE

; Execute the SQE at r12 and record a CQE. rbx = ring, esi != 0 if seekable.
; Call with a 16-byte aligned stack.
kq_execute:
    sub     rsp, 8
    cmp     byte [r12], OP_RING_ACCEPT
    je      .accept
    cmp     byte [r12], OP_RING_CONNECT
    je      .connected
    cmp     byte [r12], OP_RING_TIMEOUT
    je      .expired
    mov     edi, dword [r12 + SQE_FD]
    mov     eax, esi
    mov     rsi, [r12 + SQE_ADDR]
    mov     edx, dword [r12 + SQE_LEN]
    mov     rcx, [r12 + SQE_OFF]
    cmp     byte [r12], OP_RING_READ
    jne     .write
    test    eax, eax
    jz      .read_stream
    call    pread
    jmp     .result
.read_stream:
    call    read
    jmp     .result
.write:
    test    eax, eax
    jz      .write_stream
    call    pwrite
    jmp     .result
.write_stream:
    call    write
    jmp     .result
.accept:
    mov     edi, AXP_SYS_ACCEPT
    movsxd  rsi, dword [r12 + SQE_FD]
    mov     rdx, [r12 + SQE_ADDR]
    mov     rcx, [r12 + SQE_OFF]            ; addrlen*
    mov     r8d, dword [r12 + 28]           ; accept flags
    push    0
    push    0
    call    axp_sys                         ; already returns -errno
    add     rsp, 16
    jmp     .store
.connected:
    sub     rsp, 16
    mov     dword [rsp], 0                  ; error
    mov     dword [rsp + 4], 4              ; length
    mov     edi, dword [r12 + SQE_FD]
    mov     esi, 0xFFFF                     ; SOL_SOCKET
    mov     edx, MAC_SO_ERROR
    mov     rcx, rsp
    lea     r8, [rsp + 4]
    call    getsockopt
    mov     eax, dword [rsp]
    add     rsp, 16
    test    eax, eax
    jz      .store
    call    mac_errno_of
    jmp     .store
.expired:
    mov     rax, -62                        ; -ETIME
    jmp     .store
.result:
    cmp     rax, -1
    jne     .store
    call    mac_errno
.store:
    mov     rcx, [rbx + KQ_NDONE]
    shl     rcx, 4
    add     rcx, [rbx + KQ_DONE]
    mov     rdx, [r12 + SQE_USER_DATA]
    mov     [rcx], rdx
    mov     eax, eax
    mov     [rcx + 8], rax                  ; res, flags = 0
    inc     qword [rbx + KQ_NDONE]
    add     rsp, 8
    ret

; int64 axp_uring_submit(ring*, const sqe*)   -> 1 / -errno
axp_uring_submit:
    KQ_ENTER 16
    mov     rbx, rdi
    mov     r12, rsi
    mov     rax, [rbx + KQ_NPENDING]
    add     rax, [rbx + KQ_NDONE]
    cmp     rax, [rbx + KQ_CAP]
    jae     .busy
    movzx   eax, byte [r12]
    cmp     eax, OP_RING_READ
    je      .valid
    cmp     eax, OP_RING_WRITE
    je      .valid
    cmp     eax, OP_RING_ACCEPT
    je      .pending
    cmp     eax, OP_RING_CONNECT
    je      .connect
    cmp     eax, OP_RING_TIMEOUT
    je      .timer
    jmp     .invalid
.connect:                                   ; start it without blocking
    mov     edi, dword [r12 + SQE_FD]
    mov     esi, 3                          ; F_GETFL
    xor     eax, eax
    call    fcntl
    movsxd  r13, eax
    test    r13, r13
    js      .bad_fd
    mov     edi, dword [r12 + SQE_FD]
    mov     esi, MAC_F_SETFL
    mov     edx, r13d
    or      edx, MAC_O_NONBLOCK
    xor     eax, eax
    call    fcntl
    mov     edi, AXP_SYS_CONNECT
    movsxd  rsi, dword [r12 + SQE_FD]
    mov     rdx, [r12 + SQE_ADDR]
    mov     rcx, [r12 + SQE_OFF]            ; addrlen
    push    0
    push    0
    call    axp_sys
    add     rsp, 16
    mov     r14, rax
    mov     edi, dword [r12 + SQE_FD]
    mov     esi, MAC_F_SETFL
    mov     edx, r13d                       ; restore the blocking mode
    xor     eax, eax
    call    fcntl
    cmp     r14, -115                       ; -EINPROGRESS
    je      .pending
    mov     rcx, [rbx + KQ_NDONE]           ; finished at once
    shl     rcx, 4
    add     rcx, [rbx + KQ_DONE]
    mov     rdx, [r12 + SQE_USER_DATA]
    mov     [rcx], rdx
    mov     eax, r14d
    mov     [rcx + 8], rax
    inc     qword [rbx + KQ_NDONE]
    jmp     .accepted
.bad_fd:
    mov     rax, -9
    jmp     .done
.timer:
    mov     rax, [r12 + SQE_ADDR]           ; struct { i64 sec, i64 nsec }
    imul    r13, [rax], 1000000000
    add     r13, [rax + 8]
    inc     qword [rbx + KQ_NEXT]
    mov     rax, [rbx + KQ_NEXT]
    sub     rsp, 32                         ; struct kevent
    mov     [rsp], rax                      ; ident
    mov     word [rsp + 8], EVFILT_TIMER
    mov     word [rsp + 10], EV_ADD_ONESHOT
    mov     dword [rsp + 12], NOTE_NSECONDS
    mov     [rsp + 16], r13
    mov     qword [rsp + 24], 0
    mov     rdi, [rbx + KQ_FD]
    mov     rsi, rsp
    mov     edx, 1
    xor     ecx, ecx
    xor     r8d, r8d
    xor     r9d, r9d
    call    kevent
    add     rsp, 32
    test    eax, eax
    js      .invalid
    mov     rdi, [rbx + KQ_NPENDING]
    shl     rdi, 6
    add     rdi, [rbx + KQ_PENDING]
    mov     rsi, r12
    mov     ecx, 8
    rep     movsq
    mov     rax, [rbx + KQ_NEXT]
    mov     [rdi - 64 + SQE_IDENT], rax
    inc     qword [rbx + KQ_NPENDING]
    jmp     .accepted
.valid:
    mov     edi, dword [r12 + SQE_FD]
    xor     esi, esi
    mov     edx, 1                          ; SEEK_CUR
    call    lseek
    test    rax, rax
    js      .pending
    mov     esi, 1
    call    kq_execute
    jmp     .accepted
.pending:
    mov     rdi, [rbx + KQ_NPENDING]
    shl     rdi, 6
    add     rdi, [rbx + KQ_PENDING]
    mov     rsi, r12
    mov     ecx, 8
    rep     movsq
    inc     qword [rbx + KQ_NPENDING]
.accepted:
    mov     eax, 1
    jmp     .done
.busy:
    mov     rax, -16
    jmp     .done
.invalid:
    mov     rax, -22
.done:
    KQ_LEAVE

; eax = kqueue filter of the SQE at r12. Leaf.
kq_filter:
    mov     eax, EVFILT_READ
    cmp     byte [r12], OP_RING_READ
    je      .done
    cmp     byte [r12], OP_RING_ACCEPT
    je      .done
    mov     eax, EVFILT_WRITE
.done:
    ret

; int64 axp_uring_wait(ring*, cqe* out, u64 spins)   -> 0 / -errno
KQ_EVENT        = 0                         ; struct kevent
KQ_ZERO         = KEVENT_SIZE               ; struct timespec {0, 0}

axp_uring_wait:
    KQ_ENTER 64
    mov     rbx, rdi
    mov     [rsp + 48], rsi                 ; out
    mov     r13, rdx                        ; spins
.check:
    cmp     qword [rbx + KQ_NDONE], 0
    jne     .ready
    cmp     qword [rbx + KQ_NPENDING], 0
    je      .invalid                        ; nothing to wait for

    xor     r14d, r14d                      ; register every pending SQE
.arm:
    mov     r12, r14
    shl     r12, 6
    add     r12, [rbx + KQ_PENDING]
    cmp     byte [r12], OP_RING_TIMEOUT
    je      .armed
    mov     eax, dword [r12 + SQE_FD]
    mov     [rsp + KQ_EVENT], rax           ; ident
    call    kq_filter
    mov     word [rsp + KQ_EVENT + 8], ax
    mov     word [rsp + KQ_EVENT + 10], EV_ADD_ONESHOT
    mov     dword [rsp + KQ_EVENT + 12], 0
    mov     qword [rsp + KQ_EVENT + 16], 0
    mov     qword [rsp + KQ_EVENT + 24], 0
    mov     rdi, [rbx + KQ_FD]
    lea     rsi, [rsp + KQ_EVENT]
    mov     edx, 1
    xor     ecx, ecx
    xor     r8d, r8d
    xor     r9d, r9d
    call    kevent
    test    eax, eax
    js      .io_error
.armed:
    inc     r14
    cmp     r14, [rbx + KQ_NPENDING]
    jb      .arm

    mov     qword [rsp + KQ_ZERO], 0
    mov     qword [rsp + KQ_ZERO + 8], 0
    mov     rdi, [rbx + KQ_FD]
    xor     esi, esi
    xor     edx, edx
    lea     rcx, [rsp + KQ_EVENT]
    mov     r8d, 1
    xor     r9d, r9d                        ; NULL = wait forever (sleep)
    lea     rax, [rsp + KQ_ZERO]
    test    r13, r13
    cmovnz  r9, rax                         ; spins left: do not block
    call    kevent
    test    eax, eax
    jg      .event
    jz      .nothing
    call    __error
    cmp     dword [rax], 4                  ; EINTR
    je      .check
    jmp     .io_error
.nothing:
    test    r13, r13
    jz      .check
    dec     r13
    pause
    jmp     .check

.event:                                     ; find the oldest pending SQE matching (fd, filter)
    xor     r14d, r14d
.find:
    cmp     r14, [rbx + KQ_NPENDING]
    jae     .check
    mov     r12, r14
    shl     r12, 6
    add     r12, [rbx + KQ_PENDING]
    cmp     word [rsp + KQ_EVENT + 8], EVFILT_TIMER
    jne     .by_fd
    cmp     byte [r12], OP_RING_TIMEOUT
    jne     .next
    mov     rax, [r12 + SQE_IDENT]
    cmp     rax, [rsp + KQ_EVENT]
    je      .matched
    jmp     .next
.by_fd:
    cmp     byte [r12], OP_RING_TIMEOUT
    je      .next
    mov     eax, dword [r12 + SQE_FD]
    cmp     rax, [rsp + KQ_EVENT]
    jne     .next
    call    kq_filter
    cmp     ax, word [rsp + KQ_EVENT + 8]
    je      .matched
.next:
    inc     r14
    jmp     .find
.matched:
    xor     esi, esi
    call    kq_execute
    mov     rcx, [rbx + KQ_NPENDING]        ; remove it from the pending queue
    dec     rcx
    mov     [rbx + KQ_NPENDING], rcx
    sub     rcx, r14
    shl     rcx, 3                          ; qwords behind it
    mov     rdi, r12
    lea     rsi, [r12 + 64]
    rep     movsq
    jmp     .check

.ready:
    mov     rsi, [rbx + KQ_DONE]
    mov     rdi, [rsp + 48]
    movups  xmm0, [rsi]
    movups  [rdi], xmm0
    dec     qword [rbx + KQ_NDONE]
    mov     rcx, [rbx + KQ_NDONE]
    add     rcx, rcx
    mov     rdi, rsi
    add     rsi, 16
    rep     movsq
    xor     eax, eax
    jmp     .done
.io_error:
    mov     rax, -5
    jmp     .done
.invalid:
    mov     rax, -22
.done:
    KQ_LEAVE

; void axp_uring_close(ring*)
axp_uring_close:
    KQ_ENTER 16
    mov     rbx, rdi
    cmp     qword [rbx + KQ_PENDING], 0
    je      .done
    mov     edi, dword [rbx + KQ_FD]
    call    close
    mov     rdi, [rbx + KQ_PENDING]
    imul    rsi, [rbx + KQ_CAP], 64 + 16
    call    munmap
    mov     qword [rbx + KQ_PENDING], 0
.done:
    KQ_LEAVE
