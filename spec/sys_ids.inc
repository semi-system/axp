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

AXP_SYS_COUNT         = 14
AXP_SYS_MAX_ARGS      = 6
