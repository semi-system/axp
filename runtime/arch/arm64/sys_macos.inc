// =============================================================================
// Logical syscalls on macOS ARM64: call libSystem (Apple AAPCS64: variadic
// arguments go on the stack). IDs, flags and errno keep the canonical AXP (Linux) values.
// =============================================================================

.equ MAC_O_NONBLOCK, 4
.equ MAC_MAP_ANON,   0x1000
.equ MAC_AT_FDCWD,   -2
.equ MAC_AF_INET6,   30
.equ MAC_F_SETFL,    4

.macro SYS_CASE id, label
    cmp     x0, #\id
    b.eq    \label
.endm

// if bit `linux` of w9 is set, set `mac` in w2
.macro MAC_FLAG linux, mac
    tst     w9, #\linux
    b.eq    .Lflag\@
    orr     w2, w2, #\mac
.Lflag\@:
.endm

// int64 axp_sys(u64 id, a1..a6)
FUNC axp_sys
    stp     x29, x30, [sp, #-48]!
    mov     x29, sp
    stp     x1, x2, [sp, #16]               // a1, a2 (needed again after the call)
    str     x3, [sp, #32]                   // a3
    SYS_CASE AXP_SYS_READ,     .Lm_read
    SYS_CASE AXP_SYS_WRITE,    .Lm_write
    SYS_CASE AXP_SYS_OPENAT,   .Lm_openat
    SYS_CASE AXP_SYS_CLOSE,    .Lm_close
    SYS_CASE AXP_SYS_MMAP,     .Lm_mmap
    SYS_CASE AXP_SYS_MUNMAP,   .Lm_munmap
    SYS_CASE AXP_SYS_MPROTECT, .Lm_mprotect
    SYS_CASE AXP_SYS_EXIT,     .Lm_exit
    SYS_CASE AXP_SYS_SOCKET,   .Lm_socket
    SYS_CASE AXP_SYS_KILL,     .Lm_kill
    SYS_CASE AXP_SYS_BIND,       .Lm_bind
    SYS_CASE AXP_SYS_LISTEN,     .Lm_listen
    SYS_CASE AXP_SYS_ACCEPT,     .Lm_accept
    SYS_CASE AXP_SYS_CONNECT,    .Lm_connect
    SYS_CASE AXP_SYS_SETSOCKOPT, .Lm_setsockopt
    SYS_CASE AXP_SYS_SHUTDOWN,   .Lm_shutdown
    SYS_CASE AXP_SYS_CLOCK_MONOTONIC, .Lm_clock
    SYS_CASE AXP_SYS_CLOCK_REALTIME, .Lm_clock_realtime
    SYS_CASE AXP_SYS_SLEEP_NS,      .Lm_sleep_ns
    SYS_CASE AXP_SYS_GETRANDOM,  .Lm_getrandom
    SYS_CASE AXP_SYS_SPAWN,      .Lm_spawn
    SYS_CASE AXP_SYS_WAIT,       .Lm_wait
    SYS_CASE AXP_SYS_LSEEK,      .Lm_lseek
    SYS_CASE AXP_SYS_FSTAT,      .Lm_fstat
    SYS_CASE AXP_SYS_UNLINK,     .Lm_unlink
    SYS_CASE AXP_SYS_MKDIR,      .Lm_mkdir
    SYS_CASE AXP_SYS_GETCWD,     .Lm_getcwd
    SYS_CASE AXP_SYS_PIPE,       .Lm_pipe
    SYS_CASE AXP_SYS_CHDIR,      .Lm_chdir
    SYS_CASE AXP_SYS_ISATTY,     .Lm_isatty
    mov     x0, #-38                        // -ENOSYS (URING_*, CLONE3, WAITID)
    b       .Lm_done

.Lm_read:
    mov     x0, x1
    mov     x1, x2
    mov     x2, x3
    bl      _read
    b       .Lm_check
.Lm_write:
    mov     x0, x1
    mov     x1, x2
    mov     x2, x3
    bl      _write
    b       .Lm_check

.Lm_openat:                                 // dirfd, path, flags, mode
    sub     sp, sp, #16
    str     x4, [sp]                        // mode (variadic)
    mov     w9, w3
    mov     x0, x1
    mov     x10, #MAC_AT_FDCWD
    cmn     x0, #100
    csel    x0, x10, x0, eq
    mov     x1, x2
    and     w2, w9, #3                      // O_ACCMODE values are identical
    MAC_FLAG 0x40,  0x200                   // O_CREAT
    MAC_FLAG 0x80,  0x800                   // O_EXCL
    MAC_FLAG 0x200, 0x400                   // O_TRUNC
    MAC_FLAG 0x400, 8                       // O_APPEND
    MAC_FLAG 0x800, MAC_O_NONBLOCK
    bl      _openat
    add     sp, sp, #16
    b       .Lm_int

.Lm_close:
    mov     x0, x1
    bl      _close
    b       .Lm_int

.Lm_mmap:                                   // addr, len, prot, flags, fd, off
    mov     x0, x1
    mov     x1, x2
    mov     x2, x3
    mov     w9, #0x13                       // SHARED, PRIVATE, FIXED
    and     w3, w4, w9
    tbz     w4, #5, 1f                      // MAP_ANONYMOUS
    orr     w3, w3, #MAC_MAP_ANON
1:  mov     x4, x5
    mov     x5, x6
    bl      _mmap
    b       .Lm_check

.Lm_munmap:
    mov     x0, x1
    mov     x1, x2
    bl      _munmap
    b       .Lm_int

.Lm_mprotect:
    mov     x0, x1
    mov     x1, x2
    mov     x2, x3
    bl      _mprotect
    sxtw    x0, w0
    cbnz    x0, .Lm_check
    ldr     x9, [sp, #32]
    tbz     w9, #2, .Lm_done                // no PROT_EXEC
    ldp     x0, x1, [sp, #16]
    bl      _sys_icache_invalidate
    mov     x0, #0
    b       .Lm_done

.Lm_exit:
    mov     x0, x1
    bl      __exit

.Lm_socket:                                 // domain, type, protocol
    mov     x0, x1
    mov     x9, #MAC_AF_INET6
    cmp     x0, #10
    csel    x0, x9, x0, eq
    and     w1, w2, #0xF
    mov     x2, x3
    bl      _socket
    sxtw    x0, w0
    tbnz    x0, #63, .Lm_check
    ldr     x9, [sp, #24]                   // original type
    tbz     w9, #11, .Lm_done               // SOCK_NONBLOCK = 0x800
    str     x0, [sp, #40]
    sub     sp, sp, #16
    mov     x9, #MAC_O_NONBLOCK
    str     x9, [sp]
    mov     x1, #MAC_F_SETFL
    bl      _fcntl
    add     sp, sp, #16
    ldr     x0, [sp, #40]
    b       .Lm_done

.Lm_kill:
    mov     x0, x1
    mov     x1, x2
    bl      _kill

.Lm_int:                                    // functions returning int
    sxtw    x0, w0
.Lm_check:                                  // -1 -> canonical -errno
    cmn     x0, #1
    b.ne    .Lm_done
    bl      mac_errno
.Lm_done:
    mov     sp, x29
    ldp     x29, x30, [sp], #48
    ret


.Lm_bind:
    sub     sp, sp, #128
    bl      mac_sockaddr_in
    bl      _bind
    b       .Lm_int
.Lm_connect:
    sub     sp, sp, #128
    bl      mac_sockaddr_in
    bl      _connect
    b       .Lm_int
.Lm_listen:
    mov     x0, x1
    mov     x1, x2
    bl      _listen
    b       .Lm_int
.Lm_shutdown:
    mov     x0, x1
    mov     x1, x2
    bl      _shutdown
    b       .Lm_int

.Lm_accept:                                 // (fd, addr, addrlen*, flags)
    sub     sp, sp, #48
    stp     x2, x4, [sp, #16]               // addr, flags
    mov     x0, x1
    mov     x1, x2
    mov     x2, x3
    bl      _accept
    tbnz    w0, #31, .Lm_int
    str     x0, [sp, #32]
    ldr     x9, [sp, #16]
    cbz     x9, 1f
    ldrb    w10, [x9, #1]                   // BSD: u8 len, u8 family
    mov     w11, #10
    cmp     w10, #MAC_AF_INET6
    csel    w10, w11, w10, eq
    strh    w10, [x9]
1:  ldr     x9, [sp, #24]                   // BSD inherits O_NONBLOCK: set it
    mov     x10, #MAC_O_NONBLOCK            // explicitly either way
    tst     x9, #0x800
    csel    x10, x10, xzr, ne
    str     x10, [sp]                       // variadic argument
    ldr     w0, [sp, #32]
    mov     x1, #MAC_F_SETFL
    bl      _fcntl
    ldr     x0, [sp, #32]
    b       .Lm_int

.Lm_setsockopt:                             // (fd, level, name, val, len)
    mov     x0, x1
    mov     x1, x2
    mov     x2, x3
    mov     x3, x4
    mov     x4, x5
    cmp     x1, #1                          // SOL_SOCKET
    b.ne    2f
    mov     x1, #0xFFFF
    mov     x9, #4                          // SO_REUSEADDR
    cmp     x2, #2
    b.eq    1f
    mov     x9, #8                          // SO_KEEPALIVE
    cmp     x2, #9
    b.eq    1f
    mov     x9, #0x1001                     // SO_SNDBUF
    cmp     x2, #7
    b.eq    1f
    mov     x9, #0x1002                     // SO_RCVBUF
    cmp     x2, #8
    b.eq    1f
    mov     x0, #-22
    b       .Lm_done
1:  mov     x2, x9
2:  bl      _setsockopt
    b       .Lm_int

.Lm_clock:
    mov     w0, #4                          // CLOCK_MONOTONIC_RAW
    bl      _clock_gettime_nsec_np
    b       .Lm_done

.Lm_clock_realtime:
    mov     w0, #0                          // CLOCK_REALTIME
    bl      _clock_gettime_nsec_np
    b       .Lm_done

.Lm_sleep_ns:
    tbnz    x1, #63, .Lm_sleep_invalid
    movz    x2, #0xCA00
    movk    x2, #0x3B9A, lsl #16           // 1e9
    udiv    x3, x1, x2
    msub    x4, x3, x2, x1
    sub     sp, sp, #16
    stp     x3, x4, [sp]
    mov     x0, sp
    mov     x1, #0
    bl      _nanosleep
    add     sp, sp, #16
    cbnz    w0, .Lm_check
    b       .Lm_done
.Lm_sleep_invalid:
    mov     x0, #-22
    b       .Lm_done

.Lm_getrandom:                              // (buf, len); getentropy takes <= 256
    sub     sp, sp, #48
    stp     x1, x2, [sp]                    // cursor, remaining
    str     x2, [sp, #16]                   // total
1:  ldr     x1, [sp, #8]
    cbz     x1, 2f
    mov     x9, #256
    cmp     x1, x9
    csel    x1, x9, x1, hi
    str     x1, [sp, #24]
    ldr     x0, [sp]
    bl      _getentropy
    cbnz    w0, 3f
    ldp     x9, x10, [sp]
    ldr     x11, [sp, #24]
    add     x9, x9, x11
    sub     x10, x10, x11
    stp     x9, x10, [sp]
    b       1b
2:  ldr     x0, [sp, #16]
    b       .Lm_done
3:  mov     x0, #-1
    b       .Lm_check

.Lm_spawn:                                  // (path, argv, envp)
    sub     sp, sp, #16
    str     xzr, [sp]
    ADDR    x9, mac_empty_env
    cmp     x3, #0
    csel    x5, x9, x3, eq
    mov     x4, x2                          // argv
    mov     x2, #0                          // file actions
    mov     x3, #0                          // attributes
    mov     x0, sp                          // &pid (x1 = path)
    bl      _posix_spawn
    cbnz    w0, 1f                          // returns the error number itself
    ldr     w0, [sp]
    b       .Lm_done
1:  bl      mac_errno_of
    b       .Lm_done

.Lm_wait:                                   // (pid, flags)
    sub     sp, sp, #16
    mov     x0, x1
    and     w2, w2, #1                      // WNOHANG
    mov     x1, sp
    bl      _waitpid
    tbnz    w0, #31, .Lm_int
    cbz     w0, 2f
    ldr     w9, [sp]
    and     w10, w9, #0x7F                  // terminating signal
    ubfx    w0, w9, #8, #8
    cbz     w10, 1f
    add     w0, w10, #128
1:  b       .Lm_done
2:  mov     x0, #-11                        // -EAGAIN
    b       .Lm_done

.Lm_lseek:
    mov     x0, x1
    mov     x1, x2
    mov     x2, x3
    bl      _lseek
    b       .Lm_check

.Lm_fstat:                                  // (fd, axp_stat*)
    sub     sp, sp, #160                    // struct stat is 144 bytes
    str     x2, [sp, #144]
    mov     x0, x1
    mov     x1, sp
    bl      _fstat
    cbnz    w0, .Lm_int
    ldr     x9, [sp, #144]
    ldr     x10, [sp, #96]                  // st_size
    str     x10, [x9, #AXP_STAT_SIZE]
    ldrh    w10, [sp, #4]                   // st_mode
    str     x10, [x9, #AXP_STAT_MODE]
    ldp     x10, x11, [sp, #48]             // st_mtimespec
    movz    x12, #0xCA00
    movk    x12, #0x3B9A, lsl #16
    madd    x10, x10, x12, x11
    str     x10, [x9, #AXP_STAT_MTIME_NS]
    mov     x0, #0
    b       .Lm_done

.Lm_unlink:                                 // (path, flags)
    mov     x0, x1
    tbnz    w2, #9, 1f                      // 0x200 = directory
    bl      _unlink
    b       .Lm_int
1:  bl      _rmdir
    b       .Lm_int
.Lm_mkdir:
    mov     x0, x1
    mov     x1, x2
    bl      _mkdir
    b       .Lm_int
.Lm_getcwd:                                 // (UTF-8 buffer, capacity)
    mov     x0, x1
    mov     x1, x2
    bl      _getcwd
    cbz     x0, 1f
    mov     x1, x0
    bl      _strlen
    sub     x0, x0, #1
    b       .Lm_done
1:  bl      mac_errno
    b       .Lm_done
.Lm_pipe:                                   // (u64 handles[2])
    mov     x19, x1
    mov     x0, x1
    bl      _pipe
    cbnz    w0, .Lm_int
    ldr     w9, [x19]
    ldr     w10, [x19, #4]
    str     x9, [x19]
    str     x10, [x19, #8]
    mov     x0, xzr
    b       .Lm_done
.Lm_chdir:
    mov     x0, x1
    bl      _chdir
    b       .Lm_int
.Lm_isatty:
    mov     w0, w1
    bl      _isatty
    cmp     w0, #0
    cset    w0, ne
    b       .Lm_done
// x0 = -errno (Linux numbering)
mac_errno:
    stp     x29, x30, [sp, #-16]!
    bl      ___error
    ldr     w9, [x0]
.Lmac_translate:
.irp pair, 0x230B, 0x0B23, 0x4E26, 0x3D6F, 0x3668, 0x3062, 0x2473, 0x4227, 0x3163, 0x396B
    // each pair: high byte = BSD errno, low byte = Linux errno
    cmp     w9, #(\pair >> 8)
    b.ne    1f
    mov     w9, #(\pair & 0xFF)
    b       2f
1:
.endr
2:  neg     w9, w9
    sxtw    x0, w9
    ldp     x29, x30, [sp], #16
    ret

// w0 = BSD errno value -> x0 = -errno (Linux numbering)
mac_errno_of:
    stp     x29, x30, [sp, #-16]!
    mov     w9, w0
    b       .Lmac_translate

// Copy the Linux sockaddr (x2, length x3) of fd x1 into the BSD layout in the
// caller's buffer at sp, and set up (fd, address, length) for libSystem. Leaf.
mac_sockaddr_in:
    mov     x9, #128
    cmp     x3, x9
    csel    x3, x9, x3, hi
    mov     x9, #0
1:  cmp     x9, x3
    b.hs    2f
    ldrb    w10, [x2, x9]
    mov     x11, sp
    strb    w10, [x11, x9]
    add     x9, x9, #1
    b       1b
2:  mov     x11, sp
    ldrh    w10, [x11]                      // family
    mov     w12, #MAC_AF_INET6
    cmp     w10, #10
    csel    w10, w12, w10, eq
    strb    w3, [x11]                       // u8 len
    strb    w10, [x11, #1]                  // u8 family
    mov     x0, x1
    mov     x1, x11
    mov     x2, x3
    ret

.balign 8
mac_empty_env:
    .quad   0
