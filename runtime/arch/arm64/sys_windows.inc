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
.equ FILE_FLAG_BACKUP_SEMANTICS, 0x02000000
.equ ERROR_BROKEN_PIPE,     109
.equ ERROR_INSUFFICIENT_BUFFER, 122
.equ PATH_CHARS,            1024
.equ SPAWN_SLOTS,           64
.equ SPAWN_MEMORY,          0x20000
.equ SPAWN_LINE_MAX,        0x4000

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
    SYS_CASE AXP_SYS_BIND,       .Lw_bind
    SYS_CASE AXP_SYS_LISTEN,     .Lw_listen
    SYS_CASE AXP_SYS_ACCEPT,     .Lw_accept
    SYS_CASE AXP_SYS_CONNECT,    .Lw_connect
    SYS_CASE AXP_SYS_SETSOCKOPT, .Lw_setsockopt
    SYS_CASE AXP_SYS_SHUTDOWN,   .Lw_shutdown
    SYS_CASE AXP_SYS_CLOCK_MONOTONIC, .Lw_clock
    SYS_CASE AXP_SYS_CLOCK_REALTIME, .Lw_clock_realtime
    SYS_CASE AXP_SYS_SLEEP_NS,      .Lw_sleep_ns
    SYS_CASE AXP_SYS_GETRANDOM,  .Lw_getrandom
    SYS_CASE AXP_SYS_SPAWN,      .Lw_spawn
    SYS_CASE AXP_SYS_WAIT,       .Lw_wait
    SYS_CASE AXP_SYS_LSEEK,      .Lw_lseek
    SYS_CASE AXP_SYS_FSTAT,      .Lw_fstat
    SYS_CASE AXP_SYS_UNLINK,     .Lw_unlink
    SYS_CASE AXP_SYS_MKDIR,      .Lw_mkdir
    SYS_CASE AXP_SYS_GETCWD,     .Lw_getcwd
    SYS_CASE AXP_SYS_PIPE,       .Lw_pipe
    SYS_CASE AXP_SYS_CHDIR,      .Lw_chdir
    SYS_CASE AXP_SYS_ISATTY,     .Lw_isatty
.Lw_nosys:
    mov     x0, #-38                        // URING_*, CLONE3, WAITID: Linux only
    b       .Lw_done

.Lw_read:
    ldr     x0, [sp, #SYS_A1]
    cmp     x0, #2
    b.ls    .Lw_read_file
    ldr     x1, [sp, #SYS_A2]               // sockets need recv
    ldr     x2, [sp, #SYS_A3]
    mov     w3, #0
    bl      recv
    bl      win_socket_result
    b.cc    .Lw_done
.Lw_read_file:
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
    cmp     x0, #2
    b.ls    .Lw_write_file
    ldr     x1, [sp, #SYS_A2]
    ldr     x2, [sp, #SYS_A3]
    mov     w3, #0
    bl      send
    bl      win_socket_result
    b.cc    .Lw_done
.Lw_write_file:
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
orr     w5, w5, #FILE_FLAG_BACKUP_SEMANTICS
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


.Lw_bind:
    bl      win_sockaddr
    bl      bind
    b       .Lw_socket_status
.Lw_connect:
    bl      win_sockaddr
    bl      connect
    cbz     w0, .Lw_zero
    bl      WSAGetLastError
    mov     w9, #10035                      // would block: connect in progress
    cmp     w0, w9
    b.ne    .Lw_from_code
    mov     x0, #-115                       // -EINPROGRESS
    b       .Lw_done
.Lw_listen:
    ldr     x0, [sp, #SYS_A1]
    ldr     x1, [sp, #SYS_A2]
    bl      listen
    b       .Lw_socket_status
.Lw_shutdown:
    ldr     x0, [sp, #SYS_A1]
    ldr     x1, [sp, #SYS_A2]
    bl      shutdown
.Lw_socket_status:
    cbz     w0, .Lw_zero
.Lw_socket_error:
    bl      WSAGetLastError
    b       .Lw_from_code

.Lw_accept:                                 // (fd, addr, addrlen*, flags)
    ldr     x0, [sp, #SYS_A1]
    ldr     x1, [sp, #SYS_A2]
    ldr     x2, [sp, #SYS_A3]
    bl      accept
    cmn     x0, #1
    b.eq    .Lw_socket_error
    mov     x19, x0
    ldr     x9, [sp, #SYS_A2]
    cbz     x9, 1f
    ldrh    w10, [x9]
    cmp     w10, #23                        // AF_INET6 -> Linux value
    b.ne    1f
    mov     w10, #10
    strh    w10, [x9]
1:  ldr     x9, [sp, #SYS_A4]               // set blocking mode explicitly
    ubfx    x9, x9, #11, #1
    str     x9, [sp, #SYS_TMP]
    mov     x0, x19
    IMM32   w1, 0x8004667E                  // FIONBIO
    add     x2, sp, #SYS_TMP
    bl      ioctlsocket
    mov     x0, x19
    b       .Lw_done

.Lw_setsockopt:                             // (fd, level, name, val, len)
    ldr     x0, [sp, #SYS_A1]
    ldr     x1, [sp, #SYS_A2]
    ldr     x2, [sp, #SYS_A3]
    ldr     x3, [sp, #SYS_A4]
    ldr     x4, [sp, #SYS_A5]
    cmp     x1, #1                          // SOL_SOCKET
    b.ne    2f
    mov     w1, #0xFFFF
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
    b.ne    .Lw_invalid
1:  mov     x2, x9
2:  bl      setsockopt
    b       .Lw_socket_status

.Lw_clock:
    add     x0, sp, #SYS_TMP
    bl      QueryPerformanceFrequency
    add     x0, sp, #SYS_A1
    bl      QueryPerformanceCounter
    ldr     x9, [sp, #SYS_A1]
    ldr     x10, [sp, #SYS_TMP]
    movz    x11, #0xCA00
    movk    x11, #0x3B9A, lsl #16           // 1e9
    udiv    x12, x9, x10                    // seconds
    msub    x13, x12, x10, x9               // remainder
    mul     x13, x13, x11
    udiv    x13, x13, x10
    madd    x0, x12, x11, x13
    b       .Lw_done

.Lw_clock_realtime:
    add     x0, sp, #SYS_TMP
    bl      GetSystemTimeAsFileTime
    ldr     w9, [sp, #SYS_TMP]
    ldr     w10, [sp, #SYS_TMP + 4]
    orr     x9, x9, x10, lsl #32
    movz    x10, #0x8000
    movk    x10, #0xD53E, lsl #16
    movk    x10, #0xB1DE, lsl #32
    movk    x10, #0x019D, lsl #48
    sub     x9, x9, x10
    mov     x10, #100
    mul     x0, x9, x10
    b       .Lw_done

.Lw_sleep_ns:
    ldr     x9, [sp, #SYS_A1]
    tbnz    x9, #63, .Lw_invalid
    movz    x10, #0x4240
    movk    x10, #0x000F, lsl #16         // 1e6
    udiv    x11, x9, x10
    msub    x12, x11, x10, x9
    cbz     x12, 1f
    add     x11, x11, #1
1:  str     x11, [sp, #SYS_TMP]
2:  ldr     x9, [sp, #SYS_TMP]
    cbz     x9, .Lw_zero
    mov     x10, #0xFFFF
    movk    x10, #0xFFFF, lsl #16        // UINT32_MAX
    cmp     x9, x10
    csel    x11, x10, x9, hi
    sub     x9, x9, x11
    str     x9, [sp, #SYS_TMP]
    mov     w0, w11
    bl      Sleep
    b       2b

.Lw_getrandom:                              // (buf, len)
    mov     x0, #0
    ldr     x1, [sp, #SYS_A1]
    ldr     x2, [sp, #SYS_A2]
    mov     w3, #2                          // BCRYPT_USE_SYSTEM_PREFERRED_RNG
    bl      BCryptGenRandom
    cbnz    w0, .Lw_invalid
    ldr     x0, [sp, #SYS_A2]
    b       .Lw_done

.Lw_lseek:                                  // (fd, offset, whence)
    ldr     x0, [sp, #SYS_A1]
    bl      win_handle
    ldr     x1, [sp, #SYS_A2]
    add     x2, sp, #SYS_TMP
    ldr     x3, [sp, #SYS_A3]
    bl      SetFilePointerEx
    cbz     w0, .Lw_failed
    ldr     x0, [sp, #SYS_TMP]
    b       .Lw_done

.Lw_fstat:                                  // (fd, axp_stat*)
    ldr     x0, [sp, #SYS_A1]
    bl      win_handle
    add     x1, sp, #SYS_PATH               // BY_HANDLE_FILE_INFORMATION
    bl      GetFileInformationByHandle
    cbz     w0, .Lw_failed
    ldr     x9, [sp, #SYS_A2]
    ldr     w10, [sp, #(SYS_PATH + 32)]     // size high
    ldr     w11, [sp, #(SYS_PATH + 36)]     // size low
    orr     x10, x11, x10, lsl #32
    str     x10, [x9, #AXP_STAT_SIZE]
    ldr     w10, [sp, #SYS_PATH]            // attributes
    mov     x11, #0x81A4                    // regular file, 0644
    mov     x12, #0x41ED                    // directory, 0755
    tst     w10, #0x10                      // FILE_ATTRIBUTE_DIRECTORY
    csel    x11, x12, x11, ne
    str     x11, [x9, #AXP_STAT_MODE]
    ldr     w10, [sp, #(SYS_PATH + 20)]     // last write: 100 ns since 1601
    ldr     w11, [sp, #(SYS_PATH + 24)]
    orr     x10, x10, x11, lsl #32
    movz    x11, #0x8000                    // 116444736000000000
    movk    x11, #0xD53E, lsl #16
    movk    x11, #0xB1DE, lsl #32
    movk    x11, #0x019D, lsl #48
    sub     x10, x10, x11
    mov     x11, #100
    mul     x10, x10, x11
    str     x10, [x9, #AXP_STAT_MTIME_NS]
    b       .Lw_zero

.Lw_unlink:                                 // (path, flags)
    ldr     x2, [sp, #SYS_A1]
    bl      win_wide_path
    cbz     w0, .Lw_invalid
    add     x0, sp, #SYS_PATH
    ldr     x9, [sp, #SYS_A2]
    tbnz    w9, #9, 1f
    bl      DeleteFileW
    b       .Lw_bool_status
1:  bl      RemoveDirectoryW
    b       .Lw_bool_status
.Lw_mkdir:
    ldr     x2, [sp, #SYS_A1]
    bl      win_wide_path
    cbz     w0, .Lw_invalid
    add     x0, sp, #SYS_PATH
    mov     x1, #0
    bl      CreateDirectoryW
.Lw_bool_status:
    cbz     w0, .Lw_failed
    b       .Lw_zero
.Lw_getcwd:                                 // UTF-8 output, bytes excluding NUL
    ldr     x9, [sp, #SYS_A2]
    mov     x10, #0x7FFFFFFF
    cmp     x9, x10
    b.hi    .Lw_invalid
    mov     x0, #0
    mov     x1, #0
    bl      GetCurrentDirectoryW
    cbz     w0, .Lw_failed
    mov     w19, w0
    lsl     x1, x19, #1
    mov     x0, #0
    mov     w2, #MEM_COMMIT_RESERVE
    mov     w3, #4                          // PAGE_READWRITE
    bl      VirtualAlloc
    cbz     x0, .Lw_failed
    mov     x20, x0
    mov     x0, x19
    mov     x1, x20
    bl      GetCurrentDirectoryW
    cbz     w0, .Lw_getcwd_free_failed
    mov     w0, #CP_UTF8
    mov     x1, #0
    mov     x2, x20
    mov     x3, #-1
    ldr     x4, [sp, #SYS_A1]
    ldr     x5, [sp, #SYS_A2]
    mov     x6, xzr
    mov     x7, xzr
    bl      WideCharToMultiByte
    cbz     w0, .Lw_getcwd_free_failed
    sub     w0, w0, #1
    mov     x21, x0
    b       .Lw_getcwd_free
.Lw_getcwd_free_failed:
    bl      GetLastError
    bl      win_errno
    mov     x21, x0
.Lw_getcwd_free:
    mov     x0, x20
    mov     x1, #0
    mov     w2, #MEM_RELEASE
    bl      VirtualFree
    mov     x0, x21
    b       .Lw_done
.Lw_pipe:                                   // (u64 handles[2])
    ldr     x0, [sp, #SYS_A1]
    add     x1, x0, #8
    mov     x2, xzr
    mov     x3, xzr
    bl      CreatePipe
    cbz     w0, .Lw_failed
    b       .Lw_zero
.Lw_chdir:                                  // UTF-8 path
    ldr     x2, [sp, #SYS_A1]
    bl      win_wide_path
    cbz     w0, .Lw_invalid
    add     x0, sp, #SYS_PATH
    bl      SetCurrentDirectoryW
    cbz     w0, .Lw_failed
    b       .Lw_zero
.Lw_isatty:                                 // (fd) -> 1 for a console handle
    ldr     x0, [sp, #SYS_A1]
    bl      win_handle
    add     x1, sp, #SYS_TMP
    bl      GetConsoleMode
    cmp     w0, #0
    cset    w0, ne
    b       .Lw_done

.Lw_spawn:                                  // (path, argv, envp)
    ldr     x0, [sp, #SYS_A1]
    ldr     x1, [sp, #SYS_A2]
    ldr     x2, [sp, #SYS_A3]
    bl      win_spawn
    b       .Lw_done
.Lw_wait:                                   // (pid, flags)
    ldr     x0, [sp, #SYS_A1]
    ldr     x1, [sp, #SYS_A2]
    bl      win_wait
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


// After recv/send (w0 = result). C = 1: not a socket, use the file API.
// Otherwise x0 = byte count or -errno.
win_socket_result:
    stp     x29, x30, [sp, #-16]!
    cmn     w0, #1
    b.ne    2f
    bl      WSAGetLastError
    mov     w9, #10038                      // WSAENOTSOCK
    cmp     w0, w9
    b.eq    1f
    mov     w9, #10093                      // WSANOTINITIALISED
    cmp     w0, w9
    b.eq    1f
    bl      win_errno
    b       3f
1:  cmp     xzr, xzr                        // sets C
    b       4f
2:  sxtw    x0, w0
3:  cmn     xzr, xzr                        // clears C
4:  ldp     x29, x30, [sp], #16
    ret

// x2 = UTF-8 path -> UTF-16 at the caller's [sp + SYS_PATH]; w0 = 0 on failure
win_wide_path:
    stp     x29, x30, [sp, #-16]!
    mov     w0, #CP_UTF8
    mov     w1, #0
    mov     w3, #-1
    add     x4, sp, #(16 + SYS_PATH)
    mov     w5, #PATH_CHARS
    bl      MultiByteToWideChar
    ldp     x29, x30, [sp], #16
    ret

// Copy the Linux sockaddr into the caller's [sp + SYS_PATH] with the Windows
// family value, and set up x0 = socket, x1 = address, x2 = length. Leaf.
win_sockaddr:
    ldr     x2, [sp, #SYS_A3]
    mov     x9, #128
    cmp     x2, x9
    csel    x2, x9, x2, hi
    ldr     x10, [sp, #SYS_A2]
    add     x1, sp, #SYS_PATH
    mov     x9, #0
1:  cmp     x9, x2
    b.hs    2f
    ldrb    w11, [x10, x9]
    strb    w11, [x1, x9]
    add     x9, x9, #1
    b       1b
2:  ldrh    w11, [x1]
    cmp     w11, #10
    b.ne    3f
    mov     w11, #23
    strh    w11, [x1]
3:  ldr     x0, [sp, #SYS_A1]
    ret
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
    .word 80, 17,  183, 17, 87, 22,  487, 22, 109, 32, 232, 32
    .word 145, 39, 267, 20                      // not empty, not a directory
    .word 10048, 98, 10049, 99, 10061, 111, 10054, 104, 10035, 11, 10022, 22
    .word 10038, 9, 10057, 107, ERROR_INSUFFICIENT_BUFFER, 34, 0, 0
win_protect:                                // index = PROT_* (R=1 W=2 X=4)
    .byte 0x01, 0x02, 0x04, 0x04, 0x20, 0x20, 0x40, 0x40
.balign 8
wsa_started:    .word 0
.balign 8
wsa_data:       .skip 512
.balign 8
spawn_table:    .skip SPAWN_SLOTS * 16            // (pid, process handle)
.text
