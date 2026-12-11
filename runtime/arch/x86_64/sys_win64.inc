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
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
ERROR_BROKEN_PIPE       = 109
FIONBIO                 = 0x8004667E

PATH_CHARS              = 1024
SPAWN_SLOTS             = 64
SPAWN_MEMORY            = 0x20000          ; command line + wide copies
SPAWN_LINE_MAX          = 0x4000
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
    cmp     qword [rsp + SYS_A1], 2
    jbe     .read_file
    mov     rcx, [rsp + SYS_A1]             ; sockets need recv
    mov     rdx, [rsp + SYS_A2]
    mov     r8, [rsp + SYS_A3]
    xor     r9d, r9d
    call    [recv]
    call    win_socket_result
    jnc     .done
.read_file:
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
    cmp     qword [rsp + SYS_A1], 2
    jbe     .write_file
    mov     rcx, [rsp + SYS_A1]
    mov     rdx, [rsp + SYS_A2]
    mov     r8, [rsp + SYS_A3]
    xor     r9d, r9d
    call    [send]
    call    win_socket_result
    jnc     .done
.write_file:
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
    mov     eax, FILE_ATTRIBUTE_NORMAL or FILE_FLAG_BACKUP_SEMANTICS
    mov     ecx, FILE_ATTRIBUTE_NORMAL or FILE_FLAG_BACKUP_SEMANTICS or FILE_FLAG_OVERLAPPED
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


.bind:
    call    win_sockaddr
    call    [bind]
    jmp     .socket_status
.connect:
    call    win_sockaddr
    call    [connect]
    test    eax, eax
    jz      .zero
    call    [WSAGetLastError]
    cmp     eax, 10035                      ; would block: connect in progress
    jne     .from_code
    mov     rax, -115                       ; -EINPROGRESS
    jmp     .done
.listen:
    mov     rcx, [rsp + SYS_A1]
    mov     rdx, [rsp + SYS_A2]
    call    [listen]
    jmp     .socket_status
.shutdown:
    mov     rcx, [rsp + SYS_A1]
    mov     rdx, [rsp + SYS_A2]
    call    [shutdown]
.socket_status:
    test    eax, eax
    jz      .zero
.socket_error:
    call    [WSAGetLastError]
    jmp     .from_code

.accept:                                    ; (fd, addr, addrlen*, flags)
    mov     rcx, [rsp + SYS_A1]
    mov     rdx, [rsp + SYS_A2]
    mov     r8, [rsp + SYS_A3]
    call    [accept]
    cmp     rax, -1
    je      .socket_error
    mov     rbx, rax
    mov     rcx, [rsp + SYS_A2]
    test    rcx, rcx
    jz      .accept_mode
    cmp     word [rcx], 23                  ; AF_INET6 -> Linux value
    jne     .accept_mode
    mov     word [rcx], 10
.accept_mode:                               ; set blocking mode explicitly
    xor     eax, eax
    test    qword [rsp + SYS_A4], 0x800
    setnz   al
    mov     [rsp + SYS_TMP], rax
    mov     rcx, rbx
    mov     edx, FIONBIO
    lea     r8, [rsp + SYS_TMP]
    call    [ioctlsocket]
    mov     rax, rbx
    jmp     .done

.setsockopt:                                ; (fd, level, name, val, len)
    mov     rcx, [rsp + SYS_A1]
    mov     rdx, [rsp + SYS_A2]
    mov     r8, [rsp + SYS_A3]
    cmp     rdx, 1                          ; SOL_SOCKET
    jne     .setsockopt_call
    mov     edx, 0xFFFF
    mov     eax, 4                          ; SO_REUSEADDR
    cmp     r8, 2
    je      .setsockopt_name
    mov     eax, 8                          ; SO_KEEPALIVE
    cmp     r8, 9
    je      .setsockopt_name
    mov     eax, 0x1001                     ; SO_SNDBUF
    cmp     r8, 7
    je      .setsockopt_name
    mov     eax, 0x1002                     ; SO_RCVBUF
    cmp     r8, 8
    jne     .invalid
.setsockopt_name:
    mov     r8d, eax
.setsockopt_call:
    mov     r9, [rsp + SYS_A4]
    mov     rax, [rsp + SYS_A5]
    mov     [rsp + 32], rax
    call    [setsockopt]
    jmp     .socket_status

.clock:
    lea     rcx, [rsp + SYS_TMP]
    call    [QueryPerformanceFrequency]
    lea     rcx, [rsp + SYS_A1]
    call    [QueryPerformanceCounter]
    mov     rax, [rsp + SYS_A1]
    mov     ecx, 1000000000
    mul     rcx                             ; 128-bit: no overflow
    div     qword [rsp + SYS_TMP]
    jmp     .done

.clock_realtime:
    lea     rcx, [rsp + SYS_TMP]
    call    [GetSystemTimeAsFileTime]
    mov     eax, dword [rsp + SYS_TMP]
    mov     edx, dword [rsp + SYS_TMP + 4]
    shl     rdx, 32
    or      rax, rdx
    mov     rcx, 116444736000000000
    sub     rax, rcx
    imul    rax, rax, 100
    jmp     .done

.sleep_ns:
    mov     rax, [rsp + SYS_A1]
    test    rax, rax
    js      .invalid
    xor     edx, edx
    mov     rcx, 1000000
    div     rcx
    test    rdx, rdx
    jz      .sleep_store
    inc     rax
.sleep_store:
    mov     [rsp + SYS_TMP], rax
.sleep_loop:
    mov     rax, [rsp + SYS_TMP]
    test    rax, rax
    jz      .zero
    mov     ecx, -1
    cmp     rax, rcx
    cmovb   rcx, rax
    sub     rax, rcx
    mov     [rsp + SYS_TMP], rax
    call    [Sleep]
    jmp     .sleep_loop

.getrandom:                                 ; (buf, len)
    xor     ecx, ecx
    mov     rdx, [rsp + SYS_A1]
    mov     r8, [rsp + SYS_A2]
    mov     r9d, 2                          ; BCRYPT_USE_SYSTEM_PREFERRED_RNG
    call    [BCryptGenRandom]
    test    eax, eax
    jnz     .invalid
    mov     rax, [rsp + SYS_A2]
    jmp     .done

.lseek:                                     ; (fd, offset, whence)
    mov     rcx, [rsp + SYS_A1]
    call    win_handle
    mov     rcx, rax
    mov     rdx, [rsp + SYS_A2]
    lea     r8, [rsp + SYS_TMP]
    mov     r9, [rsp + SYS_A3]
    call    [SetFilePointerEx]
    test    eax, eax
    jz      .failed
    mov     rax, [rsp + SYS_TMP]
    jmp     .done

.fstat:                                     ; (fd, axp_stat*)
    mov     rcx, [rsp + SYS_A1]
    call    win_handle
    mov     rcx, rax
    lea     rdx, [rsp + SYS_PATH]           ; BY_HANDLE_FILE_INFORMATION
    call    [GetFileInformationByHandle]
    test    eax, eax
    jz      .failed
    mov     rdx, [rsp + SYS_A2]
    mov     eax, dword [rsp + SYS_PATH + 32]    ; size high
    shl     rax, 32
    mov     ecx, dword [rsp + SYS_PATH + 36]    ; size low
    or      rax, rcx
    mov     [rdx + AXP_STAT_SIZE], rax
    mov     eax, 0x81A4                     ; regular file, 0644
    mov     ecx, 0x41ED                     ; directory, 0755
    test    dword [rsp + SYS_PATH], 0x10    ; FILE_ATTRIBUTE_DIRECTORY
    cmovnz  eax, ecx
    mov     [rdx + AXP_STAT_MODE], rax
    mov     rax, [rsp + SYS_PATH + 20]      ; last write, 100 ns since 1601
    mov     rcx, 116444736000000000
    sub     rax, rcx
    imul    rax, rax, 100
    mov     [rdx + AXP_STAT_MTIME_NS], rax
    jmp     .zero

.unlink:                                    ; (path, flags)
    mov     r8, [rsp + SYS_A1]
    call    win_wide_path
    test    eax, eax
    jz      .invalid
    lea     rcx, [rsp + SYS_PATH]
    test    qword [rsp + SYS_A2], 0x200
    jnz     .rmdir
    call    [DeleteFileW]
    jmp     .bool_status
.rmdir:
    call    [RemoveDirectoryW]
    jmp     .bool_status
.mkdir:
    mov     r8, [rsp + SYS_A1]
    call    win_wide_path
    test    eax, eax
    jz      .invalid
    lea     rcx, [rsp + SYS_PATH]
    xor     edx, edx
    call    [CreateDirectoryW]
.bool_status:
    test    eax, eax
    jz      .failed
    jmp     .zero
.getcwd:                                    ; UTF-8 output, bytes excluding NUL
    mov     rax, [rsp + SYS_A2]
    cmp     rax, 0x7FFFFFFF
    ja      .invalid
    xor     ecx, ecx
    xor     edx, edx
    call    [GetCurrentDirectoryW]
    test    eax, eax
    jz      .failed
    mov     r13d, eax
    mov     edx, eax
    shl     rdx, 1
    xor     ecx, ecx
    mov     r8d, MEM_COMMIT_RESERVE
    mov     r9d, 4                          ; PAGE_READWRITE
    call    [VirtualAlloc]
    test    rax, rax
    jz      .failed
    mov     r12, rax
    mov     ecx, r13d
    mov     rdx, r12
    call    [GetCurrentDirectoryW]
    test    eax, eax
    jz      .getcwd_free_failed
    mov     ecx, CP_UTF8
    xor     edx, edx
    mov     r8, r12
    mov     r9, -1
    mov     rax, [rsp + SYS_A1]
    mov     [rsp + 32], rax
    mov     rax, [rsp + SYS_A2]
    mov     [rsp + 40], rax
    mov     qword [rsp + 48], 0
    mov     qword [rsp + 56], 0
    call    [WideCharToMultiByte]
    test    eax, eax
    jz      .getcwd_free_failed
    dec     eax
    movsxd  r13, eax
    jmp     .getcwd_free
.getcwd_free_failed:
    call    [GetLastError]
    call    win_errno
    mov     r13, rax
.getcwd_free:
    mov     rcx, r12
    xor     edx, edx
    mov     r8d, MEM_RELEASE
    call    [VirtualFree]
    mov     rax, r13
    jmp     .done
.pipe:                                      ; (u64 handles[2])
    mov     rcx, [rsp + SYS_A1]
    lea     rdx, [rcx + 8]
    xor     r8d, r8d
    xor     r9d, r9d
    call    [CreatePipe]
    test    eax, eax
    jz      .failed
    xor     eax, eax
    jmp     .done
.chdir:                                     ; (UTF-8 path)
    mov     r8, [rsp + SYS_A1]
    call    win_wide_path
    test    eax, eax
    jz      .invalid
    lea     rcx, [rsp + SYS_PATH]
    call    [SetCurrentDirectoryW]
    test    eax, eax
    jz      .failed
    xor     eax, eax
    jmp     .done
.isatty:                                    ; (fd) -> 1 for a console handle
    mov     rcx, [rsp + SYS_A1]
    call    win_handle
    mov     rcx, rax
    lea     rdx, [rsp + SYS_TMP]
    call    [GetConsoleMode]
    test    eax, eax
    setnz   al
    movzx   eax, al
    jmp     .done

.spawn:                                     ; (path, argv, envp)
    call    win_spawn
    jmp     .done
.wait:                                      ; (pid, flags)
    call    win_wait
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
    dq axp_sys.bind, axp_sys.listen, axp_sys.accept, axp_sys.connect
    dq axp_sys.setsockopt, axp_sys.shutdown, axp_sys.clock, axp_sys.getrandom
    dq axp_sys.spawn, axp_sys.wait, axp_sys.lseek, axp_sys.fstat
    dq axp_sys.unlink, axp_sys.mkdir, axp_sys.clock_realtime, axp_sys.sleep_ns
    dq axp_sys.getcwd
    dq axp_sys.pipe
    dq axp_sys.chdir
    dq axp_sys.isatty
assert ($ - win_sys_table) / 8 = AXP_SYS_COUNT

win_errors:                                 ; (Windows code, Linux errno)
    dd 2, 2,    3, 2,    5, 13,   6, 9,    8, 12,   14, 12,  1455, 12
    dd 80, 17,  183, 17, 87, 22,  487, 22, 109, 32, 232, 32
    dd 145, 39, 267, 20                       ; not empty, not a directory
    dd 10048, 98, 10049, 99, 10061, 111, 10054, 104, 10035, 11, 10022, 22
    dd 10038, 9, 10057, 107, 122, 34, 0, 0

win_protect:                                ; index = PROT_* (R=1 W=2 X=4)
    db 0x01, 0x02, 0x04, 0x04, 0x20, 0x20, 0x40, 0x40

; After recv/send. CF = 1: the fd is not a socket, use the file API instead.
; Otherwise rax = byte count or -errno. Called from an aligned frame.
win_socket_result:
    cmp     eax, -1
    jne     .count
    sub     rsp, 40
    call    [WSAGetLastError]
    cmp     eax, 10038                      ; WSAENOTSOCK
    je      .not_socket
    cmp     eax, 10093                      ; WSANOTINITIALISED
    je      .not_socket
    call    win_errno
    add     rsp, 40
    clc
    ret
.not_socket:
    add     rsp, 40
    stc
    ret
.count:
    movsxd  rax, eax
    clc
    ret

; r8 = UTF-8 path -> UTF-16 at the caller's [rsp + SYS_PATH]; eax = 0 on failure
win_wide_path:
    sub     rsp, 56
    mov     ecx, CP_UTF8
    xor     edx, edx
    mov     r9, -1
    lea     rax, [rsp + 64 + SYS_PATH]
    mov     [rsp + 32], rax
    mov     qword [rsp + 40], PATH_CHARS
    call    [MultiByteToWideChar]
    add     rsp, 56
    ret

; Copy the Linux sockaddr into the caller's [rsp + SYS_PATH] with the Windows
; family value, and set up rcx = socket, rdx = address, r8 = length.
win_sockaddr:
    mov     r8, [rsp + 8 + SYS_A3]
    mov     eax, 128
    cmp     r8, rax
    cmova   r8, rax
    mov     rdx, [rsp + 8 + SYS_A2]
    lea     r9, [rsp + 8 + SYS_PATH]
    xor     ecx, ecx
.copy:
    cmp     rcx, r8
    jae     .copied
    mov     al, [rdx + rcx]
    mov     [r9 + rcx], al
    inc     rcx
    jmp     .copy
.copied:
    cmp     word [r9], 10
    jne     .family_ok
    mov     word [r9], 23
.family_ok:
    mov     rdx, r9
    mov     rcx, [rsp + 8 + SYS_A1]
    ret

include 'spawn_win64.inc'
