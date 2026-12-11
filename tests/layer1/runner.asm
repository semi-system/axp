; =============================================================================
; axp-runner: mmap an .axbc file and hand it to libaxp.so
;   axp-runner <file.axbc>
;   Exit code: chosen by the bytecode; 64 = bad usage; 66 = cannot open file;
;             70 = rejected by the VM / VM error
; =============================================================================
format ELF64

include '../../spec/sys_ids.inc'

extrn axp_vm_run_ex
extrn axp_sys
if defined TESTHOST
    HOST_VALUES = 3
    extrn axp_uring_init
    extrn axp_uring_submit
    extrn axp_uring_wait
    extrn axp_uring_close
    extrn axp_code_alloc
    extrn axp_code_seal
    extrn axp_code_free
    extrn axp_arena_create
    extrn axp_arena_alloc
    extrn axp_arena_reset
    extrn axp_arena_destroy
    extrn axp_vm_run_at
    extrn axp_vm_run_func
    extrn ffi_sum8
    extrn ffi_sum10
    extrn ffi_mix
    extrn ffi_neg32
    extrn ffi_aligned
    PLATFORM = 0
else
    HOST_VALUES = 2
end if

O_RDONLY    = 0
AT_FDCWD    = -100
SEEK_END    = 2
PROT_READ   = 1
MAP_PRIVATE = 2
SYS_LSEEK   = 8             ; only the runner needs this, not part of AXP_SYS_*

section '.text' executable align 16

public _start
_start:
    cmp     qword [rsp], 2                  ; argc
    jb      .usage

    mov     edi, AXP_SYS_OPENAT
    mov     rsi, AT_FDCWD
    mov     rdx, [rsp + 16]                 ; argv[1]
    mov     ecx, O_RDONLY
    xor     r8d, r8d
    call    plt axp_sys
    test    rax, rax
    js      .noinput
    mov     r12, rax                        ; fd

    mov     eax, SYS_LSEEK
    mov     rdi, r12
    xor     esi, esi
    mov     edx, SEEK_END
    syscall
    test    rax, rax
    jle     .noinput                        ; error or empty file
    mov     r13, rax                        ; len

    sub     rsp, 16
    mov     qword [rsp], 0                  ; a6 = offset
    mov     edi, AXP_SYS_MMAP
    xor     esi, esi
    mov     rdx, r13
    mov     ecx, PROT_READ
    mov     r8d, MAP_PRIVATE
    mov     r9, r12
    call    plt axp_sys
    add     rsp, 16
    cmp     rax, -4095
    jae     .noinput

    mov     rdi, rax
    mov     rsi, r13
    mov     rcx, [rsp]                      ; argc
    lea     rdx, [rsp + 8]                  ; argv
    sub     rsp, 48                         ; three zvals
    mov     [rsp], rcx
    mov     qword [rsp + 8], 2              ; INT
    mov     [rsp + 16], rdx
    mov     qword [rsp + 24], 2
if defined TESTHOST
    lea     rax, [table]
    mov     [rsp + 32], rax
    mov     qword [rsp + 40], 2
end if
    mov     rdx, rsp
    mov     ecx, HOST_VALUES
    call    plt axp_vm_run_ex
    test    rax, rax
    js      .vmerr
    mov     rsi, rax
    jmp     .exit

.usage:
    lea     rdx, [msg_usage]
    mov     ecx, msg_usage_len
    mov     ebx, 64
    jmp     .die
.noinput:
    lea     rdx, [msg_noinput]
    mov     ecx, msg_noinput_len
    mov     ebx, 66
    jmp     .die
.vmerr:
    lea     rdx, [msg_vm]
    mov     ecx, msg_vm_len
    mov     ebx, 70
.die:                                       ; rdx = msg, ecx = len, ebx = code
    mov     edi, AXP_SYS_WRITE
    mov     esi, 2                          ; stderr
    call    plt axp_sys
    mov     esi, ebx
.exit:
    mov     edi, AXP_SYS_EXIT
    call    plt axp_sys

section '.data' writeable

msg_usage       db 'usage: axp-runner <file.axbc>', 10
msg_usage_len   = $ - msg_usage
msg_noinput     db 'axp-runner: cannot read input file', 10
msg_noinput_len = $ - msg_noinput
msg_vm          db 'axp-runner: invalid bytecode or VM error', 10
msg_vm_len      = $ - msg_vm

section '.note.GNU-stack'

if defined TESTHOST
section '.data' writeable align 8
table:
    dq axp_vm_run_ex, axp_sys, axp_uring_init, axp_uring_submit, axp_uring_wait
    dq axp_uring_close, axp_code_alloc, axp_code_seal, axp_code_free
    dq axp_arena_create, axp_arena_alloc, axp_arena_reset, axp_arena_destroy
    dq ffi_sum8, ffi_sum10, ffi_mix, ffi_neg32, ffi_aligned, PLATFORM, axp_vm_run_at, axp_vm_run_func
end if
