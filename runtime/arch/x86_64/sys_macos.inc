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
    movsxd  rax, eax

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
    mov     eax, dword [rax]
    MAC_ERRNO 35, 11
    MAC_ERRNO 11, 35
    MAC_ERRNO 78, 38
    MAC_ERRNO 61, 111
    MAC_ERRNO 54, 104
    MAC_ERRNO 48, 98
    MAC_ERRNO 36, 115
.negate:
    neg     rax
    ret
