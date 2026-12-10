; =============================================================================
; Logical syscalls on Windows x64: call kernel32 / ws2_32.
; IDs, flags and errno keep the canonical AXP (Linux) values.
; fd 0/1/2 = stdin/stdout/stderr; any other fd is a HANDLE or SOCKET.
; =============================================================================

; Frame for calling Windows APIs: saves callee-saved registers, aligns to 16,
; reserves shadow space. `locals` bytes of locals start at [rsp + WIN_LOCALS].
WIN_LOCALS = 64                             ; 32 bytes of shadow space + 4 stack arguments

macro WIN_ENTER locals
{
    push    rbp
    mov     rbp, rsp
    push    rbx
    push    r12
    push    r13
    push    r14
    sub     rsp, WIN_LOCALS + locals
    and     rsp, -16
}

macro WIN_LEAVE
{
    lea     rsp, [rbp - 32]
    pop     r14
    pop     r13
    pop     r12
    pop     rbx
    pop     rbp
    ret
}

MEM_COMMIT_RESERVE      = 0x3000
MEM_RELEASE             = 0x8000
CP_UTF8                 = 65001
FILE_SHARE_RW           = 3
GENERIC_READ            = 0x80000000
GENERIC_WRITE           = 0x40000000
FILE_APPEND_DATA        = 4
FILE_ATTRIBUTE_NORMAL   = 0x80
FILE_FLAG_OVERLAPPED    = 0x40000000
ERROR_BROKEN_PIPE       = 109
FIONBIO                 = 0x8004667E

PATH_CHARS              = 1024
SYS_A1                  = WIN_LOCALS + 0    ; saved logical arguments
SYS_A2                  = WIN_LOCALS + 8
SYS_A3                  = WIN_LOCALS + 16
SYS_A4                  = WIN_LOCALS + 24
SYS_A5                  = WIN_LOCALS + 32
SYS_A6                  = WIN_LOCALS + 40
SYS_TMP                 = WIN_LOCALS + 48
SYS_PATH                = WIN_LOCALS + 64
SYS_LOCALS              = 64 + PATH_CHARS * 2

; int64 axp_sys(id, a1..a6)   (System V: rdi, rsi, rdx, rcx, r8, r9, [rsp+8])
axp_sys:
    WIN_ENTER SYS_LOCALS
    mov     [rsp + SYS_A1], rsi
    mov     [rsp + SYS_A2], rdx
    mov     [rsp + SYS_A3], rcx
    mov     [rsp + SYS_A4], r8
    mov     [rsp + SYS_A5], r9
    mov     rax, [rbp + 16]
    mov     [rsp + SYS_A6], rax
    cmp     rdi, AXP_SYS_COUNT
    jae     .nosys
    lea     rax, [win_sys_table]
    jmp     qword [rax + rdi*8]

.nosys:
    mov     rax, -38                        ; -ENOSYS
    jmp     .done

.read:
    mov     rcx, [rsp + SYS_A1]
    call    win_handle
    mov     rcx, rax
    mov     rdx, [rsp + SYS_A2]
    mov     r8, [rsp + SYS_A3]
    lea     r9, [rsp + SYS_TMP]
    mov     qword [rsp + SYS_TMP], 0
    mov     qword [rsp + 32], 0
    call    [ReadFile]
    test    eax, eax
    jnz     .count
    call    [GetLastError]
    cmp     eax, ERROR_BROKEN_PIPE          ; write end closed = EOF
    jne     .from_code
    xor     eax, eax
    jmp     .done

.write:
    mov     rcx, [rsp + SYS_A1]
    call    win_handle
    mov     rcx, rax
    mov     rdx, [rsp + SYS_A2]
    mov     r8, [rsp + SYS_A3]
    lea     r9, [rsp + SYS_TMP]
    mov     qword [rsp + SYS_TMP], 0
    mov     qword [rsp + 32], 0
    call    [WriteFile]
    test    eax, eax
    jz      .failed
.count:
    mov     eax, dword [rsp + SYS_TMP]
    jmp     .done

.openat:
    cmp     qword [rsp + SYS_A1], -100      ; only AT_FDCWD is supported
    jne     .nosys
    mov     ecx, CP_UTF8
    xor     edx, edx
    mov     r8, [rsp + SYS_A2]
    mov     r9, -1
    lea     rax, [rsp + SYS_PATH]
    mov     [rsp + 32], rax
    mov     qword [rsp + 40], PATH_CHARS
    call    [MultiByteToWideChar]
    test    eax, eax
    jz      .invalid

    mov     rbx, [rsp + SYS_A3]             ; Linux-style flags
    mov     eax, ebx
    and     eax, 3
    mov     edx, GENERIC_READ
    cmp     eax, 1                          ; O_WRONLY
    mov     ecx, GENERIC_WRITE
    cmove   edx, ecx
    cmp     eax, 2                          ; O_RDWR
    mov     ecx, GENERIC_READ or GENERIC_WRITE
    cmove   edx, ecx
    test    ebx, 0x400                      ; O_APPEND
    jz      .access_ok
    and     edx, not GENERIC_WRITE
    or      edx, FILE_APPEND_DATA
.access_ok:
    mov     eax, 3                          ; OPEN_EXISTING
    test    ebx, 0x40                       ; O_CREAT
    jz      .no_create
    mov     eax, 1                          ; CREATE_NEW
    test    ebx, 0x80                       ; O_EXCL
    jnz     .how_ok
    mov     eax, 2                          ; CREATE_ALWAYS
    test    ebx, 0x200                      ; O_TRUNC
    jnz     .how_ok
    mov     eax, 4                          ; OPEN_ALWAYS
    jmp     .how_ok
.no_create:
    test    ebx, 0x200
    jz      .how_ok
    mov     eax, 5                          ; TRUNCATE_EXISTING
.how_ok:
    mov     [rsp + 32], rax
    mov     eax, FILE_ATTRIBUTE_NORMAL
    mov     ecx, FILE_ATTRIBUTE_NORMAL or FILE_FLAG_OVERLAPPED
    test    ebx, 0x800                      ; O_NONBLOCK
    cmovnz  eax, ecx
    mov     [rsp + 40], rax
    mov     qword [rsp + 48], 0
    lea     rcx, [rsp + SYS_PATH]
    mov     r8d, FILE_SHARE_RW
    xor     r9d, r9d
    call    [CreateFileW]
    cmp     rax, -1
    je      .failed
    jmp     .done

.close:
    mov     rcx, [rsp + SYS_A1]
    call    [closesocket]
    test    eax, eax
    jz      .done
    mov     rcx, [rsp + SYS_A1]
    call    win_handle
    mov     rcx, rax
    call    [CloseHandle]
    test    eax, eax
    jz      .badfd
    xor     eax, eax
    jmp     .done

.mmap:                                      ; addr, len, prot, flags, fd, off
    test    qword [rsp + SYS_A4], 0x20      ; MAP_ANONYMOUS
    jz      .mmap_file
    mov     rax, [rsp + SYS_A3]
    and     eax, 7
    lea     rcx, [win_protect]
    movzx   r9d, byte [rcx + rax]
    mov     rcx, [rsp + SYS_A1]
    mov     rdx, [rsp + SYS_A2]
    mov     r8d, MEM_COMMIT_RESERVE
    call    [VirtualAlloc]
    test    rax, rax
    jz      .failed
    jmp     .done
.mmap_file:                                 ; r12 = shared write (MAP_SHARED + W)
    xor     r12d, r12d
    test    qword [rsp + SYS_A4], 1
    jz      .private
    test    qword [rsp + SYS_A3], 2
    jz      .private
    mov     r12d, 1
.private:
    mov     rcx, [rsp + SYS_A5]
    call    win_handle
    mov     rcx, rax
    xor     edx, edx
    mov     r8d, 2                          ; PAGE_READONLY
    mov     eax, 4                          ; PAGE_READWRITE
    test    r12d, r12d
    cmovnz  r8d, eax
    xor     r9d, r9d
    mov     qword [rsp + 32], 0
    mov     qword [rsp + 40], 0
    call    [CreateFileMappingW]
    test    rax, rax
    jz      .failed
    mov     rbx, rax                        ; handle mapping
    mov     edx, 4                          ; FILE_MAP_READ
    test    qword [rsp + SYS_A3], 2
    mov     eax, 1                          ; FILE_MAP_COPY
    cmovnz  edx, eax
    mov     eax, 2                          ; FILE_MAP_WRITE
    test    r12d, r12d
    cmovnz  edx, eax
    mov     rcx, rbx
    mov     r9d, dword [rsp + SYS_A6]       ; low offset
    mov     r8d, dword [rsp + SYS_A6 + 4]   ; offset cao
    mov     rax, [rsp + SYS_A2]
    mov     [rsp + 32], rax
    call    [MapViewOfFile]
    mov     r13, rax
    xor     r14d, r14d
    test    rax, rax
    jnz     .mapped
    call    [GetLastError]
    mov     r14d, eax
.mapped:
    mov     rcx, rbx
    call    [CloseHandle]
    mov     rax, r13
    test    rax, rax
    jnz     .done
    mov     eax, r14d
    jmp     .from_code

.munmap:
    mov     rcx, [rsp + SYS_A1]
    xor     edx, edx
    mov     r8d, MEM_RELEASE
    call    [VirtualFree]
    test    eax, eax
    jnz     .zero
    mov     rcx, [rsp + SYS_A1]
    call    [UnmapViewOfFile]
    test    eax, eax
    jz      .invalid
.zero:
    xor     eax, eax
    jmp     .done

.mprotect:
    mov     rax, [rsp + SYS_A3]
    and     eax, 7
    lea     rcx, [win_protect]
    movzx   r8d, byte [rcx + rax]
    mov     rcx, [rsp + SYS_A1]
    mov     rdx, [rsp + SYS_A2]
    lea     r9, [rsp + SYS_TMP]
    call    [VirtualProtect]
    test    eax, eax
    jz      .failed
    test    qword [rsp + SYS_A3], 4         ; PROT_EXEC
    jz      .zero
    mov     rcx, -1                         ; current process
    mov     rdx, [rsp + SYS_A1]
    mov     r8, [rsp + SYS_A2]
    call    [FlushInstructionCache]
    jmp     .zero

.exit:
    mov     rcx, [rsp + SYS_A1]
    call    [ExitProcess]

.socket:
    cmp     dword [wsa_started], 0
    jne     .ready
    mov     ecx, 0x0202
    lea     rdx, [wsa_data]
    call    [WSAStartup]
    test    eax, eax
    jnz     .invalid
    mov     dword [wsa_started], 1
.ready:
    mov     rcx, [rsp + SYS_A1]
    mov     eax, 23                         ; Windows AF_INET6
    cmp     rcx, 10                         ; Linux AF_INET6
    cmove   ecx, eax
    mov     rdx, [rsp + SYS_A2]
    and     edx, 0xF
    mov     r8, [rsp + SYS_A3]
    call    [socket]
    cmp     rax, -1
    je      .invalid
    test    qword [rsp + SYS_A2], 0x800     ; SOCK_NONBLOCK
    jz      .done
    mov     rbx, rax
    mov     qword [rsp + SYS_TMP], 1
    mov     rcx, rax
    mov     edx, FIONBIO
    lea     r8, [rsp + SYS_TMP]
    call    [ioctlsocket]
    mov     rax, rbx
    jmp     .done

.kill:
    mov     ecx, 1                          ; PROCESS_TERMINATE
    xor     edx, edx
    mov     r8, [rsp + SYS_A1]
    call    [OpenProcess]
    test    rax, rax
    jz      .no_process
    mov     rbx, rax
    cmp     qword [rsp + SYS_A2], 0         ; signal 0: existence check only
    je      .alive
    mov     rcx, rax
    mov     rdx, [rsp + SYS_A2]
    add     edx, 128
    call    [TerminateProcess]
    test    eax, eax
    jz      .denied
.alive:
    mov     rcx, rbx
    call    [CloseHandle]
    jmp     .zero
.denied:
    mov     rcx, rbx
    call    [CloseHandle]
    mov     rax, -13                        ; -EACCES
    jmp     .done
.no_process:
    mov     rax, -3                         ; -ESRCH
    jmp     .done

.badfd:
    mov     rax, -9
    jmp     .done
.invalid:
    mov     rax, -22
    jmp     .done
.failed:
    call    [GetLastError]
.from_code:
    call    win_errno
.done:
    WIN_LEAVE

; Convert fd (rcx) to HANDLE (rax). Leaf, called from an aligned frame.
win_handle:
    cmp     rcx, 2
    ja      .raw
    mov     rax, -10                        ; STD_INPUT_HANDLE = -10 - fd
    sub     rax, rcx
    mov     rcx, rax
    sub     rsp, 40
    call    [GetStdHandle]
    add     rsp, 40
    ret
.raw:
    mov     rax, rcx
    ret

; eax = Windows error code -> rax = -errno. Leaf.
win_errno:
    lea     rdx, [win_errors]
.scan:
    cmp     dword [rdx], 0
    je      .unknown
    cmp     dword [rdx], eax
    je      .found
    add     rdx, 8
    jmp     .scan
.unknown:
    mov     rax, -5                         ; -EIO
    ret
.found:
    mov     eax, dword [rdx + 4]
    neg     rax
    ret

align 8
win_sys_table:                              ; order matches spec/sys_ids.inc
    dq axp_sys.read, axp_sys.write, axp_sys.openat, axp_sys.close
    dq axp_sys.mmap, axp_sys.munmap, axp_sys.mprotect, axp_sys.exit
    dq axp_sys.socket
    dq axp_sys.nosys, axp_sys.nosys         ; URING_*: use axp_uring_*
    dq axp_sys.nosys, axp_sys.nosys         ; CLONE3, WAITID: Linux only
    dq axp_sys.kill
assert ($ - win_sys_table) / 8 = AXP_SYS_COUNT

win_errors:                                 ; (Windows code, Linux errno)
    dd 2, 2,    3, 2,    5, 13,   6, 9,    8, 12,   14, 12,  1455, 12
    dd 80, 17,  183, 17, 87, 22,  487, 22, 109, 32, 232, 32, 0, 0

win_protect:                                ; index = PROT_* (R=1 W=2 X=4)
    db 0x01, 0x02, 0x04, 0x04, 0x20, 0x20, 0x40, 0x40
