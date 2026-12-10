; =============================================================================
; axp_uring_* on Windows: I/O Completion Port. Same SQE/CQE layout as
; io_uring. Handles meant to run asynchronously must be overlapped (OPENAT with
; O_NONBLOCK, sockets, named pipes); other handles complete during submit.
; =============================================================================

; State kept in the caller's AXP_URING_SIZE-byte ring area
IO_PORT         = 0
IO_CAP          = 8
IO_INFLIGHT     = 16
IO_NDONE        = 24
IO_NASSOC       = 32
IO_OPS          = 40        ; cap operation slots
IO_DONE         = 48        ; cap CQE
IO_ASSOC        = 56        ; cap HANDLEs attached to the port

; An operation pending in the kernel (OVERLAPPED comes first)
OPS_HANDLE      = 32
OPS_DATA        = 40
OPS_BUSY        = 48
OPS_SHIFT       = 6         ; 64 byte

SQE_FD          = 4
SQE_OFF         = 8
SQE_ADDR        = 16
SQE_LEN         = 24
SQE_USER_DATA   = 32
OP_RING_READ    = 22
OP_RING_WRITE   = 23
ERROR_IO_PENDING = 997

; int64 axp_uring_init(ring*, u32 entries, u32 flags)   flags are ignored
axp_uring_init:
    WIN_ENTER 0
    mov     rbx, rdi
    mov     r12d, esi
    xor     eax, eax
    mov     ecx, AXP_URING_SIZE / 8
    rep     stosq
    lea     eax, [r12 - 1]
    cmp     eax, 4096
    jae     .invalid
    mov     [rbx + IO_CAP], r12

    xor     ecx, ecx                        ; ops (64) + done (16) + assoc (8)
    imul    rdx, r12, 64 + 16 + 8
    mov     r8d, MEM_COMMIT_RESERVE
    mov     r9d, 4                          ; PAGE_READWRITE
    call    [VirtualAlloc]
    test    rax, rax
    jz      .nomem
    mov     [rbx + IO_OPS], rax
    mov     rcx, r12
    shl     rcx, OPS_SHIFT
    add     rax, rcx
    mov     [rbx + IO_DONE], rax
    mov     rcx, r12
    shl     rcx, 4
    add     rax, rcx
    mov     [rbx + IO_ASSOC], rax

    mov     rcx, -1                         ; new port
    xor     edx, edx
    xor     r8d, r8d
    mov     r9d, 1
    call    [CreateIoCompletionPort]
    test    rax, rax
    jz      .nomem
    mov     [rbx + IO_PORT], rax
    xor     eax, eax
    jmp     .done
.invalid:
    mov     rax, -22
    jmp     .done
.nomem:
    mov     rax, -12
.done:
    WIN_LEAVE

; Append CQE(user_data = rdi, res = esi) to ring rbx. Leaf.
io_push:
    mov     rax, [rbx + IO_NDONE]
    shl     rax, 4
    add     rax, [rbx + IO_DONE]
    mov     [rax], rdi
    mov     esi, esi
    mov     [rax + 8], rsi                  ; res, flags = 0
    inc     qword [rbx + IO_NDONE]
    ret

; eax = Windows error -> esi = res. Leaf.
io_error:
    xor     esi, esi
    cmp     eax, ERROR_BROKEN_PIPE
    je      .done
    cmp     eax, 38                         ; ERROR_HANDLE_EOF
    je      .done
    mov     esi, -9
    cmp     eax, 6                          ; ERROR_INVALID_HANDLE
    je      .done
    mov     esi, -32
    cmp     eax, 232                        ; ERROR_NO_DATA
    je      .done
    mov     esi, -5
.done:
    ret

; int64 axp_uring_submit(ring*, const sqe*)   -> 1 / -errno
IO_TRANSFERRED  = WIN_LOCALS

axp_uring_submit:
    WIN_ENTER 16
    mov     rbx, rdi
    mov     r12, rsi                        ; sqe
    mov     rax, [rbx + IO_INFLIGHT]
    add     rax, [rbx + IO_NDONE]
    cmp     rax, [rbx + IO_CAP]
    jae     .busy
    movzx   eax, byte [r12]
    cmp     eax, OP_RING_READ
    je      .valid
    cmp     eax, OP_RING_WRITE
    jne     .invalid
.valid:
    movsxd  r13, dword [r12 + SQE_FD]       ; HANDLE

    ; already attached to the port?
    mov     rdx, [rbx + IO_ASSOC]
    xor     ecx, ecx
.lookup:
    cmp     rcx, [rbx + IO_NASSOC]
    jae     .attach
    cmp     [rdx + rcx*8], r13
    je      .async
    inc     rcx
    jmp     .lookup
.attach:
    cmp     rcx, [rbx + IO_CAP]
    jae     .sync
    mov     rcx, r13
    mov     rdx, [rbx + IO_PORT]
    xor     r8d, r8d
    xor     r9d, r9d
    call    [CreateIoCompletionPort]
    test    rax, rax
    jz      .sync                           ; handle is not overlapped
    mov     rax, [rbx + IO_NASSOC]
    mov     rdx, [rbx + IO_ASSOC]
    mov     [rdx + rax*8], r13
    inc     qword [rbx + IO_NASSOC]

.async:
    mov     r14, [rbx + IO_OPS]             ; find a free slot (one is guaranteed)
.slot:
    cmp     qword [r14 + OPS_BUSY], 0
    je      .fill
    add     r14, 1 shl OPS_SHIFT
    jmp     .slot
.fill:
    xor     eax, eax
    mov     [r14], rax                      ; OVERLAPPED
    mov     [r14 + 8], rax
    mov     [r14 + 24], rax
    mov     rax, [r12 + SQE_OFF]
    mov     [r14 + 16], rax
    mov     [r14 + OPS_HANDLE], r13
    mov     rax, [r12 + SQE_USER_DATA]
    mov     [r14 + OPS_DATA], rax
    mov     qword [r14 + OPS_BUSY], 1
    inc     qword [rbx + IO_INFLIGHT]

    mov     rcx, r13
    mov     rdx, [r12 + SQE_ADDR]
    mov     r8d, dword [r12 + SQE_LEN]
    xor     r9d, r9d
    mov     [rsp + 32], r14
    cmp     byte [r12], OP_RING_READ
    jne     .write_async
    call    [ReadFile]
    jmp     .issued
.write_async:
    call    [WriteFile]
.issued:
    test    eax, eax
    jnz     .accepted                       ; a packet will still arrive on the port
    call    [GetLastError]
    cmp     eax, ERROR_IO_PENDING
    je      .accepted
    call    io_error                        ; immediate failure: no packet
    mov     rdi, [r14 + OPS_DATA]
    call    io_push
    mov     qword [r14 + OPS_BUSY], 0
    dec     qword [rbx + IO_INFLIGHT]
    jmp     .accepted

.sync:
    mov     qword [rsp + IO_TRANSFERRED], 0
    mov     rcx, r13
    mov     rdx, [r12 + SQE_ADDR]
    mov     r8d, dword [r12 + SQE_LEN]
    lea     r9, [rsp + IO_TRANSFERRED]
    mov     qword [rsp + 32], 0
    cmp     byte [r12], OP_RING_READ
    jne     .write_sync
    call    [ReadFile]
    jmp     .synced
.write_sync:
    call    [WriteFile]
.synced:
    mov     esi, dword [rsp + IO_TRANSFERRED]
    test    eax, eax
    jnz     .push
    call    [GetLastError]
    call    io_error
.push:
    mov     rdi, [r12 + SQE_USER_DATA]
    call    io_push
.accepted:
    mov     eax, 1
    jmp     .done
.busy:
    mov     rax, -16
    jmp     .done
.invalid:
    mov     rax, -22
.done:
    WIN_LEAVE

; Reap at most one packet with timeout = edi (ms). rax = 1 if one arrived. rbx = ring.
IO_BYTES        = WIN_LOCALS
IO_KEY          = WIN_LOCALS + 8
IO_OVERLAPPED   = WIN_LOCALS + 16

io_reap:
    push    r12
    push    rbp
    mov     rbp, rsp
    sub     rsp, WIN_LOCALS + 32
    and     rsp, -16
    mov     qword [rsp + IO_OVERLAPPED], 0
    mov     rcx, [rbx + IO_PORT]
    lea     rdx, [rsp + IO_BYTES]
    lea     r8, [rsp + IO_KEY]
    lea     r9, [rsp + IO_OVERLAPPED]
    mov     [rsp + 32], rdi
    call    [GetQueuedCompletionStatus]
    mov     r12, [rsp + IO_OVERLAPPED]
    test    r12, r12
    jz      .nothing
    mov     esi, dword [rsp + IO_BYTES]
    test    eax, eax
    jnz     .push
    call    [GetLastError]
    call    io_error
.push:
    mov     rdi, [r12 + OPS_DATA]
    call    io_push
    mov     qword [r12 + OPS_BUSY], 0
    dec     qword [rbx + IO_INFLIGHT]
    mov     eax, 1
    jmp     .done
.nothing:
    xor     eax, eax
.done:
    mov     rsp, rbp
    pop     rbp
    pop     r12
    ret

; int64 axp_uring_wait(ring*, cqe* out, u64 spins)   -> 0 / -errno
axp_uring_wait:
    WIN_ENTER 0
    mov     rbx, rdi
    mov     r12, rsi                        ; out
    mov     r13, rdx                        ; spins
.check:
    cmp     qword [rbx + IO_NDONE], 0
    jne     .ready
    cmp     qword [rbx + IO_INFLIGHT], 0
    je      .invalid                        ; nothing to wait for
    test    r13, r13
    jz      .sleep
    dec     r13
    xor     edi, edi
    call    io_reap
    test    eax, eax
    jnz     .check
    pause
    jmp     .check
.sleep:
    mov     edi, -1                         ; INFINITE
    call    io_reap
    jmp     .check
.ready:
    mov     rsi, [rbx + IO_DONE]
    movups  xmm0, [rsi]
    movups  [r12], xmm0
    dec     qword [rbx + IO_NDONE]
    mov     rcx, [rbx + IO_NDONE]           ; move the remaining entries to the front
    mov     rdi, rsi
    add     rsi, 16
    add     rcx, rcx
    rep     movsq
    xor     eax, eax
    jmp     .done
.invalid:
    mov     rax, -22
.done:
    WIN_LEAVE

; void axp_uring_close(ring*)
axp_uring_close:
    WIN_ENTER 0
    mov     rbx, rdi
    cmp     qword [rbx + IO_PORT], 0
    je      .done
    mov     r12, [rbx + IO_OPS]
    mov     r13, [rbx + IO_CAP]
.cancel:
    cmp     qword [r12 + OPS_BUSY], 0
    je      .next
    mov     rcx, [r12 + OPS_HANDLE]
    mov     rdx, r12
    call    [CancelIoEx]
.next:
    add     r12, 1 shl OPS_SHIFT
    dec     r13
    jnz     .cancel
.drain:                                     ; wait for the kernel to hand back every OVERLAPPED
    cmp     qword [rbx + IO_INFLIGHT], 0
    je      .release
    mov     qword [rbx + IO_NDONE], 0
    mov     edi, 1000
    call    io_reap
    test    eax, eax
    jnz     .drain
.release:
    mov     rcx, [rbx + IO_PORT]
    call    [CloseHandle]
    mov     rcx, [rbx + IO_OPS]
    xor     edx, edx
    mov     r8d, MEM_RELEASE
    call    [VirtualFree]
    mov     qword [rbx + IO_PORT], 0
.done:
    WIN_LEAVE
