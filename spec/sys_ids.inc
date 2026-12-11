; =============================================================================
; AXP logical syscalls: OS/CPU independent IDs.
; Each architecture maps ID -> native syscall number (see sys_linux.inc).
; =============================================================================

AXP_SYS_READ          = 0
AXP_SYS_WRITE         = 1
AXP_SYS_OPENAT        = 2
AXP_SYS_CLOSE         = 3
AXP_SYS_MMAP          = 4
AXP_SYS_MUNMAP        = 5
AXP_SYS_MPROTECT      = 6
AXP_SYS_EXIT          = 7       ; exits the whole process
AXP_SYS_SOCKET        = 8
AXP_SYS_URING_SETUP   = 9
AXP_SYS_URING_ENTER   = 10
AXP_SYS_CLONE3        = 11
AXP_SYS_WAITID        = 12
AXP_SYS_KILL          = 13

AXP_SYS_BIND          = 14      ; sockaddr arguments use the Linux layout
AXP_SYS_LISTEN        = 15
AXP_SYS_ACCEPT        = 16      ; (fd, addr, addrlen*, flags)
AXP_SYS_CONNECT       = 17
AXP_SYS_SETSOCKOPT    = 18      ; Linux level/name numbers
AXP_SYS_SHUTDOWN      = 19
AXP_SYS_CLOCK_MONOTONIC = 20    ; () -> nanoseconds
AXP_SYS_GETRANDOM     = 21      ; (buf, len, flags) -> len
AXP_SYS_SPAWN         = 22      ; (path, argv, envp) -> pid; envp 0 = empty
                                ; (inherited on Windows, which rejects others)
AXP_SYS_WAIT          = 23      ; (pid, flags) -> exit code; flags 1 = no hang
AXP_SYS_LSEEK         = 24
AXP_SYS_FSTAT         = 25      ; (fd, axp_stat*)
AXP_SYS_UNLINK        = 26      ; (path, flags); flags 0x200 = directory
AXP_SYS_MKDIR         = 27      ; (path, mode)
AXP_SYS_CLOCK_REALTIME = 28     ; () -> nanoseconds since the Unix epoch
AXP_SYS_SLEEP_NS      = 29      ; (duration in nanoseconds) -> 0 or -errno
AXP_SYS_GETCWD        = 30      ; (path buffer, capacity) -> bytes excluding NUL
AXP_SYS_PIPE          = 31      ; (u64 handles[2]) -> 0 or -errno
AXP_SYS_CHDIR         = 32      ; (path) -> 0 or -errno
AXP_SYS_ISATTY        = 33      ; (fd) -> 1 if terminal, otherwise 0

AXP_SYS_COUNT         = 34
AXP_SYS_MAX_ARGS      = 6

; Result of AXP_SYS_FSTAT
AXP_STAT_SIZE         = 0       ; u64
AXP_STAT_MODE         = 8       ; u64, Linux type bits (0x8000 file, 0x4000 dir)
AXP_STAT_MTIME_NS     = 16      ; u64, since the Unix epoch
