// =============================================================================
// Hybrid adaptive I/O on io_uring
// ARM64 is weakly ordered: read kernel-written indices with LDAR and publish
// our own indices with STLR.
// =============================================================================

.equ IORING_SETUP_SQPOLL,     2
.equ IORING_ENTER_GETEVENTS,  1
.equ IORING_ENTER_SQ_WAKEUP,  2
.equ IORING_SQ_NEED_WAKEUP,   1
.equ IORING_OFF_SQ_RING,      0
.equ IORING_OFF_CQ_RING,      0x8000000
.equ IORING_OFF_SQES,         0x10000000
.equ MAP_SHARED_POPULATE,     0x8001
.equ LINUX_EINTR,             4
.equ LINUX_EBADF,             9
.equ LINUX_EBUSY,             16
.equ URING_PARAMS_SIZE,       120
.equ SQE_SIZE,                64

// x0 = mmap(len = x1) of the ring fd at offset x2. x19 = ring
uring_map:
    mov     x6, x2                          // a6 = offset
    mov     x2, x1                          // a2 = len
    mov     x0, #AXP_SYS_MMAP
    mov     x1, #0
    mov     x3, #PROT_RW
    mov     x4, #MAP_SHARED_POPULATE
    ldr     x5, [x19, #URING_FD]
    b       axp_sys

// x9 = base + u32 params[off]; store into ring[field]
.macro RING_PTR off, field
    ldr     w9, [sp, #\off]
    add     x9, x0, x9
    str     x9, [x19, #\field]
.endm

// int64 axp_uring_init(ring*, u32 entries, u32 flags)   -> 0 / -errno
FUNC axp_uring_init
    stp     x29, x30, [sp, #-32]!
    stp     x19, x20, [sp, #16]
    mov     x19, x0                         // ring
    sub     sp, sp, #128                    // params
    mov     x9, #0
1:  str     xzr, [sp, x9]
    add     x9, x9, #8
    cmp     x9, #URING_PARAMS_SIZE
    b.lo    1b
    mov     x9, #0
2:  str     xzr, [x19, x9]
    add     x9, x9, #8
    cmp     x9, #AXP_URING_SIZE
    b.lo    2b
    mov     x9, #-1                         // a failed ring owns no descriptor
    str     x9, [x19, #URING_FD]
    str     w2, [sp, #8]                    // params.flags
    mov     w2, w2
    str     x2, [x19, #URING_FLAGS]
    mov     w9, #100                        // sq_thread_idle (ms)
    str     w9, [sp, #16]

    mov     w2, w1                          // entries
    mov     x0, #AXP_SYS_URING_SETUP
    mov     x1, x2
    mov     x2, sp
    bl      axp_sys
    tbnz    x0, #63, .Luring_out
    str     x0, [x19, #URING_FD]

    // SQ ring: sq_off.array + sq_entries * 4
    ldr     w1, [sp, #64]
    ldr     w9, [sp, #0]
    add     x1, x1, x9, lsl #2
    str     x1, [x19, #URING_SQ_LEN]
    mov     x2, #IORING_OFF_SQ_RING
    bl      uring_map
    cmn     x0, #4095
    b.hs    .Luring_fail
    str     x0, [x19, #URING_SQ_MAP]
    RING_PTR 40, URING_SQ_HEAD
    RING_PTR 44, URING_SQ_TAIL
    ldr     w9, [sp, #48]
    ldr     w9, [x0, x9]
    str     x9, [x19, #URING_SQ_MASK]
    RING_PTR 56, URING_SQ_FLAGS
    RING_PTR 64, URING_SQ_ARRAY
    ldr     w9, [sp, #0]
    str     x9, [x19, #URING_SQ_ENTRIES]

    // CQ ring: cq_off.cqes + cq_entries * 16
    ldr     w1, [sp, #100]
    ldr     w9, [sp, #4]
    add     x1, x1, x9, lsl #4
    str     x1, [x19, #URING_CQ_LEN]
    mov     x2, #IORING_OFF_CQ_RING
    bl      uring_map
    cmn     x0, #4095
    b.hs    .Luring_fail
    str     x0, [x19, #URING_CQ_MAP]
    RING_PTR 80, URING_CQ_HEAD
    RING_PTR 84, URING_CQ_TAIL
    ldr     w9, [sp, #88]
    ldr     w9, [x0, x9]
    str     x9, [x19, #URING_CQ_MASK]
    RING_PTR 100, URING_CQES

    ldr     w1, [sp, #0]
    lsl     x1, x1, #6                      // * SQE_SIZE
    str     x1, [x19, #URING_SQES_LEN]
    mov     x2, #IORING_OFF_SQES
    bl      uring_map
    cmn     x0, #4095
    b.hs    .Luring_fail
    str     x0, [x19, #URING_SQES]
    mov     x0, #0
    b       .Luring_out
.Luring_fail:
    mov     x20, x0
    mov     x0, x19
    bl      axp_uring_close
    mov     x0, x20
.Luring_out:
    add     sp, sp, #128
    ldp     x19, x20, [sp, #16]
    ldp     x29, x30, [sp], #32
    ret

// x0 = IO_URING_ENTER(fd = x1, to_submit = x2, min_complete = x3, flags = x4)
.macro ENTER_ARGS
    mov     x0, #AXP_SYS_URING_ENTER
    mov     x5, #0
    mov     x6, #0
.endm

// int64 axp_uring_submit(ring*, const sqe* /* 64 byte */)   -> 1 / -errno
FUNC axp_uring_submit
    mov     x8, x0                          // ring
    ldr     x9, [x8, #URING_SQES]
    cbz     x9, .Lsubmit_bad                // failed or closed ring
    ldr     x9, [x8, #URING_SQ_TAIL]
    ldr     w10, [x9]                       // tail
    ldr     x11, [x8, #URING_SQ_HEAD]
    ldar    w11, [x11]
    sub     w11, w10, w11
    ldr     w12, [x8, #URING_SQ_ENTRIES]
    cmp     w11, w12
    b.hs    .Lsubmit_full
    ldr     w11, [x8, #URING_SQ_MASK]
    and     w11, w10, w11                   // slot index
    ldr     x12, [x8, #URING_SQ_ARRAY]
    str     w11, [x12, x11, lsl #2]
    ldr     x12, [x8, #URING_SQES]
    add     x12, x12, x11, lsl #6
    ldp     x13, x14, [x1, #0]
    stp     x13, x14, [x12, #0]
    ldp     x13, x14, [x1, #16]
    stp     x13, x14, [x12, #16]
    ldp     x13, x14, [x1, #32]
    stp     x13, x14, [x12, #32]
    ldp     x13, x14, [x1, #48]
    stp     x13, x14, [x12, #48]
    add     w10, w10, #1
    stlr    w10, [x9]                       // publish

    ldr     x9, [x8, #URING_FLAGS]
    tbz     x9, #1, .Lsubmit_enter          // bit SQPOLL
    dmb     ish
    ldr     x9, [x8, #URING_SQ_FLAGS]
    ldr     w9, [x9]
    tbz     w9, #0, .Lsubmit_polled         // bit NEED_WAKEUP
    stp     x29, x30, [sp, #-16]!
    ldr     x1, [x8, #URING_FD]
    mov     x2, #1
    mov     x3, #0
    mov     x4, #IORING_ENTER_SQ_WAKEUP
    ENTER_ARGS
    bl      axp_sys
    ldp     x29, x30, [sp], #16
    tbnz    x0, #63, .Lsubmit_done
.Lsubmit_polled:
    mov     x0, #1
.Lsubmit_done:
    ret
.Lsubmit_enter:
    ldr     x1, [x8, #URING_FD]
    mov     x2, #1                          // to_submit
    mov     x3, #0
    mov     x4, #0
    ENTER_ARGS
    b       axp_sys
.Lsubmit_full:
    mov     x0, #-LINUX_EBUSY
    ret
.Lsubmit_bad:
    mov     x0, #-LINUX_EBADF
    ret

// int64 axp_uring_wait(ring*, cqe* out /* 16 byte */, u64 spins)  -> 0 / -errno
FUNC axp_uring_wait
    stp     x29, x30, [sp, #-48]!
    stp     x19, x20, [sp, #16]
    str     x21, [sp, #32]
    mov     x19, x0                         // ring
    mov     x20, x1                         // out
    mov     x21, x2                         // spins
    ldr     x9, [x19, #URING_SQES]
    mov     x0, #-LINUX_EBADF
    cbz     x9, .Lwait_out
.Lwait_check:
    ldr     x9, [x19, #URING_CQ_HEAD]
    ldr     w10, [x9]                       // head
    ldr     x11, [x19, #URING_CQ_TAIL]
    ldar    w11, [x11]
    cmp     w10, w11
    b.ne    .Lwait_ready
    cbz     x21, .Lwait_sleep
    sub     x21, x21, #1
    yield
    b       .Lwait_check
.Lwait_sleep:
    ldr     x1, [x19, #URING_FD]
    mov     x2, #0                          // to_submit
    mov     x3, #1                          // min_complete
    mov     x4, #IORING_ENTER_GETEVENTS
    ENTER_ARGS
    bl      axp_sys
    tbz     x0, #63, .Lwait_check
    cmn     x0, #LINUX_EINTR
    b.eq    .Lwait_check
    b       .Lwait_out
.Lwait_ready:
    ldr     w11, [x19, #URING_CQ_MASK]
    and     w11, w10, w11
    ldr     x12, [x19, #URING_CQES]
    add     x12, x12, x11, lsl #4           // * 16 byte / CQE
    ldp     x13, x14, [x12]
    stp     x13, x14, [x20]
    add     w10, w10, #1
    stlr    w10, [x9]                       // give the slot back to the kernel
    mov     x0, #0
.Lwait_out:
    ldp     x19, x20, [sp, #16]
    ldr     x21, [sp, #32]
    ldp     x29, x30, [sp], #48
    ret

// Unmap ring[ptr_off] if it was mapped
.macro URING_UNMAP ptr_off, len_off
    ldr     x1, [x19, #\ptr_off]
    cbz     x1, .Lunmap\@
    ldr     x2, [x19, #\len_off]
    mov     x0, #AXP_SYS_MUNMAP
    bl      axp_sys
    str     xzr, [x19, #\ptr_off]
.Lunmap\@:
.endm

// void axp_uring_close(ring*)   only for a ring that axp_uring_init has seen
FUNC axp_uring_close
    stp     x29, x30, [sp, #-32]!
    str     x19, [sp, #16]
    mov     x19, x0
    URING_UNMAP URING_SQES, URING_SQES_LEN
    URING_UNMAP URING_CQ_MAP, URING_CQ_LEN
    URING_UNMAP URING_SQ_MAP, URING_SQ_LEN
    ldr     x1, [x19, #URING_FD]
    mov     x0, #AXP_SYS_CLOSE
    bl      axp_sys
    mov     x9, #-1
    str     x9, [x19, #URING_FD]
    ldr     x19, [sp, #16]
    ldp     x29, x30, [sp], #32
    ret
