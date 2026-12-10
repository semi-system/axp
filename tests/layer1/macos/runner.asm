; =============================================================================
; axp-runner (macOS x86-64): read an .axbc file and hand it to libaxp.dylib
;   Exit code: 64 = bad usage; 66 = cannot read file; 70 = VM error
; =============================================================================
format ELF64                                ; converted to Mach-O by elf2macho.axp

extrn open
extrn read
extrn write
extrn lseek
extrn mmap
extrn _exit
extrn axp_vm_run_ex

section '.text' executable align 16

public main
main:                                       ; edi = argc, rsi = argv
    push    rbx
    push    r12
    push    r13
    push    r14
    push    r15
    movsxd  r14, edi                        ; argc
    mov     r15, rsi                        ; argv
    cmp     edi, 2
    jl      .usage

    mov     rdi, [rsi + 8]
    xor     esi, esi                        ; O_RDONLY
    xor     eax, eax                        ; open is variadic
    call    open
    test    eax, eax
    js      .noinput
    mov     ebx, eax

    mov     edi, ebx
    xor     esi, esi
    mov     edx, 2                          ; SEEK_END
    call    lseek
    test    rax, rax
    jle     .noinput
    mov     r12, rax                        ; len

    xor     edi, edi
    mov     rsi, r12
    mov     edx, 1                          ; PROT_READ
    mov     ecx, 2                          ; MAP_PRIVATE
    mov     r8d, ebx
    xor     r9d, r9d
    call    mmap
    cmp     rax, -1
    je      .noinput

    mov     rdi, rax
    mov     rsi, r12
    sub     rsp, 32                         ; two zvals
    mov     [rsp], r14
    mov     qword [rsp + 8], 2              ; INT
    mov     [rsp + 16], r15
    mov     qword [rsp + 24], 2
    mov     rdx, rsp
    mov     ecx, 2
    call    axp_vm_run_ex
    test    rax, rax
    js      .vmerr
    mov     edi, eax
    call    _exit

.usage:
    lea     r12, [msg_usage]
    mov     r13d, msg_usage_len
    mov     ebx, 64
    jmp     .die
.noinput:
    lea     r12, [msg_noinput]
    mov     r13d, msg_noinput_len
    mov     ebx, 66
    jmp     .die
.vmerr:
    lea     r12, [msg_vm]
    mov     r13d, msg_vm_len
    mov     ebx, 70
.die:
    mov     edi, 2
    mov     rsi, r12
    mov     rdx, r13
    call    write
    mov     edi, ebx
    call    _exit

section '.data' writeable align 16

msg_usage       db 'usage: axp-runner <file.axbc>', 10
msg_usage_len   = $ - msg_usage
msg_noinput     db 'axp-runner: cannot read input file', 10
msg_noinput_len = $ - msg_noinput
msg_vm          db 'axp-runner: invalid bytecode or VM error', 10
msg_vm_len      = $ - msg_vm
