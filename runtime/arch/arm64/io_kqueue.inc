// =============================================================================
// axp_uring_* on macOS: wait for readiness with kqueue, then read/write.
// Same API and SQE/CQE layout as io_uring. Seekable fds complete at submit time.
// =============================================================================

.equ KQ_FD,       0
.equ KQ_CAP,      8
.equ KQ_NPENDING, 16
.equ KQ_NDONE,    24
.equ KQ_PENDING,  32        // cap SQE copies (64 bytes each)
.equ KQ_DONE,     40        // cap CQE

.equ SQE_FD,        4
.equ SQE_OFF,       8
.equ SQE_ADDR,      16
.equ SQE_LEN,       24
.equ SQE_USER_DATA, 32
.equ OP_RING_READ,  22
.equ OP_RING_WRITE, 23
.equ EV_ADD_ONESHOT, 0x11
.equ KQ_NEXT,       48        // last timer identifier
// canonical opcodes are the io_uring ones
.equ OP_RING_TIMEOUT, 11
.equ OP_RING_ACCEPT,  13
.equ OP_RING_CONNECT, 16
.equ SQE_IDENT,       40      // timer identifier, in our copy of the SQE
.equ NOTE_NSECONDS,   4
.equ MAC_SO_ERROR,    0x1007

.macro KQ_ENTER
    stp     x29, x30, [sp, #-112]!
    mov     x29, sp
    stp     x19, x20, [sp, #16]
    stp     x21, x22, [sp, #32]
    str     x23, [sp, #48]
.endm

// [sp + 64 .. 96) = struct kevent, [sp + 96 .. 112) = timespec
.macro KQ_LEAVE
    ldp     x19, x20, [sp, #16]
    ldp     x21, x22, [sp, #32]
    ldr     x23, [sp, #48]
    ldp     x29, x30, [sp], #112
    ret
.endm

// int64 axp_uring_init(ring*, u32 entries, u32 flags)
FUNC axp_uring_init
    KQ_ENTER
    mov     x19, x0
    mov     w20, w1
    mov     x9, #0
1:  str     xzr, [x19, x9]
    add     x9, x9, #8
    cmp     x9, #AXP_URING_SIZE
    b.lo    1b
    sub     w9, w20, #1
    cmp     w9, #4096
    b.hs    .Lkq_init_invalid
    str     x20, [x19, #KQ_CAP]

    mov     x0, #0                          // pending (64) + done (16)
    mov     x9, #80
    mul     x1, x20, x9
    mov     x2, #PROT_RW
    mov     x3, #0x1002                     // MAP_ANON | MAP_PRIVATE (macOS)
    mov     x4, #-1
    mov     x5, #0
    bl      _mmap
    cmn     x0, #1
    b.eq    .Lkq_init_nomem
    str     x0, [x19, #KQ_PENDING]
    add     x0, x0, x20, lsl #6
    str     x0, [x19, #KQ_DONE]
    bl      _kqueue
    tbnz    w0, #31, .Lkq_init_nomem
    sxtw    x0, w0
    str     x0, [x19, #KQ_FD]
    mov     x0, #0
    b       .Lkq_init_done
.Lkq_init_invalid:
    mov     x0, #-22
    b       .Lkq_init_done
.Lkq_init_nomem:
    mov     x0, #-12
.Lkq_init_done:
    KQ_LEAVE

// Execute the SQE at x20 and record a CQE. x19 = ring, w0 != 0 if seekable.
kq_execute:
    stp     x29, x30, [sp, #-16]!
    mov     w9, w0
    ldrb    w10, [x20]
    cmp     w10, #OP_RING_ACCEPT
    b.eq    .Lkq_accept
    cmp     w10, #OP_RING_CONNECT
    b.eq    .Lkq_connected
    cmp     w10, #OP_RING_TIMEOUT
    b.eq    .Lkq_expired
    ldr     w0, [x20, #SQE_FD]
    ldr     x1, [x20, #SQE_ADDR]
    ldr     w2, [x20, #SQE_LEN]
    ldr     x3, [x20, #SQE_OFF]
    ldrb    w10, [x20]
    cmp     w10, #OP_RING_READ
    b.ne    .Lkq_write
    cbz     w9, 1f
    bl      _pread
    b       .Lkq_result
1:  bl      _read
    b       .Lkq_result
.Lkq_write:
    cbz     w9, 1f
    bl      _pwrite
    b       .Lkq_result
1:  bl      _write
    b       .Lkq_result
.Lkq_accept:
    mov     x0, #AXP_SYS_ACCEPT
    ldrsw   x1, [x20, #SQE_FD]
    ldr     x2, [x20, #SQE_ADDR]
    ldr     x3, [x20, #SQE_OFF]             // addrlen*
    ldr     w4, [x20, #28]                  // accept flags
    bl      axp_sys                         // already returns -errno
    b       .Lkq_store
.Lkq_connected:
    sub     sp, sp, #16
    str     wzr, [sp]                       // error
    mov     w9, #4
    str     w9, [sp, #4]                    // length
    ldr     w0, [x20, #SQE_FD]
    mov     w1, #0xFFFF                     // SOL_SOCKET
    mov     w2, #MAC_SO_ERROR
    mov     x3, sp
    add     x4, sp, #4
    bl      _getsockopt
    ldr     w0, [sp]
    add     sp, sp, #16
    cbz     w0, .Lkq_store
    bl      mac_errno_of
    b       .Lkq_store
.Lkq_expired:
    mov     x0, #-62                        // -ETIME
    b       .Lkq_store
.Lkq_result:
    cmn     x0, #1
    b.ne    1f
    bl      mac_errno
.Lkq_store:
1:  ldr     x9, [x19, #KQ_NDONE]
    ldr     x10, [x19, #KQ_DONE]
    add     x10, x10, x9, lsl #4
    ldr     x11, [x20, #SQE_USER_DATA]
    mov     w12, w0                         // res, flags = 0
    stp     x11, x12, [x10]
    add     x9, x9, #1
    str     x9, [x19, #KQ_NDONE]
    ldp     x29, x30, [sp], #16
    ret

// int64 axp_uring_submit(ring*, const sqe*)   -> 1 / -errno
FUNC axp_uring_submit
    KQ_ENTER
    mov     x19, x0
    mov     x20, x1
    ldr     x9, [x19, #KQ_NPENDING]
    ldr     x10, [x19, #KQ_NDONE]
    add     x9, x9, x10
    ldr     x10, [x19, #KQ_CAP]
    cmp     x9, x10
    b.hs    .Lkq_busy
    ldrb    w9, [x20]
    cmp     w9, #OP_RING_READ
    b.eq    1f
    cmp     w9, #OP_RING_WRITE
    b.eq    1f
    cmp     w9, #OP_RING_ACCEPT
    b.eq    .Lkq_queue
    cmp     w9, #OP_RING_CONNECT
    b.eq    .Lkq_connect
    cmp     w9, #OP_RING_TIMEOUT
    b.eq    .Lkq_timer
    b       .Lkq_bad
.Lkq_connect:                               // start it without blocking
    sub     sp, sp, #16
    ldr     w0, [x20, #SQE_FD]
    mov     w1, #3                          // F_GETFL
    bl      _fcntl
    sxtw    x21, w0
    tbnz    x21, #63, .Lkq_bad_fd
    orr     x9, x21, #MAC_O_NONBLOCK
    str     x9, [sp]                        // variadic argument
    ldr     w0, [x20, #SQE_FD]
    mov     w1, #MAC_F_SETFL
    bl      _fcntl
    mov     x0, #AXP_SYS_CONNECT
    ldrsw   x1, [x20, #SQE_FD]
    ldr     x2, [x20, #SQE_ADDR]
    ldr     x3, [x20, #SQE_OFF]             // addrlen
    bl      axp_sys
    mov     x22, x0
    str     x21, [sp]                       // restore the blocking mode
    ldr     w0, [x20, #SQE_FD]
    mov     w1, #MAC_F_SETFL
    bl      _fcntl
    add     sp, sp, #16
    cmn     x22, #115                       // -EINPROGRESS
    b.eq    .Lkq_queue
    ldr     x9, [x19, #KQ_NDONE]            // finished at once
    ldr     x10, [x19, #KQ_DONE]
    add     x10, x10, x9, lsl #4
    ldr     x11, [x20, #SQE_USER_DATA]
    mov     w12, w22
    stp     x11, x12, [x10]
    add     x9, x9, #1
    str     x9, [x19, #KQ_NDONE]
    b       .Lkq_accepted
.Lkq_bad_fd:
    add     sp, sp, #16
    mov     x0, #-9
    b       .Lkq_submit_done
.Lkq_timer:
    ldr     x9, [x20, #SQE_ADDR]            // struct { i64 sec, i64 nsec }
    ldp     x10, x11, [x9]
    movz    x12, #0xCA00
    movk    x12, #0x3B9A, lsl #16
    madd    x10, x10, x12, x11
    ldr     x9, [x19, #KQ_NEXT]
    add     x9, x9, #1
    str     x9, [x19, #KQ_NEXT]
    str     x9, [sp, #64]                   // struct kevent
    mov     w11, #-7                        // EVFILT_TIMER
    strh    w11, [sp, #72]
    mov     w11, #EV_ADD_ONESHOT
    strh    w11, [sp, #74]
    mov     w11, #NOTE_NSECONDS
    str     w11, [sp, #76]
    stp     x10, xzr, [sp, #80]
    ldr     x0, [x19, #KQ_FD]
    add     x1, sp, #64
    mov     w2, #1
    mov     x3, #0
    mov     w4, #0
    mov     x5, #0
    bl      _kevent
    tbnz    w0, #31, .Lkq_bad
    ldr     x9, [x19, #KQ_NEXT]
    str     x9, [x20, #SQE_IDENT]           // copied with the SQE below
    b       .Lkq_queue
1:  ldr     w0, [x20, #SQE_FD]
    mov     x1, #0
    mov     w2, #1                          // SEEK_CUR
    bl      _lseek
    tbnz    x0, #63, .Lkq_queue
    mov     w0, #1
    bl      kq_execute
    b       .Lkq_accepted
.Lkq_queue:
    ldr     x9, [x19, #KQ_NPENDING]
    ldr     x10, [x19, #KQ_PENDING]
    add     x10, x10, x9, lsl #6
.irp off, 0, 16, 32, 48
    ldp     x11, x12, [x20, #\off]
    stp     x11, x12, [x10, #\off]
.endr
    add     x9, x9, #1
    str     x9, [x19, #KQ_NPENDING]
.Lkq_accepted:
    mov     x0, #1
    b       .Lkq_submit_done
.Lkq_busy:
    mov     x0, #-16
    b       .Lkq_submit_done
.Lkq_bad:
    mov     x0, #-22
.Lkq_submit_done:
    KQ_LEAVE

// w9 = kqueue filter of the SQE at x20 (EVFILT_READ = -1, WRITE = -2)
.macro KQ_FILTER
    ldrb    w9, [x20]
    cmp     w9, #OP_RING_READ
    ccmp    w9, #OP_RING_ACCEPT, #4, ne     // Z=1 for read and accept
    mov     w9, #-1
    mov     w10, #-2
    csel    w9, w9, w10, eq
.endm

// int64 axp_uring_wait(ring*, cqe* out, u64 spins)   -> 0 / -errno
FUNC axp_uring_wait
    KQ_ENTER
    mov     x19, x0
    mov     x21, x1                         // out
    mov     x22, x2                         // spins
.Lkq_check:
    ldr     x9, [x19, #KQ_NDONE]
    cbnz    x9, .Lkq_ready
    ldr     x9, [x19, #KQ_NPENDING]
    cbz     x9, .Lkq_none

    mov     x23, #0                         // register every pending SQE
.Lkq_arm:
    ldr     x20, [x19, #KQ_PENDING]
    add     x20, x20, x23, lsl #6
    ldrb    w9, [x20]
    cmp     w9, #OP_RING_TIMEOUT            // armed once, at submit
    b.eq    .Lkq_armed
    ldr     w11, [x20, #SQE_FD]             // ident
    KQ_FILTER
    str     x11, [sp, #64]
    strh    w9, [sp, #72]
    mov     w9, #EV_ADD_ONESHOT
    strh    w9, [sp, #74]
    str     wzr, [sp, #76]
    stp     xzr, xzr, [sp, #80]
    ldr     x0, [x19, #KQ_FD]
    add     x1, sp, #64
    mov     w2, #1
    mov     x3, #0
    mov     w4, #0
    mov     x5, #0
    bl      _kevent
    tbnz    w0, #31, .Lkq_io_error
.Lkq_armed:
    add     x23, x23, #1
    ldr     x9, [x19, #KQ_NPENDING]
    cmp     x23, x9
    b.lo    .Lkq_arm

    stp     xzr, xzr, [sp, #96]             // timespec {0, 0}
    ldr     x0, [x19, #KQ_FD]
    mov     x1, #0
    mov     w2, #0
    add     x3, sp, #64
    mov     w4, #1
    add     x5, sp, #96
    cmp     x22, #0
    csel    x5, x5, xzr, ne                 // spins left: do not block; none left: sleep
    bl      _kevent
    cmp     w0, #0
    b.gt    .Lkq_event
    b.eq    .Lkq_nothing
    bl      ___error
    ldr     w9, [x0]
    cmp     w9, #4                          // EINTR
    b.eq    .Lkq_check
    b       .Lkq_io_error
.Lkq_nothing:
    cbz     x22, .Lkq_check
    sub     x22, x22, #1
    yield
    b       .Lkq_check

.Lkq_event:                                 // find the oldest pending SQE matching (fd, filter)
    mov     x23, #0
.Lkq_find:
    ldr     x9, [x19, #KQ_NPENDING]
    cmp     x23, x9
    b.hs    .Lkq_check
    ldr     x20, [x19, #KQ_PENDING]
    add     x20, x20, x23, lsl #6
    ldr     x12, [sp, #64]                  // ident
    ldrsh   w10, [sp, #72]                  // filter
    ldrb    w9, [x20]
    cmn     w10, #7                         // EVFILT_TIMER
    b.ne    2f
    cmp     w9, #OP_RING_TIMEOUT
    b.ne    1f
    ldr     x11, [x20, #SQE_IDENT]
    cmp     x11, x12
    b.eq    .Lkq_matched
    b       1f
2:  cmp     w9, #OP_RING_TIMEOUT
    b.eq    1f
    ldr     w11, [x20, #SQE_FD]
    cmp     x11, x12
    b.ne    1f
    KQ_FILTER
    ldrsh   w10, [sp, #72]
    cmp     w9, w10
    b.eq    .Lkq_matched
1:  add     x23, x23, #1
    b       .Lkq_find
.Lkq_matched:
    mov     w0, #0
    bl      kq_execute
    ldr     x9, [x19, #KQ_NPENDING]         // remove it from the pending queue
    sub     x9, x9, #1
    str     x9, [x19, #KQ_NPENDING]
    sub     x9, x9, x23
    lsl     x9, x9, #3                      // qwords behind it
2:  cbz     x9, .Lkq_check
    ldr     x10, [x20, #64]
    str     x10, [x20], #8
    sub     x9, x9, #1
    b       2b

.Lkq_ready:
    ldr     x10, [x19, #KQ_DONE]
    ldp     x11, x12, [x10]
    stp     x11, x12, [x21]
    sub     x9, x9, #1
    str     x9, [x19, #KQ_NDONE]
    lsl     x9, x9, #1                      // remaining qwords
3:  cbz     x9, 4f
    ldr     x11, [x10, #16]
    str     x11, [x10], #8
    sub     x9, x9, #1
    b       3b
4:  mov     x0, #0
    b       .Lkq_wait_done
.Lkq_io_error:
    mov     x0, #-5
    b       .Lkq_wait_done
.Lkq_none:
    mov     x0, #-22
.Lkq_wait_done:
    KQ_LEAVE

// void axp_uring_close(ring*)
FUNC axp_uring_close
    KQ_ENTER
    mov     x19, x0
    ldr     x9, [x19, #KQ_PENDING]
    cbz     x9, 1f
    ldr     x0, [x19, #KQ_FD]
    bl      _close
    ldr     x0, [x19, #KQ_PENDING]
    ldr     x1, [x19, #KQ_CAP]
    mov     x9, #80
    mul     x1, x1, x9
    bl      _munmap
    str     xzr, [x19, #KQ_PENDING]
1:  KQ_LEAVE
