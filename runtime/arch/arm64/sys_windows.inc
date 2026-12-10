// =============================================================================
// Logical syscalls on Windows ARM64: call kernel32 / ws2_32.
// IDs, flags and errno keep the canonical AXP (Linux) values.
// fd 0/1/2 = stdin/stdout/stderr; any other fd is a HANDLE or SOCKET.
// x18 is the Windows TEB: never used.
// =============================================================================

.equ MEM_COMMIT_RESERVE,    0x3000
.equ MEM_RELEASE,           0x8000
.equ CP_UTF8,               65001
.equ FILE_APPEND_DATA,      4
.equ ERROR_BROKEN_PIPE,     109
.equ PATH_CHARS,            1024

// Locals, relative to sp
.equ SYS_A1,    0
.equ SYS_A2,    8
.equ SYS_A3,    16
.equ SYS_A4,    24
.equ SYS_A5,    32
.equ SYS_A6,    40
.equ SYS_TMP,   48
.equ SYS_PATH,  64
.equ SYS_LOCALS, 64 + PATH_CHARS * 2       // < 4096, so __chkstk is not needed

.macro SYS_CASE id, label
    cmp     x0, #\id
    b.eq    \label
.endm

// load a 32-bit constant
.macro IMM32 reg, value
    movz    \reg, #((\value) & 0xFFFF)
    movk    \reg, #(((\value) >> 16) & 0xFFFF), lsl #16
.endm

// int64 axp_sys(u64 id, a1..a6)
FUNC axp_sys
    stp     x29, x30, [sp, #-48]!
    mov     x29, sp
    stp     x19, x20, [sp, #16]
    str     x21, [sp, #32]
    sub     sp, sp, #SYS_LOCALS
    stp     x1, x2, [sp, #SYS_A1]
    stp     x3, x4, [sp, #SYS_A3]
    stp     x5, x6, [sp, #SYS_A5]
    SYS_CASE AXP_SYS_READ,     .Lw_read
    SYS_CASE AXP_SYS_WRITE,    .Lw_write
    SYS_CASE AXP_SYS_OPENAT,   .Lw_openat
    SYS_CASE AXP_SYS_CLOSE,    .Lw_close
    SYS_CASE AXP_SYS_MMAP,     .Lw_mmap
    SYS_CASE AXP_SYS_MUNMAP,   .Lw_munmap
    SYS_CASE AXP_SYS_MPROTECT, .Lw_mprotect
    SYS_CASE AXP_SYS_EXIT,     .Lw_exit
    SYS_CASE AXP_SYS_SOCKET,   .Lw_socket
    SYS_CASE AXP_SYS_KILL,     .Lw_kill
.Lw_nosys:
    mov     x0, #-38                        // URING_*, CLONE3, WAITID: Linux only
    b       .Lw_done

.Lw_read:
    ldr     x0, [sp, #SYS_A1]
    bl      win_handle
    ldr     x1, [sp, #SYS_A2]
    ldr     x2, [sp, #SYS_A3]
    add     x3, sp, #SYS_TMP
    str     xzr, [x3]
    mov     x4, #0
    bl      ReadFile
    cbnz    w0, .Lw_count
    bl      GetLastError
    cmp     w0, #ERROR_BROKEN_PIPE          // write end closed = EOF
    b.ne    .Lw_from_code
    b       .Lw_zero

.Lw_write:
    ldr     x0, [sp, #SYS_A1]
    bl      win_handle
    ldr     x1, [sp, #SYS_A2]
    ldr     x2, [sp, #SYS_A3]
    add     x3, sp, #SYS_TMP
    str     xzr, [x3]
    mov     x4, #0
    bl      WriteFile
    cbz     w0, .Lw_failed
.Lw_count:
    ldr     w0, [sp, #SYS_TMP]
    b       .Lw_done

.Lw_openat:
    ldr     x9, [sp, #SYS_A1]
    cmn     x9, #100                        // only AT_FDCWD is supported
    b.ne    .Lw_nosys
    mov     w0, #CP_UTF8
    mov     w1, #0
    ldr     x2, [sp, #SYS_A2]
    mov     w3, #-1
    add     x4, sp, #SYS_PATH
    mov     w5, #PATH_CHARS
    bl      MultiByteToWideChar
    cbz     w0, .Lw_invalid

    ldr     x19, [sp, #SYS_A3]              // Linux-style flags
    and     w9, w19, #3
    mov     w1, #0x80000000                 // GENERIC_READ
    mov     w10, #0x40000000                // GENERIC_WRITE
    mov     w11, #0xC0000000
    cmp     w9, #1                          // O_WRONLY
    csel    w1, w10, w1, eq
    cmp     w9, #2                          // O_RDWR
    csel    w1, w11, w1, eq
    tbz     w19, #10, 1f                    // O_APPEND
    and     w1, w1, #~0x40000000
    orr     w1, w1, #FILE_APPEND_DATA
1:  mov     w4, #3                          // OPEN_EXISTING
    tbz     w19, #6, 2f                     // O_CREAT
    mov     w4, #1                          // CREATE_NEW
    tbnz    w19, #7, 3f                     // O_EXCL
    mov     w4, #2                          // CREATE_ALWAYS
    tbnz    w19, #9, 3f                     // O_TRUNC
    mov     w4, #4                          // OPEN_ALWAYS
    b       3f
2:  tbz     w19, #9, 3f
    mov     w4, #5                          // TRUNCATE_EXISTING
3:  mov     w5, #0x80                       // FILE_ATTRIBUTE_NORMAL
    tbz     w19, #11, 4f                    // O_NONBLOCK -> overlapped
    orr     w5, w5, #0x40000000
4:  add     x0, sp, #SYS_PATH
    mov     w2, #3                          // share read + write
    mov     x3, #0
    mov     x6, #0
    bl      CreateFileW
    cmn     x0, #1
    b.eq    .Lw_failed
    b       .Lw_done

.Lw_close:
    ldr     x0, [sp, #SYS_A1]
    bl      closesocket
    cbz     w0, .Lw_zero
    ldr     x0, [sp, #SYS_A1]
    bl      win_handle
    bl      CloseHandle
    cbnz    w0, .Lw_zero
    mov     x0, #-9                         // -EBADF
    b       .Lw_done

.Lw_mmap:                                   // addr, len, prot, flags, fd, off
    ldr     x9, [sp, #SYS_A4]
    tbz     w9, #5, .Lw_mmap_file           // MAP_ANONYMOUS
    ldr     x9, [sp, #SYS_A3]
    and     x9, x9, #7
    ADDR    x10, win_protect
    ldrb    w3, [x10, x9]
    ldr     x0, [sp, #SYS_A1]
    ldr     x1, [sp, #SYS_A2]
    mov     w2, #MEM_COMMIT_RESERVE
    bl      VirtualAlloc
    cbz     x0, .Lw_failed
    b       .Lw_done
.Lw_mmap_file:                              // w20 = shared write (MAP_SHARED + W)
    ldr     x9, [sp, #SYS_A4]
    ldr     x10, [sp, #SYS_A3]
    and     w20, w9, #1
    ubfx    w11, w10, #1, #1
    and     w20, w20, w11
    ldr     x0, [sp, #SYS_A5]
    bl      win_handle
    mov     x1, #0
    mov     w2, #2                          // PAGE_READONLY
    mov     w9, #4                          // PAGE_READWRITE
    cmp     w20, #0
    csel    w2, w9, w2, ne
    mov     w3, #0
    mov     w4, #0
    mov     x5, #0
    bl      CreateFileMappingW
    cbz     x0, .Lw_failed
    mov     x19, x0                         // handle mapping
    ldr     x10, [sp, #SYS_A3]
    mov     w1, #4                          // FILE_MAP_READ
    mov     w9, #1                          // FILE_MAP_COPY
    tst     w10, #2
    csel    w1, w9, w1, ne
    mov     w9, #2                          // FILE_MAP_WRITE
    cmp     w20, #0
    csel    w1, w9, w1, ne
    ldr     w3, [sp, #SYS_A6]               // low offset
    ldr     w2, [sp, #(SYS_A6 + 4)]         // offset cao
    ldr     x4, [sp, #SYS_A2]
    mov     x0, x19
    bl      MapViewOfFile
    mov     x21, x0
    mov     w20, #0
    cbnz    x0, 1f
    bl      GetLastError
    mov     w20, w0
1:  mov     x0, x19
    bl      CloseHandle
    mov     x0, x21
    cbnz    x0, .Lw_done
    mov     w0, w20
    b       .Lw_from_code

.Lw_munmap:
    ldr     x0, [sp, #SYS_A1]
    mov     x1, #0
    mov     w2, #MEM_RELEASE
    bl      VirtualFree
    cbnz    w0, .Lw_zero
    ldr     x0, [sp, #SYS_A1]
    bl      UnmapViewOfFile
    cbz     w0, .Lw_invalid
    b       .Lw_zero

.Lw_mprotect:
    ldr     x9, [sp, #SYS_A3]
    and     x9, x9, #7
    ADDR    x10, win_protect
    ldrb    w2, [x10, x9]
    ldr     x0, [sp, #SYS_A1]
    ldr     x1, [sp, #SYS_A2]
    add     x3, sp, #SYS_TMP
    bl      VirtualProtect
    cbz     w0, .Lw_failed
    ldr     x9, [sp, #SYS_A3]
    tbz     w9, #2, .Lw_zero                // no PROT_EXEC
    mov     x0, #-1                         // current process
    ldr     x1, [sp, #SYS_A1]
    ldr     x2, [sp, #SYS_A2]
    bl      FlushInstructionCache
    b       .Lw_zero

.Lw_exit:
    ldr     x0, [sp, #SYS_A1]
    bl      ExitProcess

.Lw_socket:                                 // domain, type, protocol
    ADDR    x19, wsa_started
    ldr     w9, [x19]
    cbnz    w9, 1f
    mov     w0, #0x0202
    ADDR    x1, wsa_data
    bl      WSAStartup
    cbnz    w0, .Lw_invalid
    mov     w9, #1
    str     w9, [x19]
1:  ldr     x0, [sp, #SYS_A1]
    mov     x9, #23                         // Windows AF_INET6
    cmp     x0, #10                         // Linux AF_INET6
    csel    x0, x9, x0, eq
    ldr     x1, [sp, #SYS_A2]
    and     w1, w1, #0xF
    ldr     x2, [sp, #SYS_A3]
    bl      socket
    cmn     x0, #1
    b.eq    .Lw_invalid
    ldr     x9, [sp, #SYS_A2]
    tbz     w9, #11, .Lw_done               // SOCK_NONBLOCK
    mov     x19, x0
    mov     x9, #1
    str     x9, [sp, #SYS_TMP]
    IMM32   w1, 0x8004667E                  // FIONBIO
    add     x2, sp, #SYS_TMP
    bl      ioctlsocket
    mov     x0, x19
    b       .Lw_done

.Lw_kill:
    mov     w0, #1                          // PROCESS_TERMINATE
    mov     w1, #0
    ldr     x2, [sp, #SYS_A1]
    bl      OpenProcess
    cbz     x0, .Lw_no_process
    mov     x19, x0
    mov     x20, #0
    ldr     x1, [sp, #SYS_A2]
    cbz     x1, 1f                          // signal 0: existence check only
    add     w1, w1, #128
    bl      TerminateProcess
    cbnz    w0, 1f
    mov     x20, #-13                       // -EACCES
1:  mov     x0, x19
    bl      CloseHandle
    mov     x0, x20
    b       .Lw_done
.Lw_no_process:
    mov     x0, #-3                         // -ESRCH
    b       .Lw_done

.Lw_zero:
    mov     x0, #0
    b       .Lw_done
.Lw_invalid:
    mov     x0, #-22
    b       .Lw_done
.Lw_failed:
    bl      GetLastError
.Lw_from_code:
    bl      win_errno
.Lw_done:
    add     sp, sp, #SYS_LOCALS
    ldp     x19, x20, [sp, #16]
    ldr     x21, [sp, #32]
    ldp     x29, x30, [sp], #48
    ret

// x0 = fd -> x0 = HANDLE
win_handle:
    cmp     x0, #2
    b.hi    1f
    mov     x9, #-10                        // STD_INPUT_HANDLE - fd
    sub     x0, x9, x0
    b       GetStdHandle
1:  ret

// w0 = Windows error code -> x0 = -errno
win_errno:
    ADDR    x9, win_errors
1:  ldr     w10, [x9]
    cbz     w10, 2f
    cmp     w10, w0
    b.eq    3f
    add     x9, x9, #8
    b       1b
2:  mov     x0, #-5                         // -EIO
    ret
3:  ldr     w0, [x9, #4]
    neg     x0, x0
    ret

.data
.balign 4
win_errors:                                 // (Windows code, Linux errno)
    .word 2, 2,    3, 2,    5, 13,   6, 9,    8, 12,   14, 12,  1455, 12
    .word 80, 17,  183, 17, 87, 22,  487, 22, 109, 32, 232, 32, 0, 0
win_protect:                                // index = PROT_* (R=1 W=2 X=4)
    .byte 0x01, 0x02, 0x04, 0x04, 0x20, 0x20, 0x40, 0x40
.balign 8
wsa_started:    .word 0
.balign 8
wsa_data:       .skip 512
.text
