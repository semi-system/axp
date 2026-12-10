// =============================================================================
// axp_uring_* on Windows ARM64: I/O Completion Port. Same rules as
// x86_64/io_iocp.inc.
// =============================================================================

.equ IO_PORT,     0
.equ IO_CAP,      8
.equ IO_INFLIGHT, 16
.equ IO_NDONE,    24
.equ IO_NASSOC,   32
.equ IO_OPS,      40        // cap operation slots (64 bytes each)
.equ IO_DONE,     48        // cap CQE
.equ IO_ASSOC,    56        // cap HANDLEs attached to the port

.equ OPS_HANDLE,  32        // after OVERLAPPED
.equ OPS_DATA,    40
.equ OPS_BUSY,    48

.equ SQE_FD,        4
.equ SQE_OFF,       8
.equ SQE_ADDR,      16
.equ SQE_LEN,       24
.equ SQE_USER_DATA, 32
.equ OP_RING_READ,  22
.equ OP_RING_WRITE, 23
.equ ERROR_IO_PENDING, 997

// [sp + 64 .. 96) holds locals
.macro IO_ENTER
    stp     x29, x30, [sp, #-96]!
    mov     x29, sp
    stp     x19, x20, [sp, #16]
    stp     x21, x22, [sp, #32]
    str     x23, [sp, #48]
.endm

.macro IO_LEAVE
    ldp     x19, x20, [sp, #16]
    ldp     x21, x22, [sp, #32]
    ldr     x23, [sp, #48]
    ldp     x29, x30, [sp], #96
    ret
.endm

// int64 axp_uring_init(ring*, u32 entries, u32 flags)
FUNC axp_uring_init
    IO_ENTER
    mov     x19, x0
    mov     w20, w1
    mov     x9, #0
1:  str     xzr, [x19, x9]
    add     x9, x9, #8
    cmp     x9, #AXP_URING_SIZE
    b.lo    1b
    sub     w9, w20, #1
    cmp     w9, #4096
    b.hs    .Lio_init_invalid
    str     x20, [x19, #IO_CAP]

    mov     x0, #0                          // ops (64) + done (16) + assoc (8)
    mov     x9, #88
    mul     x1, x20, x9
    mov     w2, #MEM_COMMIT_RESERVE
    mov     w3, #4                          // PAGE_READWRITE
    bl      VirtualAlloc
    cbz     x0, .Lio_init_nomem
    str     x0, [x19, #IO_OPS]
    add     x0, x0, x20, lsl #6
    str     x0, [x19, #IO_DONE]
    add     x0, x0, x20, lsl #4
    str     x0, [x19, #IO_ASSOC]

    mov     x0, #-1                         // new port
    mov     x1, #0
    mov     x2, #0
    mov     w3, #1
    bl      CreateIoCompletionPort
    cbz     x0, .Lio_init_nomem
    str     x0, [x19, #IO_PORT]
    mov     x0, #0
    b       .Lio_init_done
.Lio_init_invalid:
    mov     x0, #-22
    b       .Lio_init_done
.Lio_init_nomem:
    mov     x0, #-12
.Lio_init_done:
    IO_LEAVE

// Append CQE(user_data = x0, res = w1) to ring x19. Leaf.
io_push:
    ldr     x9, [x19, #IO_NDONE]
    ldr     x10, [x19, #IO_DONE]
    add     x10, x10, x9, lsl #4
    mov     w11, w1                         // res, flags = 0
    stp     x0, x11, [x10]
    add     x9, x9, #1
    str     x9, [x19, #IO_NDONE]
    ret

// w0 = Windows error -> w1 = res. Leaf.
io_error:
    mov     w1, #0
    cmp     w0, #109                        // ERROR_BROKEN_PIPE
    b.eq    1f
    cmp     w0, #38                         // ERROR_HANDLE_EOF
    b.eq    1f
    mov     w1, #-9
    cmp     w0, #6                          // ERROR_INVALID_HANDLE
    b.eq    1f
    mov     w1, #-32
    cmp     w0, #232                        // ERROR_NO_DATA
    b.eq    1f
    mov     w1, #-5
1:  ret

// int64 axp_uring_submit(ring*, const sqe*)   -> 1 / -errno
FUNC axp_uring_submit
    IO_ENTER
    mov     x19, x0
    mov     x20, x1                         // sqe
    ldr     x9, [x19, #IO_INFLIGHT]
    ldr     x10, [x19, #IO_NDONE]
    add     x9, x9, x10
    ldr     x10, [x19, #IO_CAP]
    cmp     x9, x10
    b.hs    .Lio_busy
    ldrb    w9, [x20]
    cmp     w9, #OP_RING_READ
    b.eq    1f
    cmp     w9, #OP_RING_WRITE
    b.ne    .Lio_bad
1:  ldrsw   x21, [x20, #SQE_FD]             // HANDLE

    // already attached to the port?
    ldr     x10, [x19, #IO_ASSOC]
    ldr     x11, [x19, #IO_NASSOC]
    mov     x9, #0
2:  cmp     x9, x11
    b.hs    .Lio_attach
    ldr     x12, [x10, x9, lsl #3]
    cmp     x12, x21
    b.eq    .Lio_async
    add     x9, x9, #1
    b       2b
.Lio_attach:
    ldr     x10, [x19, #IO_CAP]
    cmp     x11, x10
    b.hs    .Lio_sync
    mov     x0, x21
    ldr     x1, [x19, #IO_PORT]
    mov     x2, #0
    mov     w3, #0
    bl      CreateIoCompletionPort
    cbz     x0, .Lio_sync                   // handle is not overlapped
    ldr     x9, [x19, #IO_NASSOC]
    ldr     x10, [x19, #IO_ASSOC]
    str     x21, [x10, x9, lsl #3]
    add     x9, x9, #1
    str     x9, [x19, #IO_NASSOC]

.Lio_async:
    ldr     x22, [x19, #IO_OPS]             // find a free slot (one is guaranteed)
3:  ldr     x9, [x22, #OPS_BUSY]
    cbz     x9, 4f
    add     x22, x22, #64
    b       3b
4:  stp     xzr, xzr, [x22]                 // OVERLAPPED
    ldr     x9, [x20, #SQE_OFF]
    str     x9, [x22, #16]
    str     xzr, [x22, #24]
    str     x21, [x22, #OPS_HANDLE]
    ldr     x9, [x20, #SQE_USER_DATA]
    str     x9, [x22, #OPS_DATA]
    mov     x9, #1
    str     x9, [x22, #OPS_BUSY]
    ldr     x9, [x19, #IO_INFLIGHT]
    add     x9, x9, #1
    str     x9, [x19, #IO_INFLIGHT]

    mov     x0, x21
    ldr     x1, [x20, #SQE_ADDR]
    ldr     w2, [x20, #SQE_LEN]
    mov     x3, #0
    mov     x4, x22
    ldrb    w9, [x20]
    cmp     w9, #OP_RING_READ
    b.ne    5f
    bl      ReadFile
    b       6f
5:  bl      WriteFile
6:  cbnz    w0, .Lio_accepted               // a packet will still arrive on the port
    bl      GetLastError
    cmp     w0, #ERROR_IO_PENDING
    b.eq    .Lio_accepted
    bl      io_error                        // immediate failure: no packet
    ldr     x0, [x22, #OPS_DATA]
    bl      io_push
    str     xzr, [x22, #OPS_BUSY]
    ldr     x9, [x19, #IO_INFLIGHT]
    sub     x9, x9, #1
    str     x9, [x19, #IO_INFLIGHT]
    b       .Lio_accepted

.Lio_sync:
    str     xzr, [sp, #64]
    mov     x0, x21
    ldr     x1, [x20, #SQE_ADDR]
    ldr     w2, [x20, #SQE_LEN]
    add     x3, sp, #64
    mov     x4, #0
    ldrb    w9, [x20]
    cmp     w9, #OP_RING_READ
    b.ne    7f
    bl      ReadFile
    b       8f
7:  bl      WriteFile
8:  ldr     w1, [sp, #64]
    cbnz    w0, 9f
    bl      GetLastError
    bl      io_error
9:  ldr     x0, [x20, #SQE_USER_DATA]
    bl      io_push
.Lio_accepted:
    mov     x0, #1
    b       .Lio_submit_done
.Lio_busy:
    mov     x0, #-16
    b       .Lio_submit_done
.Lio_bad:
    mov     x0, #-22
.Lio_submit_done:
    IO_LEAVE

// Reap at most one packet with timeout w0 (ms). x0 = 1 if one arrived. x19 = ring.
// [sp+16] = bytes, [sp+24] = key, [sp+32] = OVERLAPPED*
io_reap:
    stp     x29, x30, [sp, #-48]!
    str     x23, [sp, #40]
    str     xzr, [sp, #32]
    mov     w4, w0
    ldr     x0, [x19, #IO_PORT]
    add     x1, sp, #16
    add     x2, sp, #24
    add     x3, sp, #32
    bl      GetQueuedCompletionStatus
    ldr     x23, [sp, #32]
    cbz     x23, 3f
    ldr     w1, [sp, #16]
    cbnz    w0, 1f
    bl      GetLastError
    bl      io_error
1:  ldr     x0, [x23, #OPS_DATA]
    bl      io_push
    str     xzr, [x23, #OPS_BUSY]
    ldr     x9, [x19, #IO_INFLIGHT]
    sub     x9, x9, #1
    str     x9, [x19, #IO_INFLIGHT]
    mov     x0, #1
    b       4f
3:  mov     x0, #0
4:  ldr     x23, [sp, #40]
    ldp     x29, x30, [sp], #48
    ret

// int64 axp_uring_wait(ring*, cqe* out, u64 spins)   -> 0 / -errno
FUNC axp_uring_wait
    IO_ENTER
    mov     x19, x0
    mov     x20, x1                         // out
    mov     x21, x2                         // spins
.Lio_check:
    ldr     x9, [x19, #IO_NDONE]
    cbnz    x9, .Lio_ready
    ldr     x9, [x19, #IO_INFLIGHT]
    cbz     x9, .Lio_none                   // nothing to wait for
    cbz     x21, .Lio_sleep
    sub     x21, x21, #1
    mov     w0, #0
    bl      io_reap
    cbnz    x0, .Lio_check
    yield
    b       .Lio_check
.Lio_sleep:
    mov     w0, #-1                         // INFINITE
    bl      io_reap
    b       .Lio_check
.Lio_ready:
    ldr     x10, [x19, #IO_DONE]
    ldp     x11, x12, [x10]
    stp     x11, x12, [x20]
    sub     x9, x9, #1
    str     x9, [x19, #IO_NDONE]
    lsl     x9, x9, #1                      // remaining qwords
1:  cbz     x9, 2f
    ldr     x11, [x10, #16]
    str     x11, [x10], #8
    sub     x9, x9, #1
    b       1b
2:  mov     x0, #0
    b       .Lio_wait_done
.Lio_none:
    mov     x0, #-22
.Lio_wait_done:
    IO_LEAVE

// void axp_uring_close(ring*)
FUNC axp_uring_close
    IO_ENTER
    mov     x19, x0
    ldr     x9, [x19, #IO_PORT]
    cbz     x9, .Lio_closed
    ldr     x20, [x19, #IO_OPS]
    ldr     x21, [x19, #IO_CAP]
1:  ldr     x9, [x20, #OPS_BUSY]
    cbz     x9, 2f
    ldr     x0, [x20, #OPS_HANDLE]
    mov     x1, x20
    bl      CancelIoEx
2:  add     x20, x20, #64
    subs    x21, x21, #1
    b.ne    1b
3:  ldr     x9, [x19, #IO_INFLIGHT]         // wait for the kernel to hand back every OVERLAPPED
    cbz     x9, 4f
    str     xzr, [x19, #IO_NDONE]
    mov     w0, #1000
    bl      io_reap
    cbnz    x0, 3b
4:  ldr     x0, [x19, #IO_PORT]
    bl      CloseHandle
    ldr     x0, [x19, #IO_OPS]
    mov     x1, #0
    mov     w2, #MEM_RELEASE
    bl      VirtualFree
    str     xzr, [x19, #IO_PORT]
.Lio_closed:
    IO_LEAVE
