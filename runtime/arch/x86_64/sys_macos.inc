; =============================================================================
; Logical syscalls on macOS x86-64: call libSystem (System V).
; IDs, flags and errno keep the canonical AXP (Linux) values; translated here.
; No address table in .text, so Mach-O needs no text relocations.
; =============================================================================

MAC_O_NONBLOCK  = 4
MAC_MAP_ANON    = 0x1000
MAC_AT_FDCWD    = -2
MAC_AF_INET6    = 30
MAC_F_SETFL     = 4

macro MAC_CASE id, label
{
    cmp     rdi, id
    je      label
}

; Functions returning int: sign-extend, then check for errors
macro MAC_INT_RESULT
{
    movsxd  rax, eax
    jmp     axp_sys.check
}

; r9d = Linux flags; add the matching macOS flag to edx
macro MAC_FLAG linux, mac
{
    test    r9d, linux
    jz      @f
    or      edx, mac
@@:
}

macro MAC_ERRNO bsd, linux
{
    cmp     eax, bsd
    jne     @f
    mov     eax, linux
    jmp     mac_errno.negate
@@:
}

; int64 axp_sys(id, a1..a6)
axp_sys:
    push    rbp
    mov     rbp, rsp
    and     rsp, -16
    mov     rax, [rbp + 16]                 ; a6
    MAC_CASE AXP_SYS_READ,     .read
    MAC_CASE AXP_SYS_WRITE,    .write
    MAC_CASE AXP_SYS_OPENAT,   .openat
    MAC_CASE AXP_SYS_CLOSE,    .close
    MAC_CASE AXP_SYS_MMAP,     .mmap
    MAC_CASE AXP_SYS_MUNMAP,   .munmap
    MAC_CASE AXP_SYS_MPROTECT, .mprotect
    MAC_CASE AXP_SYS_EXIT,     .exit
    MAC_CASE AXP_SYS_SOCKET,   .socket
    MAC_CASE AXP_SYS_KILL,     .kill
    MAC_CASE AXP_SYS_BIND,       .bind
    MAC_CASE AXP_SYS_LISTEN,     .listen
    MAC_CASE AXP_SYS_ACCEPT,     .accept
    MAC_CASE AXP_SYS_CONNECT,    .connect
    MAC_CASE AXP_SYS_SETSOCKOPT, .setsockopt
    MAC_CASE AXP_SYS_SHUTDOWN,   .shutdown
    MAC_CASE AXP_SYS_CLOCK_MONOTONIC, .clock
    MAC_CASE AXP_SYS_CLOCK_REALTIME, .clock_realtime
    MAC_CASE AXP_SYS_SLEEP_NS,      .sleep_ns
    MAC_CASE AXP_SYS_GETRANDOM,  .getrandom
    MAC_CASE AXP_SYS_SPAWN,      .spawn
    MAC_CASE AXP_SYS_WAIT,       .wait
    MAC_CASE AXP_SYS_LSEEK,      .lseek
    MAC_CASE AXP_SYS_FSTAT,      .fstat
    MAC_CASE AXP_SYS_UNLINK,     .unlink
    MAC_CASE AXP_SYS_MKDIR,      .mkdir
    MAC_CASE AXP_SYS_GETCWD,     .getcwd
    MAC_CASE AXP_SYS_PIPE,       .pipe
    MAC_CASE AXP_SYS_CHDIR,      .chdir
    MAC_CASE AXP_SYS_ISATTY,     .isatty
    mov     rax, -38                        ; -ENOSYS (URING_*, CLONE3, WAITID)
    jmp     .done

.read:
    mov     rdi, rsi
    mov     rsi, rdx
    mov     rdx, rcx
    call    read
    jmp     .check
.write:
    mov     rdi, rsi
    mov     rsi, rdx
    mov     rdx, rcx
    call    write
    jmp     .check

.openat:                                    ; dirfd, path, flags, mode
    mov     rdi, rsi
    cmp     rdi, -100
    mov     eax, MAC_AT_FDCWD
    cmove   edi, eax
    mov     rsi, rdx
    mov     r9d, ecx                        ; Linux-style flags
    mov     rcx, r8                         ; mode (variadic)
    mov     edx, r9d
    and     edx, 3                          ; O_ACCMODE values are identical
    MAC_FLAG 0x40,  0x200                   ; O_CREAT
    MAC_FLAG 0x80,  0x800                   ; O_EXCL
    MAC_FLAG 0x200, 0x400                   ; O_TRUNC
    MAC_FLAG 0x400, 8                       ; O_APPEND
    MAC_FLAG 0x800, MAC_O_NONBLOCK
    xor     eax, eax
    call    openat
    MAC_INT_RESULT

.close:
    mov     rdi, rsi
    call    close
    MAC_INT_RESULT

.mmap:                                      ; addr, len, prot, flags, fd, off
    mov     rdi, rsi
    mov     rsi, rdx
    mov     rdx, rcx
    mov     ecx, r8d
    and     ecx, 0x13                       ; SHARED, PRIVATE, FIXED
    test    r8d, 0x20                       ; MAP_ANONYMOUS
    jz      .mmap_flags_ok
    or      ecx, MAC_MAP_ANON
.mmap_flags_ok:
    mov     r8, r9                          ; fd
    mov     r9, rax                         ; offset
    call    mmap
    jmp     .check

.munmap:
    mov     rdi, rsi
    mov     rsi, rdx
    call    munmap
    MAC_INT_RESULT
.mprotect:
    mov     rdi, rsi
    mov     rsi, rdx
    mov     rdx, rcx
    call    mprotect
    MAC_INT_RESULT
.exit:
    mov     rdi, rsi
    call    _exit

.socket:                                    ; domain, type, protocol
    mov     rdi, rsi
    mov     eax, MAC_AF_INET6
    cmp     rdi, 10
    cmove   edi, eax
    mov     rsi, rdx                        ; type
    mov     rdx, rcx                        ; protocol
    push    rsi
    push    rsi                             ; keep the stack 16-byte aligned
    and     esi, 0xF
    call    socket
    pop     rsi
    pop     rsi
    test    eax, eax
    js      .socket_done
    test    esi, 0x800                      ; SOCK_NONBLOCK
    jz      .socket_done
    push    rax
    push    rax
    mov     edi, eax
    mov     esi, MAC_F_SETFL
    mov     edx, MAC_O_NONBLOCK
    xor     eax, eax
    call    fcntl
    pop     rax
    pop     rax
.socket_done:
    MAC_INT_RESULT

.kill:
    mov     rdi, rsi
    mov     rsi, rdx
    call    kill
    MAC_INT_RESULT


; Every handler starts with rsp 16-byte aligned and rbp as the frame.
.bind:
    sub     rsp, 128
    call    mac_sockaddr_in
    call    bind
    MAC_INT_RESULT
.connect:
    sub     rsp, 128
    call    mac_sockaddr_in
    call    connect
    MAC_INT_RESULT
.listen:
    mov     rdi, rsi
    mov     rsi, rdx
    call    listen
    MAC_INT_RESULT
.shutdown:
    mov     rdi, rsi
    mov     rsi, rdx
    call    shutdown
    MAC_INT_RESULT

.accept:                                    ; (fd, addr, addrlen*, flags)
    sub     rsp, 32
    mov     [rsp], rdx                      ; addr
    mov     [rsp + 8], r8                   ; flags
    mov     rdi, rsi
    mov     rsi, rdx
    mov     rdx, rcx
    call    accept
    test    eax, eax
    js      .accept_done
    mov     [rsp + 16], rax
    mov     rcx, [rsp]
    test    rcx, rcx
    jz      .accept_mode
    movzx   edx, byte [rcx + 1]             ; BSD: u8 len, u8 family
    cmp     edx, MAC_AF_INET6
    mov     eax, 10
    cmove   edx, eax
    mov     word [rcx], dx
.accept_mode:                               ; BSD inherits O_NONBLOCK: set it
    mov     edx, MAC_O_NONBLOCK             ; explicitly either way
    xor     eax, eax
    test    qword [rsp + 8], 0x800
    cmovz   edx, eax
    mov     edi, dword [rsp + 16]
    mov     esi, MAC_F_SETFL
    call    fcntl
    mov     rax, [rsp + 16]
.accept_done:
    MAC_INT_RESULT

.setsockopt:                                ; (fd, level, name, val, len)
    mov     rdi, rsi
    mov     rsi, rdx
    mov     rdx, rcx
    mov     rcx, r8
    mov     r8, r9
    cmp     rsi, 1                          ; SOL_SOCKET
    jne     .setsockopt_call
    mov     esi, 0xFFFF
    mov     eax, 4                          ; SO_REUSEADDR
    cmp     rdx, 2
    je      .setsockopt_name
    mov     eax, 8                          ; SO_KEEPALIVE
    cmp     rdx, 9
    je      .setsockopt_name
    mov     eax, 0x1001                     ; SO_SNDBUF
    cmp     rdx, 7
    je      .setsockopt_name
    mov     eax, 0x1002                     ; SO_RCVBUF
    cmp     rdx, 8
    je      .setsockopt_name
    mov     rax, -22
    jmp     .done
.setsockopt_name:
    mov     edx, eax
.setsockopt_call:
    call    setsockopt
    MAC_INT_RESULT

.clock:
    mov     edi, 4                          ; CLOCK_MONOTONIC_RAW
    call    clock_gettime_nsec_np
    jmp     .done

.clock_realtime:
    xor     edi, edi                        ; CLOCK_REALTIME
    call    clock_gettime_nsec_np
    jmp     .done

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
    mov     rdi, rsp
    xor     esi, esi
    call    nanosleep
    add     rsp, 16
    jmp     .check
.sleep_invalid:
    mov     rax, -22
    jmp     .done

.getrandom:                                 ; (buf, len); getentropy takes <= 256
    sub     rsp, 32
    mov     [rsp], rsi                      ; cursor
    mov     [rsp + 8], rdx                  ; remaining
    mov     [rsp + 16], rdx                 ; total
.random_next:
    mov     rsi, [rsp + 8]
    test    rsi, rsi
    jz      .random_done
    mov     eax, 256
    cmp     rsi, rax
    cmova   rsi, rax
    mov     [rsp + 24], rsi
    mov     rdi, [rsp]
    call    getentropy
    test    eax, eax
    jnz     .random_failed
    mov     rax, [rsp + 24]
    add     [rsp], rax
    sub     [rsp + 8], rax
    jmp     .random_next
.random_done:
    mov     rax, [rsp + 16]
    jmp     .done
.random_failed:
    mov     rax, -1
    jmp     .check

.spawn:                                     ; (path, argv, envp)
    sub     rsp, 16
    mov     r8, rdx                         ; argv
    mov     r9, rcx                         ; envp
    lea     rax, [mac_empty_env]
    test    r9, r9
    cmovz   r9, rax
    lea     rdi, [rsp]                      ; &pid
    mov     qword [rdi], 0
    xor     edx, edx                        ; file actions
    xor     ecx, ecx                        ; attributes
    call    posix_spawn
    test    eax, eax                        ; returns the error number itself
    jnz     .spawn_failed
    mov     eax, dword [rsp]
    jmp     .done
.spawn_failed:
    call    mac_errno_of
    jmp     .done

.wait:                                      ; (pid, flags)
    sub     rsp, 16
    mov     rdi, rsi
    mov     rsi, rsp
    and     edx, 1                          ; WNOHANG
    call    waitpid
    test    eax, eax
    js      .wait_failed
    jz      .running
    mov     eax, dword [rsp]
    mov     edx, eax
    and     edx, 0x7F                       ; terminating signal
    jnz     .signaled
    shr     eax, 8
    and     eax, 0xFF
    jmp     .done
.signaled:
    lea     eax, [rdx + 128]
    jmp     .done
.running:
    mov     rax, -11                        ; -EAGAIN
    jmp     .done
.wait_failed:
    mov     rax, -1
    jmp     .check

.lseek:
    mov     rdi, rsi
    mov     rsi, rdx
    mov     rdx, rcx
    call    lseek
    jmp     .check

.fstat:                                     ; (fd, axp_stat*)
    sub     rsp, 160                        ; struct stat is 144 bytes
    mov     [rsp + 144], rdx
    mov     rdi, rsi
    mov     rsi, rsp
    call    fstat64
    test    eax, eax
    jnz     .fstat_failed
    mov     rdx, [rsp + 144]
    mov     rax, [rsp + 96]                 ; st_size
    mov     [rdx + AXP_STAT_SIZE], rax
    movzx   eax, word [rsp + 4]             ; st_mode
    mov     [rdx + AXP_STAT_MODE], rax
    imul    rax, [rsp + 48], 1000000000     ; st_mtimespec
    add     rax, [rsp + 56]
    mov     [rdx + AXP_STAT_MTIME_NS], rax
    xor     eax, eax
    jmp     .done
.fstat_failed:
    mov     rax, -1
    jmp     .check

.unlink:                                    ; (path, flags)
    mov     rdi, rsi
    test    rdx, 0x200
    jnz     .rmdir
    call    unlink
    MAC_INT_RESULT
.rmdir:
    call    rmdir
    MAC_INT_RESULT
.mkdir:
    mov     rdi, rsi
    mov     rsi, rdx
    call    mkdir
    MAC_INT_RESULT
.getcwd:                                    ; (UTF-8 buffer, capacity)
    mov     rdi, rsi
    mov     rsi, rdx
    call    getcwd
    test    rax, rax
    jz      .getcwd_failed
    mov     rdi, rax
    call    strlen
    dec     rax
    jmp     .done
.getcwd_failed:
    call    mac_errno
    jmp     .done
.pipe:                                      ; (u64 handles[2])
    sub     rsp, 16
    mov     [rsp], rsi
    mov     rdi, rsi
    call    pipe
    test    eax, eax
    jnz     .pipe_failed
    mov     rdx, [rsp]
    mov     eax, dword [rdx]
    mov     ecx, dword [rdx + 4]
    mov     [rdx], rax
    mov     [rdx + 8], rcx
    add     rsp, 16
    xor     eax, eax
    jmp     .done
.pipe_failed:
    add     rsp, 16
    jmp     .check
.chdir:
    mov     rdi, rsi
    call    chdir
    MAC_INT_RESULT
.isatty:
    mov     edi, esi
    call    isatty
    test    eax, eax
    setnz   al
    movzx   eax, al
    jmp     .done
.check:                                     ; -1 -> canonical -errno
    cmp     rax, -1
    jne     .done
    call    mac_errno
.done:
    mov     rsp, rbp
    pop     rbp
    ret

; rax = -errno (Linux numbering). The caller's stack must be 16-byte aligned.
mac_errno:
    sub     rsp, 8
    call    __error
    add     rsp, 8
.translate:
    mov     eax, dword [rax]
    MAC_ERRNO 35, 11
    MAC_ERRNO 11, 35
    MAC_ERRNO 78, 38
    MAC_ERRNO 61, 111
    MAC_ERRNO 54, 104
    MAC_ERRNO 48, 98
    MAC_ERRNO 36, 115
    MAC_ERRNO 66, 39
    MAC_ERRNO 49, 99
    MAC_ERRNO 57, 107
.negate:
    neg     rax
    ret

; eax = BSD errno value -> rax = -errno (Linux numbering)
mac_errno_of:
    mov     dword [mac_errno_slot], eax
    lea     rax, [mac_errno_slot]
    jmp     mac_errno.translate

; Copy the Linux sockaddr (rdx, length rcx) of fd rsi into the BSD layout at
; [rsp + 8] of the caller, and set up (fd, address, length) for libSystem.
mac_sockaddr_in:
    mov     rdi, rsi
    mov     eax, 128
    cmp     rcx, rax
    cmova   rcx, rax
    mov     r8, rcx                         ; length
    mov     rsi, rdx
    lea     r9, [rsp + 8]
    xor     ecx, ecx
.copy:
    cmp     rcx, r8
    jae     .copied
    mov     al, [rsi + rcx]
    mov     [r9 + rcx], al
    inc     rcx
    jmp     .copy
.copied:
    movzx   eax, word [r9]                  ; family
    mov     edx, MAC_AF_INET6
    cmp     eax, 10
    cmove   eax, edx
    mov     [r9], r8b                       ; u8 len
    mov     [r9 + 1], al                    ; u8 family
    mov     rsi, r9
    mov     rdx, r8
    ret

align 8
mac_empty_env:
    dq 0

section '.data' writeable align 8
mac_errno_slot  dd 0
TEXT_SECTION
