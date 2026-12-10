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

// x0 = -errno (Linux numbering)
mac_errno:
    stp     x29, x30, [sp, #-16]!
    bl      ___error
    ldr     w9, [x0]
.irp pair, 0x230B, 0x0B23, 0x4E26, 0x3D6F, 0x3668, 0x3062, 0x2473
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
