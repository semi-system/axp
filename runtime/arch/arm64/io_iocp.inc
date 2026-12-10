// =============================================================================
// axp_uring_* on Windows ARM64: I/O Completion Port. Same rules as
// x86_64/io_iocp.inc.
// =============================================================================

.equ IO_PORT,     0
.equ IO_CAP,      8
.equ IO_INFLIGHT, 16
.equ IO_NDONE,    24
.equ IO_NASSOC,   32
.equ IO_OPS,      40        // cap operation slots (128 bytes each)
.equ IO_DONE,     48        // cap CQE
.equ IO_ASSOC,    56        // cap HANDLEs attached to the port

.equ OPS_HANDLE,  32        // after OVERLAPPED
.equ OPS_DATA,    40
.equ OPS_BUSY,    48        // 0 = free, otherwise KIND_*
.equ OPS_WAIT,    56        // registered wait
.equ OPS_EVENT,   64
.equ OPS_ADDR,    72
.equ OPS_ADDRLEN, 80
.equ OPS_FLAGS,   88
.equ OPS_PORT,    96
.equ KIND_IO,      1
.equ KIND_ACCEPT,  2
.equ KIND_CONNECT, 3
.equ KIND_TIMEOUT, 4
// canonical opcodes are the io_uring ones
.equ OP_RING_TIMEOUT, 11
.equ OP_RING_ACCEPT,  13
.equ OP_RING_CONNECT, 16
.equ FD_ACCEPT,  8
.equ FD_CONNECT, 0x10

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

    mov     x0, #0                          // ops (128) + done (16) + assoc (8)
    mov     x9, #152
    mul     x1, x20, x9
    mov     w2, #MEM_COMMIT_RESERVE
    mov     w3, #4                          // PAGE_READWRITE
    bl      VirtualAlloc
    cbz     x0, .Lio_init_nomem
    str     x0, [x19, #IO_OPS]
    add     x0, x0, x20, lsl #7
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
    cmp     w9, #OP_RING_ACCEPT
    b.eq    .Lio_event_op
    cmp     w9, #OP_RING_CONNECT
    b.eq    .Lio_event_op
    cmp     w9, #OP_RING_TIMEOUT
    b.eq    .Lio_event_op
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
    add     x22, x22, #128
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

.Lio_event_op:
    bl      io_submit_event
    b       .Lio_submit_done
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
    ldr     x9, [x23, #OPS_BUSY]
    cmp     x9, #KIND_IO
    b.eq    5f
    cbz     x9, 6f                          // cancelled while closing
    bl      io_finish                       // w1 = result
    b       1f
6:  mov     x0, #1
    b       4f
5:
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
    cmp     x9, #KIND_IO
    b.eq    5f
    bl      io_finish_cancel                // x20 = operation
    b       2f
5:  ldr     x0, [x20, #OPS_HANDLE]
    mov     x1, x20
    bl      CancelIoEx
2:  add     x20, x20, #128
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

// Thread pool callback: x0 = operation.
io_wait_callback:
    mov     x3, x0
    ldr     x0, [x3, #OPS_PORT]
    mov     x1, #0
    mov     x2, #0
    b       PostQueuedCompletionStatus

// Accept, connect or timeout. x19 = ring, x20 = sqe; returns x0 like submit.
io_submit_event:
    IO_ENTER
    ldr     x22, [x19, #IO_OPS]             // a free slot (one is guaranteed)
1:  ldr     x9, [x22, #OPS_BUSY]
    cbz     x9, 2f
    add     x22, x22, #128
    b       1b
2:  ldrsw   x9, [x20, #SQE_FD]
    str     x9, [x22, #OPS_HANDLE]
    ldr     x9, [x20, #SQE_USER_DATA]
    str     x9, [x22, #OPS_DATA]
    ldr     x9, [x20, #SQE_ADDR]
    str     x9, [x22, #OPS_ADDR]
    ldr     x9, [x20, #SQE_OFF]
    str     x9, [x22, #OPS_ADDRLEN]
    ldr     w9, [x20, #28]
    str     x9, [x22, #OPS_FLAGS]
    ldr     x9, [x19, #IO_PORT]
    str     x9, [x22, #OPS_PORT]

    mov     x0, #0                          // manual reset, not signalled
    mov     w1, #1
    mov     w2, #0
    mov     x3, #0
    bl      CreateEventW
    cbz     x0, .Lev_no_memory
    str     x0, [x22, #OPS_EVENT]

    mov     x21, #0xFFFFFFFF                // INFINITE
    ldrb    w9, [x20]
    cmp     w9, #OP_RING_TIMEOUT
    b.eq    .Lev_timer
    cmp     w9, #OP_RING_CONNECT
    mov     w2, #FD_ACCEPT
    mov     w10, #FD_CONNECT
    csel    w2, w10, w2, eq
    mov     x10, #KIND_ACCEPT
    mov     x11, #KIND_CONNECT
    csel    x10, x11, x10, eq
    str     x10, [x22, #OPS_BUSY]
    ldr     x0, [x22, #OPS_HANDLE]
    ldr     x1, [x22, #OPS_EVENT]
    bl      WSAEventSelect
    cbnz    w0, .Lev_bad_socket
    ldrb    w9, [x20]
    cmp     w9, #OP_RING_CONNECT
    b.ne    .Lev_register
    mov     x0, #AXP_SYS_CONNECT
    ldr     x1, [x22, #OPS_HANDLE]
    ldr     x2, [x22, #OPS_ADDR]
    ldr     x3, [x22, #OPS_ADDRLEN]
    bl      axp_sys
    cmn     x0, #115                        // -EINPROGRESS
    b.eq    .Lev_register
    mov     x21, x0                         // finished at once
    bl      io_restore_socket
    b       .Lev_complete_now
.Lev_timer:
    mov     x10, #KIND_TIMEOUT
    str     x10, [x22, #OPS_BUSY]
    ldr     x9, [x22, #OPS_ADDR]            // struct { i64 sec, i64 nsec }
    ldp     x10, x11, [x9]
    mov     x12, #1000
    mul     x10, x10, x12
    movz    x12, #0x4240
    movk    x12, #0xF, lsl #16              // 1000000
    add     x11, x11, x12
    sub     x11, x11, #1
    udiv    x11, x11, x12
    add     x21, x10, x11                   // milliseconds, rounded up
.Lev_register:
    add     x0, x22, #OPS_WAIT
    ldr     x1, [x22, #OPS_EVENT]
    ADDR    x2, io_wait_callback
    mov     x3, x22
    mov     w4, w21
    mov     w5, #8                          // WT_EXECUTEONLYONCE
    bl      RegisterWaitForSingleObject
    cbz     w0, .Lev_bad_socket
    ldr     x9, [x19, #IO_INFLIGHT]
    add     x9, x9, #1
    str     x9, [x19, #IO_INFLIGHT]
    b       .Lev_accepted
.Lev_bad_socket:
    mov     x21, #-9
.Lev_complete_now:                          // x21 = result, no wait registered
    ldr     x0, [x22, #OPS_EVENT]
    bl      CloseHandle
    str     xzr, [x22, #OPS_BUSY]
    ldr     x0, [x22, #OPS_DATA]
    mov     w1, w21
    bl      io_push
.Lev_accepted:
    mov     x0, #1
    b       .Lev_done
.Lev_no_memory:
    mov     x0, #-12
.Lev_done:
    IO_LEAVE

// Detach the event from the socket of operation x22 and make it blocking again.
io_restore_socket:
    stp     x29, x30, [sp, #-32]!
    ldr     x0, [x22, #OPS_HANDLE]
    mov     x1, #0
    mov     w2, #0
    bl      WSAEventSelect
    str     xzr, [sp, #16]
    ldr     x0, [x22, #OPS_HANDLE]
    IMM32   w1, 0x8004667E                  // FIONBIO
    add     x2, sp, #16
    bl      ioctlsocket
    ldp     x29, x30, [sp], #32
    ret

// x23 = completed event operation -> w1 = result. x19 = ring.
// [sp .. sp + 44) = WSANETWORKEVENTS
io_finish:
    IO_ENTER
    sub     sp, sp, #48
    mov     x22, x23
    ldr     x0, [x22, #OPS_WAIT]
    mov     x1, #-1                         // wait for the callback to return
    bl      UnregisterWaitEx
    ldr     x9, [x22, #OPS_BUSY]
    cmp     x9, #KIND_TIMEOUT
    b.eq    3f
    cmp     x9, #KIND_CONNECT
    b.eq    1f
    bl      io_restore_socket               // before accept: it would inherit
    mov     x0, #AXP_SYS_ACCEPT
    ldr     x1, [x22, #OPS_HANDLE]
    ldr     x2, [x22, #OPS_ADDR]
    ldr     x3, [x22, #OPS_ADDRLEN]
    ldr     x4, [x22, #OPS_FLAGS]
    bl      axp_sys
    mov     x21, x0
    b       4f
1:  ldr     x0, [x22, #OPS_HANDLE]
    ldr     x1, [x22, #OPS_EVENT]
    mov     x2, sp
    bl      WSAEnumNetworkEvents
    bl      io_restore_socket
    mov     x21, #0
    ldr     w0, [sp, #20]                   // iErrorCode[FD_CONNECT_BIT]
    cbz     w0, 4f
    bl      win_errno
    mov     x21, x0
    b       4f
3:  mov     x21, #-62                       // -ETIME
4:  ldr     x0, [x22, #OPS_EVENT]
    bl      CloseHandle
    mov     w1, w21
    add     sp, sp, #48
    IO_LEAVE

// x20 = pending event operation of a ring being closed. x19 = ring.
io_finish_cancel:
    IO_ENTER
    mov     x22, x20
    ldr     x0, [x22, #OPS_WAIT]
    mov     x1, #-1
    bl      UnregisterWaitEx
    ldr     x9, [x22, #OPS_BUSY]
    cmp     x9, #KIND_TIMEOUT
    b.eq    1f
    bl      io_restore_socket
1:  ldr     x0, [x22, #OPS_EVENT]
    bl      CloseHandle
    str     xzr, [x22, #OPS_BUSY]
    ldr     x9, [x19, #IO_INFLIGHT]
    sub     x9, x9, #1
    str     x9, [x19, #IO_INFLIGHT]
    IO_LEAVE
