; Standalone Linux runner: the bytecode image and the AXP VM are in this ELF.
format ELF64

SYS_READ      = 0
SYS_WRITE     = 1
SYS_CLOSE     = 3
SYS_LSEEK     = 8
SYS_MMAP      = 9
SYS_OPENAT    = 257
SYS_EXIT      = 60
AT_FDCWD      = -100
SEEK_SET      = 0
SEEK_END      = 2
PROT_READ     = 1
PROT_WRITE    = 2
MAP_PRIVATE   = 2
MAP_ANONYMOUS = 0x20

extrn axp_vm_run_ex

section '.text' executable align 16
public _start
_start:
    cld
    mov     r15, rsp

    mov     eax, SYS_OPENAT
    mov     rdi, AT_FDCWD
    lea     rsi, [self_path]
    xor     edx, edx
    xor     r10d, r10d
    syscall
    test    rax, rax
    js      .noinput
    mov     r12, rax

    mov     eax, SYS_LSEEK
    mov     rdi, r12
    xor     esi, esi
    mov     edx, SEEK_END
    syscall
    test    rax, rax
    jle     .bad_payload
    cmp     rax, 16
    jbe     .bad_payload
    mov     r13, rax
    sub     r13, 16

    mov     eax, SYS_LSEEK
    mov     rdi, r12
    mov     rsi, r13
    mov     edx, SEEK_SET
    syscall
    test    rax, rax
    js      .bad_payload

    xor     ebp, ebp
.read_footer:
    mov     eax, SYS_READ
    mov     rdi, r12
    lea     rsi, [footer + rbp]
    mov     edx, 16
    sub     rdx, rbp
    syscall
    test    rax, rax
    jle     .bad_payload
    add     rbp, rax
    cmp     rbp, 16
    jb      .read_footer

    lea     rsi, [footer]
    lea     rdi, [footer_magic]
    mov     ecx, 8
    repe    cmpsb
    jne     .bad_payload
    mov     r14, qword [footer + 8]
    test    r14, r14
    jz      .bad_payload
    cmp     r14, r13
    jae     .bad_payload
    sub     r13, r14

    mov     eax, SYS_LSEEK
    mov     rdi, r12
    mov     rsi, r13
    mov     edx, SEEK_SET
    syscall
    test    rax, rax
    js      .bad_payload

    mov     eax, SYS_MMAP
    xor     edi, edi
    mov     rsi, r14
    mov     edx, PROT_READ or PROT_WRITE
    mov     r10d, MAP_PRIVATE or MAP_ANONYMOUS
    mov     r8, -1
    xor     r9d, r9d
    syscall
    cmp     rax, -4095
    jae     .noinput
    mov     rbx, rax

    xor     ebp, ebp
.read_program:
    cmp     rbp, r14
    jae     .program_loaded
    mov     eax, SYS_READ
    mov     rdi, r12
    lea     rsi, [rbx + rbp]
    mov     rdx, r14
    sub     rdx, rbp
    syscall
    test    rax, rax
    jle     .noinput
    add     rbp, rax
    jmp     .read_program

.program_loaded:
    mov     eax, SYS_CLOSE
    mov     rdi, r12
    syscall

    mov     r13, rbx
    mov     r12, [r15]
    lea     rax, [r12 + 2]
    shl     rax, 3
    add     rax, 63
    and     rax, -16
    sub     rsp, rax
    mov     rbx, rsp
    lea     rdi, [rbx + 48]
    lea     rsi, [embedded_argv0]
    mov     [rdi], rsi
    lea     rsi, [embedded_image]
    mov     [rdi + 8], rsi
    mov     rcx, 1
.copy_arguments:
    cmp     rcx, r12
    jae     .arguments_done
    mov     rax, [r15 + 8 + rcx * 8]
    lea     rdx, [rcx + 1]
    mov     [rdi + rdx * 8], rax
    inc     rcx
    jmp     .copy_arguments
.arguments_done:
    lea     rcx, [r12 + 1]
    mov     qword [rdi + rcx * 8], 0
    lea     rax, [r12 + 1]
    mov     [rbx], rax
    mov     qword [rbx + 8], 2
    lea     rax, [rbx + 48]
    mov     [rbx + 16], rax
    mov     qword [rbx + 24], 2

    mov     rdi, r13
    mov     rsi, r14
    mov     rdx, rbx
    mov     ecx, 2
    call    axp_vm_run_ex
    test    rax, rax
    js      .vm_error
    mov     rdi, rax
    jmp     .exit

.noinput:
    lea     rsi, [msg_noinput]
    mov     edx, msg_noinput_len
    mov     ebx, 66
    jmp     .die
.bad_payload:
    lea     rsi, [msg_payload]
    mov     edx, msg_payload_len
    mov     ebx, 65
    jmp     .die
.vm_error:
    lea     rsi, [msg_vm]
    mov     edx, msg_vm_len
    mov     ebx, 70
.die:
    mov     eax, SYS_WRITE
    mov     edi, 2
    syscall
    mov     edi, ebx
.exit:
    mov     eax, SYS_EXIT
    syscall
    ud2

section '.data' writeable
self_path       db '/proc/self/exe', 0
embedded_argv0  db 'axp-single', 0
embedded_image  db 'embedded.axbc', 0
footer_magic    db 'AXPEMB01'
msg_noinput     db 'axp-single: cannot read embedded bytecode', 10
msg_noinput_len = $ - msg_noinput
msg_payload     db 'axp-single: invalid embedded payload', 10
msg_payload_len = $ - msg_payload
msg_vm          db 'axp-single: invalid bytecode or VM error', 10
msg_vm_len      = $ - msg_vm

section '.bss' writeable align 16
footer          rb 16

section '.note.GNU-stack'
