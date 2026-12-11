; =============================================================================
; AXP_SYS_SPAWN / AXP_SYS_WAIT on Windows x64.
; The process handle is kept in spawn_table until WAIT, so the pid stays valid.
; =============================================================================

; Locals of win_spawn, relative to rsp
SP_PATH         = WIN_LOCALS + 48           ; 6 stack arguments above shadow
SP_ARGV         = SP_PATH + 8
SP_MEM          = SP_ARGV + 8
SP_SLOT         = SP_MEM + 8
SP_INFO         = SP_SLOT + 8               ; PROCESS_INFORMATION (24)
SP_STARTUP      = SP_INFO + 24              ; STARTUPINFOW (104)
SP_ENV_PTR      = SP_STARTUP + 104
SP_ENV_CURSOR   = SP_ENV_PTR + 8
SP_ENV_REMAIN   = SP_ENV_CURSOR + 8
SP_LOCALS       = SP_ENV_REMAIN + 8 - WIN_LOCALS

; Offsets inside the scratch allocation
SP_LINE         = 0                         ; UTF-8 command line
SP_WIDE_LINE    = SPAWN_LINE_MAX
SP_WIDE_PATH    = SPAWN_LINE_MAX * 3
SP_ENV_BLOCK    = SP_WIDE_PATH + PATH_CHARS * 2
SP_ENV_CAPACITY = 32767
CREATE_UNICODE_ENVIRONMENT = 0x400

; append byte `value` at rdi, failing when the line is full (end in r8)
macro LINE_PUT value
{
    cmp     rdi, r8
    jae     win_spawn.too_long
    mov     byte [rdi], value
    inc     rdi
}

; Reads SYS_A1/SYS_A2 of the axp_sys frame; returns pid or -errno in rax.
win_spawn:
    mov     rax, [rsp + 8 + SYS_A1]
    mov     rdx, [rsp + 8 + SYS_A2]
    mov     r8, [rsp + 8 + SYS_A3]
    WIN_ENTER SP_LOCALS
    mov     [rsp + SP_PATH], rax
    mov     [rsp + SP_ARGV], rdx
    mov     [rsp + SP_ENV_PTR], r8

    lea     r12, [spawn_table]              ; claim a free slot
    mov     ecx, SPAWN_SLOTS
.find:
    xor     eax, eax
    mov     rdx, -1
    lock cmpxchg [r12], rdx
    je      .claimed
    add     r12, 16
    dec     ecx
    jnz     .find
    mov     rax, -11                        ; -EAGAIN: too many children
    jmp     .leave
.claimed:
    mov     [rsp + SP_SLOT], r12
    xor     ecx, ecx
    mov     edx, SPAWN_MEMORY
    mov     r8d, MEM_COMMIT_RESERVE
    mov     r9d, 4                          ; PAGE_READWRITE
    call    [VirtualAlloc]
    test    rax, rax
    jz      .no_memory
    mov     [rsp + SP_MEM], rax

    ; build the command line with the quoting rules of the Microsoft C runtime
    mov     rdi, rax
    lea     r8, [rax + SPAWN_LINE_MAX - 2]
    mov     r13, [rsp + SP_ARGV]
.argument:
    mov     rsi, [r13]
    test    rsi, rsi
    jz      .line_done
    cmp     r13, [rsp + SP_ARGV]
    je      .open_quote
    LINE_PUT ' '
.open_quote:
    LINE_PUT '"'
.character:
    xor     ecx, ecx                        ; backslashes in a row
.backslashes:
    cmp     byte [rsi], '\'
    jne     .after
    inc     rsi
    inc     ecx
    jmp     .backslashes
.after:
    mov     al, [rsi]
    test    al, al
    jz      .closing
    cmp     al, '"'
    je      .quote
    jmp     .emit                           ; backslashes stay as they are
.closing:
    add     ecx, ecx                        ; double them before the quote
    jmp     .emit
.quote:
    lea     ecx, [rcx*2 + 1]
.emit:
    test    ecx, ecx
    jz      .emitted
    LINE_PUT '\'
    dec     ecx
    jmp     .emit
.emitted:
    mov     al, [rsi]
    test    al, al
    jz      .close_quote
    LINE_PUT al
    inc     rsi
    jmp     .character
.close_quote:
    LINE_PUT '"'
    add     r13, 8
    jmp     .argument
.line_done:
    mov     byte [rdi], 0

    ; UTF-8 -> UTF-16 for the command line and the path
    mov     r14, [rsp + SP_MEM]
    mov     ecx, CP_UTF8
    xor     edx, edx
    mov     r8, r14
    mov     r9, -1
    lea     rax, [r14 + SP_WIDE_LINE]
    mov     [rsp + 32], rax
    mov     qword [rsp + 40], SPAWN_LINE_MAX
    call    [MultiByteToWideChar]
    test    eax, eax
    jz      .bad_text
    mov     ecx, CP_UTF8
    xor     edx, edx
    mov     r8, [rsp + SP_PATH]
    mov     r9, -1
    lea     rax, [r14 + SP_WIDE_PATH]
    mov     [rsp + 32], rax
    mov     qword [rsp + 40], PATH_CHARS
    call    [MultiByteToWideChar]
    test    eax, eax
    jz      .bad_text

    mov     r13, [rsp + SP_ENV_PTR]
    test    r13, r13
    jz      .environment_done
    mov     qword [rsp + SP_ENV_REMAIN], SP_ENV_CAPACITY
    mov     rax, [rsp + SP_MEM]
    lea     rax, [rax + SP_ENV_BLOCK]
    mov     [rsp + SP_ENV_CURSOR], rax
.environment_loop:
    mov     rsi, [r13]
    test    rsi, rsi
    jz      .environment_done
    mov     ecx, CP_UTF8
    xor     edx, edx
    mov     r8, rsi
    mov     r9, -1
    mov     rax, [rsp + SP_ENV_CURSOR]
    mov     [rsp + 32], rax
    mov     rax, [rsp + SP_ENV_REMAIN]
    mov     [rsp + 40], rax
    call    [MultiByteToWideChar]
    test    eax, eax
    jz      .bad_text
    mov     edx, eax
    shl     rdx, 1
    add     [rsp + SP_ENV_CURSOR], rdx
    sub     [rsp + SP_ENV_REMAIN], rax
    add     r13, 8
    jmp     .environment_loop
.environment_done:

    lea     rdi, [rsp + SP_INFO]            ; zero PROCESS_INFORMATION + STARTUPINFOW
    xor     eax, eax
    mov     ecx, (24 + 104) / 8
    rep     stosq
    mov     dword [rsp + SP_STARTUP], 104
    lea     rcx, [r14 + SP_WIDE_PATH]
    lea     rdx, [r14 + SP_WIDE_LINE]
    xor     r8d, r8d
    xor     r9d, r9d
    mov     qword [rsp + 32], 1             ; inherit handles
    mov     qword [rsp + 40], 0             ; flags
    mov     qword [rsp + 48], 0             ; environment
    mov     rax, [rsp + SP_ENV_PTR]
    test    rax, rax
    jz      .inherit_environment
    mov     rax, [rsp + SP_MEM]
    lea     rax, [rax + SP_ENV_BLOCK]
    mov     [rsp + 48], rax
    mov     qword [rsp + 40], CREATE_UNICODE_ENVIRONMENT
.inherit_environment:
    mov     qword [rsp + 56], 0             ; directory
    lea     rax, [rsp + SP_STARTUP]
    mov     [rsp + 64], rax
    lea     rax, [rsp + SP_INFO]
    mov     [rsp + 72], rax
    call    [CreateProcessW]
    test    eax, eax
    jz      .create_failed
    mov     rcx, [rsp + SP_INFO + 8]        ; thread handle: not needed
    call    [CloseHandle]
    mov     rax, [rsp + SP_INFO]
    mov     [r12 + 8], rax                  ; process handle
    mov     eax, dword [rsp + SP_INFO + 16] ; pid
    mov     [r12], rax
    mov     r13, rax
    jmp     .release

.too_long:
    mov     r13, -7                         ; -E2BIG
    jmp     .abort
.bad_text:
    mov     r13, -22
    jmp     .abort
.create_failed:
    call    [GetLastError]
    call    win_errno
    mov     r13, rax
.abort:
    mov     r12, [rsp + SP_SLOT]
    mov     qword [r12], 0
.release:
    mov     rcx, [rsp + SP_MEM]
    xor     edx, edx
    mov     r8d, MEM_RELEASE
    call    [VirtualFree]
    mov     rax, r13
    jmp     .leave
.no_memory:
    mov     qword [r12], 0
    mov     rax, -12
.leave:
    WIN_LEAVE

; Reads SYS_A1 (pid) and SYS_A2 (flags) of the axp_sys frame.
win_wait:
    mov     rax, [rsp + 8 + SYS_A1]
    mov     rdx, [rsp + 8 + SYS_A2]
    WIN_ENTER 16
    mov     r13, rdx
    lea     r12, [spawn_table]
    mov     ecx, SPAWN_SLOTS
    test    rax, rax
    jle     .no_child
.find:
    cmp     [r12], rax
    je      .found
    add     r12, 16
    dec     ecx
    jnz     .find
.no_child:
    mov     rax, -10                        ; -ECHILD
    jmp     .leave
.found:
    mov     r14, rax                        ; claim: only one waiter owns the handle
    mov     rdx, -1
    lock cmpxchg [r12], rdx
    jne     .no_child
    mov     rcx, [r12 + 8]
    mov     edx, -1                         ; INFINITE
    xor     eax, eax
    test    r13, 1                          ; no hang
    cmovnz  edx, eax
    call    [WaitForSingleObject]
    cmp     eax, 258                        ; WAIT_TIMEOUT
    je      .running
    test    eax, eax
    jnz     .failed
    mov     rcx, [r12 + 8]
    lea     rdx, [rsp + WIN_LOCALS]
    call    [GetExitCodeProcess]
    test    eax, eax
    jz      .failed
    mov     rcx, [r12 + 8]
    call    [CloseHandle]
    mov     qword [r12], 0
    movzx   eax, byte [rsp + WIN_LOCALS]
    jmp     .leave
.running:
    mov     [r12], r14
    mov     rax, -11
    jmp     .leave
.failed:
    mov     [r12], r14
    call    [GetLastError]
    call    win_errno
.leave:
    WIN_LEAVE
