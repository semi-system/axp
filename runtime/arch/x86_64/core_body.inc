VM_ROOT_ARENA = 1 shl 16



if AXP_OS = AXP_OS_LINUX
    include 'sys_linux.inc'
else if AXP_OS = AXP_OS_WINDOWS
    include 'sys_win64.inc'
else
    include 'sys_macos.inc'
end if
include 'mem_arena.inc'
include 'thread_common.inc'
if AXP_OS = AXP_OS_LINUX
    include 'thread_linux.inc'
else if AXP_OS = AXP_OS_WINDOWS
    include 'thread_windows.inc'
else
    include 'thread_macos.inc'
end if

; -----------------------------------------------------------------------------
; int64 axp_vm_run(const void* image, u64 len)
; int64 axp_vm_run_ex(const void* image, u64 len, zval* io, u64 n)
; int64 axp_vm_run_func(image, len, args, n, entry, result)
;   image must be 8-byte aligned and stay alive for the whole run.
;   io[0..n) is copied into R0.. before running and copied back on HALT
;   (this is how a host hands FFI function pointers to the VM). n <= 256.
;   run_func accepts and returns only NULL/BOOL/INT/FLOAT zvals.
;   Returns >= 0: exit code from OP_HALT. Returns < 0: AXP_ERR_*.
; -----------------------------------------------------------------------------
axp_vm_run:
    xor     edx, edx
    xor     ecx, ecx
    xor     r8d, r8d
    xor     r9d, r9d
axp_vm_run_ex.entry:
    push    r9                              ; optional function result
    push    r8                              ; optional code entry
    push    rbx
    push    rbp
    push    r12
    push    r13
    push    r14
    push    r15

    mov     r12, rdi                        ; image
    mov     r13, rsi                        ; len
    xor     r15d, r15d                      ; no arena yet
    mov     rax, [rsp + 56]
    test    rax, rax
    jz      .result_cleared
    mov     qword [rax], 0
    mov     qword [rax + 8], 0
.result_cleared:
    mov     rax, AXP_ERR_FORMAT
    cmp     rcx, AXP_REG_COUNT
    ja      vm_leave

    push    rdx                             ; io
    push    rcx                             ; n
    call    axbc_verify                     ; rax = 0 or AXP_ERR_*
    pop     r14                             ; n
    pop     rbp                             ; io
    test    rax, rax
    jnz     vm_leave

    ; root arena: ctx + constant pool
    mov     edi, dword [r12 + AXBC_H_CONST_COUNT]
    shl     rdi, ZVAL_SHIFT
    add     rdi, VM_ROOT_ARENA + AXP_GLOBAL_COUNT * ZVAL_SIZE
    call    axp_arena_create
    test    rax, rax
    jz      vm_err_nomem
    mov     VM_ARENA, rax

    mov     rdi, VM_ARENA                   ; fresh pages: ctx is all zero
    mov     esi, CTX_SIZE
    call    axp_arena_alloc
    mov     VM_CTX, rax
    mov     [VM_CTX + CTX_IO], rbp
    mov     [VM_CTX + CTX_IO_COUNT], r14
    mov     [VM_CTX + CTX_IMAGE], r12
    mov     [VM_CTX + CTX_IMAGE_LEN], r13
    mov     rax, [rsp + 48]                 ; saved optional entry
    mov     [VM_CTX + CTX_ENTRY], rax
    mov     rax, [rsp + 56]                 ; optional function result
    mov     [VM_CTX + CTX_RESULT], rax

    mov     rdi, VM_ARENA                   ; fresh pages: all null
    mov     esi, AXP_GLOBAL_COUNT * ZVAL_SIZE
    call    axp_arena_alloc
    mov     [VM_CTX + CTX_GLOBALS], rax

    mov     ebp, dword [r12 + AXBC_H_CONST_COUNT]
    mov     rdi, VM_ARENA
    mov     rsi, rbp
    shl     rsi, ZVAL_SHIFT
    call    axp_arena_alloc
    mov     [VM_CTX + CTX_CONSTS], rax

    ; Copy the constant pool, turning string offsets into real pointers
    mov     rdi, rax                        ; destination
    mov     esi, dword [r12 + AXBC_H_CONST_OFF]
    add     rsi, r12                        ; source
    mov     edx, dword [r12 + AXBC_H_DATA_OFF]
    add     rdx, r12                        ; data base
.const_loop:
    test    ebp, ebp
    jz      .consts_done
    movups  xmm0, [rsi]
    movups  [rdi], xmm0
    cmp     dword [rdi + ZVAL_TYPE], AXP_T_STR
    jne     .const_next
    add     [rdi + ZVAL_PAYLOAD], rdx
.const_next:
    add     rsi, ZVAL_SIZE
    add     rdi, ZVAL_SIZE
    dec     ebp
    jmp     .const_loop
.consts_done:

    mov     edi, MAIN_FRAMES                ; lazy mmap: only touched pages cost memory
    mov     esi, MAIN_REGS
    call    vm_fiber_new
    test    rax, rax
    jz      vm_err_nomem
    mov     [VM_CTX + CTX_MAIN], rax
    mov     [VM_CTX + CTX_CUR], rax
    mov     VM_REGS, [rax + FIB_REGS]
    mov     VM_FP, [rax + FIB_FP]

    mov     rsi, [VM_CTX + CTX_IO]
    mov     rdi, VM_REGS
    mov     rcx, [VM_CTX + CTX_IO_COUNT]
    shl     rcx, 1                          ; number of qwords
    rep     movsq

    cmp     qword [VM_CTX + CTX_RESULT], 0
    je      .args_valid
    mov     rsi, VM_REGS
    mov     rcx, [VM_CTX + CTX_IO_COUNT]
.validate_args:
    test    rcx, rcx
    jz      .args_valid
    cmp     dword [rsi + ZVAL_TYPE], AXP_T_FLOAT
    ja      vm_err_type
    add     rsi, ZVAL_SIZE
    dec     rcx
    jmp     .validate_args
.args_valid:

    mov     VM_IP, r12
    mov     eax, dword [r12 + AXBC_H_CODE_OFF]
    add     VM_IP, rax
    mov     rdx, [VM_CTX + CTX_ENTRY]
    test    rdx, rdx
    jz      .main_entry
    mov     eax, dword [r12 + AXBC_H_CODE_OFF]
    lea     rcx, [r12 + rax]
    cmp     rdx, rcx
    jb      vm_err_format
    mov     eax, dword [r12 + AXBC_H_CODE_COUNT]
    shl     rax, 3
    add     rax, rcx
    cmp     rdx, rax
    jae     vm_err_format
    mov     rax, rdx
    sub     rax, rcx
    test    al, AXP_INS_SIZE - 1
    jnz     vm_err_format
    mov     VM_IP, rdx
.main_entry:
    lea     VM_JT, [vm_jump_table]
    DISPATCH

; HALT: rax = exit code. Copy registers back to the host, then clean up.
vm_finish:
    mov     rdi, [VM_CTX + CTX_IO]
    mov     rsi, VM_REGS
    mov     rcx, [VM_CTX + CTX_IO_COUNT]
    shl     rcx, 1
    rep     movsq
    mov     r10, [VM_CTX + CTX_RESULT]
    test    r10, r10
    jz      .return_copied
    movups  xmm0, [VM_CTX + CTX_RETURN_VALUE]
    movups  [r10], xmm0
.return_copied:

; Common exit: rax = return value. Destroys every arena the VM owns.
vm_leave:
    test    VM_ARENA, VM_ARENA
    jz      .restore
    mov     r13, rax
    mov     rdi, VM_CTX
    call    axp_thread_join_all
    test    rax, rax
    js      .thread_join_failed
.free_owned:
    mov     rdi, [VM_CTX + CTX_ARENAS]
    test    rdi, rdi
    jz      .free_root
    call    vm_arena_free
    jmp     .free_owned
.free_root:
    mov     rdi, VM_ARENA
    call    axp_arena_destroy
    mov     rax, r13
    jmp     .restore
.thread_join_failed:
    mov     rax, AXP_ERR_THREAD
.restore:
    pop     r15
    pop     r14
    pop     r13
    pop     r12
    pop     rbp
    pop     rbx
    add     rsp, 16                         ; saved optional result and entry
    ret

axp_vm_run_ex:
    xor     r8d, r8d
    xor     r9d, r9d
    jmp     axp_vm_run_ex.entry

; int64 axp_vm_run_at(image, len, io, n, entry)
; `entry` must be an aligned instruction inside the image code section.
axp_vm_run_at:
    xor     r9d, r9d
    jmp     axp_vm_run_ex.entry

; int64 axp_vm_run_func(image, len, args, n, entry, result)
; `result` receives the complete zval returned by OP_RET at the root entry.
axp_vm_run_func:
    test    r9, r9
    jnz     axp_vm_run_ex.entry
    mov     rax, AXP_ERR_FORMAT
    ret

vm_err_format:
    mov     rax, AXP_ERR_FORMAT
    jmp     vm_leave

include 'verify.inc'
include 'ops_math.inc'
include 'ops_ctrl.inc'
include 'ops_mem.inc'
include 'fiber.inc'
if AXP_OS = AXP_OS_WINDOWS
    include 'fiber_win64.inc'
else
    include 'fiber_sysv.inc'
end if
include 'ffi.inc'
if AXP_OS = AXP_OS_WINDOWS
    include 'ffi_win64.inc'
else
    include 'ffi_sysv.inc'
end if
include 'codecache.inc'
if AXP_OS = AXP_OS_LINUX
    include 'uring.inc'
else if AXP_OS = AXP_OS_WINDOWS
    include 'io_iocp.inc'
else
    include 'io_kqueue.inc'
end if
include 'vm_loop.inc'

