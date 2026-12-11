; =============================================================================
; Logical syscall dispatcher for Linux x86-64
; =============================================================================

LINUX_ENOSYS = 38

; int64 axp_sys(u64 id, a1, a2, a3, a4, a5, a6)   (System V)
; Returns the kernel result; errors are -errno.
axp_sys:
    cmp     rdi, AXP_SYS_COUNT
    jae     .nosys
    cmp     rdi, AXP_SYS_CLOCK_MONOTONIC
    je      .clock
    cmp     rdi, AXP_SYS_CLOCK_REALTIME
    je      .clock_realtime
    cmp     rdi, AXP_SYS_SLEEP_NS
    je      .sleep_ns
    cmp     rdi, AXP_SYS_SPAWN
    je      .spawn
    cmp     rdi, AXP_SYS_WAIT
    je      .wait
    cmp     rdi, AXP_SYS_FSTAT
    je      .fstat
    cmp     rdi, AXP_SYS_UNLINK
    je      .unlink
    cmp     rdi, AXP_SYS_MKDIR
    je      .mkdir
    cmp     rdi, AXP_SYS_GETCWD
    je      .getcwd
    cmp     rdi, AXP_SYS_PIPE
    je      .pipe
    cmp     rdi, AXP_SYS_CHDIR
    je      .chdir
    cmp     rdi, AXP_SYS_ISATTY
    je      .isatty
    lea     rax, [axp_sys_table]
    mov     eax, dword [rax + rdi*4]        ; native syscall number
    mov     rdi, rsi
    mov     rsi, rdx
    mov     rdx, rcx
    mov     r10, r8                         ; the kernel takes r10 instead of rcx
    mov     r8, r9
    mov     r9, [rsp + 8]                   ; a6 is on the stack
    syscall
    ret
.nosys:
    mov     rax, -LINUX_ENOSYS
    ret


.clock:
    sub     rsp, 16                         ; struct timespec
    mov     eax, 228                        ; clock_gettime
    mov     edi, 1                          ; CLOCK_MONOTONIC
    mov     rsi, rsp
    syscall
    test    rax, rax
    js      .clock_done
    imul    rax, [rsp], 1000000000
    add     rax, [rsp + 8]
.clock_done:
    add     rsp, 16
    ret

.clock_realtime:
    sub     rsp, 16
    xor     edi, edi                        ; CLOCK_REALTIME
    mov     eax, 228
    mov     rsi, rsp
    syscall
    test    rax, rax
    js      .clock_realtime_done
    imul    rax, [rsp], 1000000000
    add     rax, [rsp + 8]
.clock_realtime_done:
    add     rsp, 16
    ret

.sleep_ns:
    test    rsi, rsi
    js      .sleep_invalid
    mov     rax, rsi
    xor     edx, edx
    mov     r10, 1000000000
    div     r10
    sub     rsp, 16                         ; struct timespec
    mov     [rsp], rax
    mov     [rsp + 8], rdx
    mov     eax, 35                         ; nanosleep
    mov     rdi, rsp
    xor     esi, esi
    syscall
    add     rsp, 16
    ret
.sleep_invalid:
    mov     rax, -22                        ; -EINVAL
    ret

; vfork: the parent is suspended and shares memory, so the child can report
; why execve failed through [rsp]. The child must not push or call.
.spawn:                                     ; (path, argv, envp)
    sub     rsp, 16
    mov     qword [rsp], 0
    mov     r8, rsi
    mov     r9, rdx
    mov     r10, rcx
    mov     eax, 56                         ; clone
    mov     edi, 0x4111                     ; CLONE_VM | CLONE_VFORK | SIGCHLD
    xor     esi, esi
    xor     edx, edx
    syscall
    test    rax, rax
    jnz     .parent
    mov     rdi, r8
    mov     rsi, r9
    mov     rdx, r10
    mov     eax, 59                         ; execve
    syscall
    mov     [rsp], rax                      ; -errno
    mov     edi, 127
    mov     eax, 231
    syscall
.parent:
    js      .spawn_done
    cmp     qword [rsp], 0
    je      .spawn_done
    mov     rdi, rax                        ; reap the failed child
    xor     esi, esi
    xor     edx, edx
    xor     r10d, r10d
    mov     eax, 61                         ; wait4
    syscall
    mov     rax, [rsp]
.spawn_done:
    add     rsp, 16
    ret

.wait:                                      ; (pid, flags)
    sub     rsp, 16
    mov     rdi, rsi
    mov     rsi, rsp
    and     edx, 1                          ; WNOHANG
    xor     r10d, r10d
    mov     eax, 61
    syscall
    test    rax, rax
    js      .wait_done
    jz      .running
    mov     eax, dword [rsp]
    mov     edx, eax
    and     edx, 0x7F                       ; terminating signal
    jnz     .signaled
    shr     eax, 8
    and     eax, 0xFF
    jmp     .wait_done
.signaled:
    lea     eax, [rdx + 128]
    jmp     .wait_done
.running:
    mov     rax, -11                        ; -EAGAIN
.wait_done:
    add     rsp, 16
    ret

.fstat:                                     ; (fd, axp_stat*)
    sub     rsp, 264                        ; struct statx
    mov     r9, rdx
    mov     rdi, rsi
    lea     rsi, [empty_path]
    mov     edx, 0x1000                     ; AT_EMPTY_PATH
    mov     r10d, 0x7FF                     ; STATX_BASIC_STATS
    mov     r8, rsp
    mov     eax, 332                        ; statx
    syscall
    test    rax, rax
    js      .fstat_done
    mov     rcx, [rsp + 40]                 ; stx_size
    mov     [r9 + AXP_STAT_SIZE], rcx
    movzx   ecx, word [rsp + 28]            ; stx_mode
    mov     [r9 + AXP_STAT_MODE], rcx
    imul    rcx, [rsp + 112], 1000000000    ; stx_mtime
    mov     edx, dword [rsp + 120]
    add     rcx, rdx
    mov     [r9 + AXP_STAT_MTIME_NS], rcx
.fstat_done:
    add     rsp, 264
    ret

.unlink:                                    ; (path, flags)
    mov     eax, 263                        ; unlinkat
    mov     rdi, -100
    and     edx, 0x200                      ; AT_REMOVEDIR
    syscall
    ret
.mkdir:                                     ; (path, mode)
    mov     eax, 258                        ; mkdirat
    mov     rdi, -100
    syscall
    ret
.getcwd:                                    ; (buffer, capacity) -> bytes excluding NUL
    mov     eax, 79                         ; getcwd
    mov     rdi, rsi
    mov     rsi, rdx
    syscall
    test    rax, rax
    js      .getcwd_done
    dec     rax                             ; Linux includes the NUL in its result
.getcwd_done:
    ret
.pipe:                                      ; (u64 handles[2])
    mov     rdi, rsi
    xor     esi, esi
    mov     eax, 293                        ; pipe2
    syscall
    test    rax, rax
    js      .pipe_done
    mov     eax, dword [rdi]
    mov     ecx, dword [rdi + 4]
    mov     [rdi], rax
    mov     [rdi + 8], rcx
    xor     eax, eax
.pipe_done:
    ret
.chdir:                                     ; (path)
    mov     eax, 80                         ; chdir
    mov     rdi, rsi
    syscall
    ret
.isatty:                                    ; ioctl(TCGETS) detects terminals without libc
    sub     rsp, 64
    mov     eax, 16                         ; ioctl
    mov     rdi, rsi
    mov     esi, 0x5401                     ; TCGETS
    mov     rdx, rsp
    syscall
    test    rax, rax
    setns   al
    movzx   eax, al
    add     rsp, 64
    ret

empty_path  db 0
; Order MUST match spec/sys_ids.inc
align 4
axp_sys_table:
    dd 0        ; READ
    dd 1        ; WRITE
    dd 257      ; OPENAT
    dd 3        ; CLOSE
    dd 9        ; MMAP
    dd 11       ; MUNMAP
    dd 10       ; MPROTECT
    dd 231      ; EXIT -> exit_group
    dd 41       ; SOCKET
    dd 425      ; URING_SETUP
    dd 426      ; URING_ENTER
    dd 435      ; CLONE3
    dd 247      ; WAITID
    dd 62       ; KILL
    dd 49       ; BIND
    dd 50       ; LISTEN
    dd 288      ; ACCEPT -> accept4
    dd 42       ; CONNECT
    dd 54       ; SETSOCKOPT
    dd 48       ; SHUTDOWN
    dd 0        ; CLOCK_MONOTONIC (handled above)
    dd 318      ; GETRANDOM
    dd 0, 0     ; SPAWN, WAIT (handled above)
    dd 8        ; LSEEK
    dd 0, 0, 0  ; FSTAT, UNLINK, MKDIR (handled above)
    dd 0, 0     ; CLOCK_REALTIME, SLEEP_NS (handled above)
    dd 79       ; GETCWD
    dd 293      ; PIPE -> pipe2
    dd 80       ; CHDIR
    dd 16       ; ISATTY -> ioctl handler
assert ($ - axp_sys_table) / 4 = AXP_SYS_COUNT
