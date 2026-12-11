// =============================================================================
// Logical syscall dispatcher for Linux ARM64
//
// ARM64 does not keep the I-cache coherent with the D-cache. When a region is
// made executable through AXP_SYS_MPROTECT the dispatcher flushes it, so the
// same JIT bytecode works on every architecture.
// =============================================================================

.equ LINUX_ENOSYS, 38

// int64 axp_sys(u64 id, a1, a2, a3, a4, a5, a6)   (AAPCS64)
// Returns the kernel result; errors are -errno.
FUNC axp_sys
    cmp     x0, #AXP_SYS_COUNT
    b.hs    .Lsys_nosys
    cmp     x0, #AXP_SYS_CLOCK_MONOTONIC
    b.eq    .Lsys_clock
    cmp     x0, #AXP_SYS_CLOCK_REALTIME
    b.eq    .Lsys_clock_realtime
    cmp     x0, #AXP_SYS_SLEEP_NS
    b.eq    .Lsys_sleep_ns
    cmp     x0, #AXP_SYS_SPAWN
    b.eq    .Lsys_spawn
    cmp     x0, #AXP_SYS_WAIT
    b.eq    .Lsys_wait
    cmp     x0, #AXP_SYS_FSTAT
    b.eq    .Lsys_fstat
    cmp     x0, #AXP_SYS_UNLINK
    b.eq    .Lsys_unlink
    cmp     x0, #AXP_SYS_MKDIR
    b.eq    .Lsys_mkdir
    cmp     x0, #AXP_SYS_GETCWD
    b.eq    .Lsys_getcwd
    cmp     x0, #AXP_SYS_PIPE
    b.eq    .Lsys_pipe
    cmp     x0, #AXP_SYS_CHDIR
    b.eq    .Lsys_chdir
    cmp     x0, #AXP_SYS_ISATTY
    b.eq    .Lsys_isatty
    ADDR    x8, axp_sys_table
    ldr     w8, [x8, x0, lsl #2]            // native syscall number
    mov     x9, x0                          // id
    mov     x0, x1
    mov     x1, x2
    mov     x2, x3
    mov     x3, x4
    mov     x4, x5
    mov     x5, x6
    cmp     x9, #AXP_SYS_MPROTECT
    b.eq    .Lsys_mprotect
    svc     #0
    ret
.Lsys_nosys:
    mov     x0, #-LINUX_ENOSYS
    ret

.Lsys_mprotect:                             // the kernel preserves x2, x10, x11
    mov     x10, x0                         // addr
    mov     x11, x1                         // len
    svc     #0
    cbnz    x0, .Lsys_done
    tbz     w2, #2, .Lsys_done              // no PROT_EXEC
    tbz     w2, #0, .Lsys_done              // cannot flush what cannot be read
    add     x11, x10, x11                   // end of the region
    mrs     x12, ctr_el0
    mov     x13, #4
    ubfx    x14, x12, #16, #4
    lsl     x14, x13, x14                   // D-cache line
    and     x15, x12, #15
    lsl     x15, x13, x15                   // I-cache line
    mov     x16, x10
.Lsys_clean:
    cmp     x16, x11
    b.hs    .Lsys_clean_done
    dc      cvau, x16
    add     x16, x16, x14
    b       .Lsys_clean
.Lsys_clean_done:
    dsb     ish
    mov     x16, x10
.Lsys_inval:
    cmp     x16, x11
    b.hs    .Lsys_inval_done
    ic      ivau, x16
    add     x16, x16, x15
    b       .Lsys_inval
.Lsys_inval_done:
    dsb     ish
    isb
.Lsys_done:
    ret


.Lsys_clock:
    sub     sp, sp, #16                     // struct timespec
    mov     x0, #1                          // CLOCK_MONOTONIC
    mov     x1, sp
    mov     x8, #113                        // clock_gettime
    svc     #0
    tbnz    x0, #63, 1f
    ldp     x1, x2, [sp]
    movz    x3, #0xCA00
    movk    x3, #0x3B9A, lsl #16            // 1e9
    madd    x0, x1, x3, x2
1:  add     sp, sp, #16
    ret

.Lsys_clock_realtime:
    sub     sp, sp, #16
    mov     x0, #0                          // CLOCK_REALTIME
    mov     x1, sp
    mov     x8, #113
    svc     #0
    tbnz    x0, #63, 1f
    ldp     x1, x2, [sp]
    movz    x3, #0xCA00
    movk    x3, #0x3B9A, lsl #16           // 1e9
    madd    x0, x1, x3, x2
1:  add     sp, sp, #16
    ret

.Lsys_sleep_ns:
    tbnz    x1, #63, .Lsys_sleep_invalid
    movz    x2, #0xCA00
    movk    x2, #0x3B9A, lsl #16           // 1e9
    udiv    x3, x1, x2
    msub    x4, x3, x2, x1
    sub     sp, sp, #16
    stp     x3, x4, [sp]
    mov     x0, sp
    mov     x1, #0
    mov     x8, #101                        // nanosleep
    svc     #0
    add     sp, sp, #16
    ret
.Lsys_sleep_invalid:
    mov     x0, #-22                       // -EINVAL
    ret

// vfork: the parent is suspended and shares memory, so the child can report
// why execve failed through [sp].
.Lsys_spawn:                                // (path, argv, envp)
    sub     sp, sp, #16
    str     xzr, [sp]
    mov     x9, x1
    mov     x10, x2
    mov     x11, x3
    mov     x0, #0x4111                     // CLONE_VM | CLONE_VFORK | SIGCHLD
    mov     x1, #0
    mov     x2, #0
    mov     x3, #0
    mov     x4, #0
    mov     x8, #220                        // clone
    svc     #0
    cbnz    x0, 1f
    mov     x0, x9
    mov     x1, x10
    mov     x2, x11
    mov     x8, #221                        // execve
    svc     #0
    str     x0, [sp]                        // -errno
    mov     x0, #127
    mov     x8, #94
    svc     #0
1:  tbnz    x0, #63, 2f
    ldr     x9, [sp]
    cbz     x9, 2f
    mov     x1, #0                          // reap the failed child
    mov     x2, #0
    mov     x3, #0
    mov     x8, #260                        // wait4
    svc     #0
    ldr     x0, [sp]
2:  add     sp, sp, #16
    ret

.Lsys_wait:                                 // (pid, flags)
    sub     sp, sp, #16
    mov     x0, x1
    and     x2, x2, #1                      // WNOHANG
    mov     x1, sp
    mov     x3, #0
    mov     x8, #260
    svc     #0
    tbnz    x0, #63, 3f
    cbz     x0, 2f
    ldr     w9, [sp]
    and     w10, w9, #0x7F                  // terminating signal
    ubfx    w0, w9, #8, #8
    cbz     w10, 3f
    add     w0, w10, #128
    b       3f
2:  mov     x0, #-11                        // -EAGAIN
3:  add     sp, sp, #16
    ret

.Lsys_fstat:                                // (fd, axp_stat*)
    sub     sp, sp, #272                    // struct statx
    mov     x9, x2
    mov     x0, x1
    ADDR    x1, empty_path
    mov     x2, #0x1000                     // AT_EMPTY_PATH
    mov     x3, #0x7FF                      // STATX_BASIC_STATS
    mov     x4, sp
    mov     x8, #291                        // statx
    svc     #0
    tbnz    x0, #63, 1f
    ldr     x10, [sp, #40]                  // stx_size
    str     x10, [x9, #AXP_STAT_SIZE]
    ldrh    w10, [sp, #28]                  // stx_mode
    str     x10, [x9, #AXP_STAT_MODE]
    ldr     x10, [sp, #112]                 // stx_mtime
    ldr     w11, [sp, #120]
    movz    x12, #0xCA00
    movk    x12, #0x3B9A, lsl #16
    madd    x10, x10, x12, x11
    str     x10, [x9, #AXP_STAT_MTIME_NS]
1:  add     sp, sp, #272
    ret

.Lsys_unlink:                               // (path, flags)
    and     x2, x2, #0x200                  // AT_REMOVEDIR
    mov     x0, #-100
    mov     x8, #35                         // unlinkat
    svc     #0
    ret
.Lsys_mkdir:                                // (path, mode)
    mov     x0, #-100
    mov     x8, #34                         // mkdirat
    svc     #0
    ret
.Lsys_getcwd:                               // (buffer, capacity) -> bytes excluding NUL
    mov     x0, x1
    mov     x1, x2
    mov     x8, #17                         // getcwd
    svc     #0
    tbnz    x0, #63, .Lsys_getcwd_done
    sub     x0, x0, #1                      // Linux includes the NUL in its result
.Lsys_getcwd_done:
    ret
.Lsys_pipe:                                 // (u64 handles[2])
    mov     x9, x1
    mov     x0, x9
    mov     x1, xzr
    mov     x8, #59                         // pipe2
    svc     #0
    tbnz    x0, #63, .Lsys_pipe_done
    ldr     w10, [x9]
    ldr     w11, [x9, #4]
    str     x10, [x9]
    str     x11, [x9, #8]
    mov     x0, xzr
.Lsys_pipe_done:
    ret
.Lsys_chdir:                                // (path)
    mov     x0, x1
    mov     x8, #49                         // chdir
    svc     #0
    ret
.Lsys_isatty:                               // ioctl(TCGETS)
    sub     sp, sp, #64
    mov     x0, x1
    mov     x1, #0x5401                     // TCGETS
    mov     x2, sp
    mov     x8, #29                         // ioctl
    svc     #0
    cmp     x0, #0
    cset    x0, ge
    add     sp, sp, #64
    ret

empty_path:
    .byte   0
// Order MUST match spec/sys_ids.inc
.balign 4
axp_sys_table:
    .word 63        // READ
    .word 64        // WRITE
    .word 56        // OPENAT
    .word 57        // CLOSE
    .word 222       // MMAP
    .word 215       // MUNMAP
    .word 226       // MPROTECT
    .word 94        // EXIT -> exit_group
    .word 198       // SOCKET
    .word 425       // URING_SETUP
    .word 426       // URING_ENTER
    .word 435       // CLONE3
    .word 95        // WAITID
    .word 129       // KILL
    .word 200       // BIND
    .word 201       // LISTEN
    .word 242       // ACCEPT -> accept4
    .word 203       // CONNECT
    .word 208       // SETSOCKOPT
    .word 210       // SHUTDOWN
    .word 0         // CLOCK_MONOTONIC (handled above)
    .word 278       // GETRANDOM
    .word 0, 0      // SPAWN, WAIT (handled above)
    .word 62        // LSEEK
    .word 0, 0, 0   // FSTAT, UNLINK, MKDIR (handled above)
    .word 0, 0      // CLOCK_REALTIME, SLEEP_NS (handled above)
    .word 17        // GETCWD
    .word 59        // PIPE -> pipe2
    .word 49        // CHDIR
    .word 29        // ISATTY -> ioctl handler
.if (. - axp_sys_table) / 4 != AXP_SYS_COUNT
    .error "syscall table does not match spec/sys_ids.inc"
.endif
.balign 4
