; =============================================================================
; axp-runner.exe: read an .axbc file and hand it to libaxp.dll
;   Exit code: chosen by the bytecode; 64 = bad usage; 66 = cannot read
;   file; 70 = rejected by the VM / VM error
; =============================================================================
format PE64 console
entry start

include '../../../runtime/arch/x86_64/pe.inc'

section '.text' code readable executable

start:
    sub     rsp, 72                         ; shadow space + 3 arguments, 16-byte aligned

    ; argv[1] from the command line: skip the program name (may be quoted)
    call    [GetCommandLineA]
    mov     rsi, rax
    mov     bl, ' '
    cmp     byte [rsi], '"'
    jne     .program
    inc     rsi
    mov     bl, '"'
.program:
    mov     al, [rsi]
    test    al, al
    jz      usage
    inc     rsi
    cmp     al, bl
    jne     .program
.spaces:
    cmp     byte [rsi], ' '
    jne     .argument
    inc     rsi
    jmp     .spaces
.argument:
    cmp     byte [rsi], 0
    je      usage
    mov     bl, ' '
    cmp     byte [rsi], '"'
    jne     .copy_start
    inc     rsi
    mov     bl, '"'
.copy_start:
    lea     rdi, [path]
    mov     ecx, 1023
.copy:
    mov     al, [rsi]
    test    al, al
    jz      .opened_name
    cmp     al, bl
    je      .opened_name
    mov     [rdi], al
    inc     rsi
    inc     rdi
    dec     ecx
    jnz     .copy
.opened_name:
    mov     byte [rdi], 0

    lea     rcx, [path]
    mov     edx, 0x80000000                 ; GENERIC_READ
    mov     r8d, 1                          ; FILE_SHARE_READ
    xor     r9d, r9d
    mov     qword [rsp + 32], 3             ; OPEN_EXISTING
    mov     qword [rsp + 40], 0x80
    mov     qword [rsp + 48], 0
    call    [CreateFileA]
    cmp     rax, -1
    je      noinput
    mov     r12, rax

    mov     rcx, r12
    lea     rdx, [size]
    call    [GetFileSizeEx]
    test    eax, eax
    jz      noinput
    mov     r13, [size]
    test    r13, r13
    jz      noinput

    xor     ecx, ecx                        ; page aligned, which satisfies the 8-byte requirement
    mov     rdx, r13
    mov     r8d, 0x3000
    mov     r9d, 4
    call    [VirtualAlloc]
    test    rax, rax
    jz      noinput
    mov     r14, rax

    mov     rcx, r12
    mov     rdx, r14
    mov     r8, r13
    lea     r9, [size]
    mov     qword [rsp + 32], 0
    call    [ReadFile]
    test    eax, eax
    jz      noinput

    ; the program gets argc = -1 and the command line as UTF-8
    call    [GetCommandLineW]
    mov     ecx, 65001                      ; CP_UTF8
    xor     edx, edx
    mov     r8, rax
    mov     r9, -1
    lea     rax, [command]
    mov     [rsp + 32], rax
    mov     qword [rsp + 40], COMMAND_MAX
    mov     qword [rsp + 48], 0
    mov     qword [rsp + 56], 0
    call    [WideCharToMultiByte]
    test    eax, eax
    jz      noinput
    mov     qword [values], -1
    mov     qword [values + 8], 2           ; INT
    lea     rax, [command]
    mov     [values + 16], rax
    mov     qword [values + 24], 2
    mov     rcx, r14
    mov     rdx, r13
    lea     r8, [values]
    mov     r9d, 2
    call    [axp_vm_run_ex]
    test    rax, rax
    js      vmerr
    mov     rcx, rax
    call    [ExitProcess]

usage:
    lea     rbx, [msg_usage]
    mov     esi, msg_usage_len
    mov     edi, 64
    jmp     die
noinput:
    lea     rbx, [msg_noinput]
    mov     esi, msg_noinput_len
    mov     edi, 66
    jmp     die
vmerr:
    lea     rbx, [msg_vm]
    mov     esi, msg_vm_len
    mov     edi, 70
die:
    mov     rcx, -12                        ; stderr
    call    [GetStdHandle]
    mov     rcx, rax
    mov     rdx, rbx
    mov     r8d, esi
    lea     r9, [size]
    mov     qword [rsp + 32], 0
    call    [WriteFile]
    mov     ecx, edi
    call    [ExitProcess]

COMMAND_MAX = 32768

section '.data' data readable writeable

msg_usage       db 'usage: axp-runner <file.axbc>', 10
msg_usage_len   = $ - msg_usage
msg_noinput     db 'axp-runner: cannot read input file', 10
msg_noinput_len = $ - msg_noinput
msg_vm          db 'axp-runner: invalid bytecode or VM error', 10
msg_vm_len      = $ - msg_vm
align 8
size            dq 0
values          rq 4
path            rb 1024
command         rb COMMAND_MAX

section '.idata' import data readable writeable

    PE_IMPORT_ENTRY kernel32_name, kernel32_table
    PE_IMPORT_ENTRY axp_name, axp_table
    dd 0, 0, 0, 0, 0
    PE_IMPORT_TABLE kernel32_table, GetCommandLineA, CreateFileA, GetFileSizeEx, \
        VirtualAlloc, ReadFile, WriteFile, GetStdHandle, ExitProcess, \
        GetCommandLineW, WideCharToMultiByte
    PE_IMPORT_TABLE axp_table, axp_vm_run_ex
kernel32_name   db 'KERNEL32.dll', 0
axp_name        db 'libaxp.dll', 0
