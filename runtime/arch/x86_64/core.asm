; =============================================================================
; libaxp.so: AXP Runtime Kernel (Tầng 1), Linux x86-64, không libc
; =============================================================================
format ELF64

include '../../../spec/abi_layout.inc'
include '../../../spec/isa.inc'
include '../../../spec/sys_ids.inc'
include 'hal_regs.inc'

VM_ROOT_ARENA = 1 shl 16

public axp_vm_run
public axp_vm_run_ex
public axp_sys
public axp_arena_create
public axp_arena_alloc
public axp_arena_reset
public axp_arena_destroy
public axp_fiber_switch
public axp_fiber_make
public __axp_ffi
public axp_code_alloc
public axp_code_seal
public axp_code_free
public axp_uring_init
public axp_uring_submit
public axp_uring_wait
public axp_uring_close

section '.text' executable align 16

include 'sys_linux.inc'
include 'mem_arena.inc'

; -----------------------------------------------------------------------------
; int64 axp_vm_run(const void* image, u64 len)
; int64 axp_vm_run_ex(const void* image, u64 len, zval* io, u64 n)
;   image phải căn 8 byte và còn sống trong suốt lúc chạy.
;   io[0..n) được chép vào R0.. trước khi chạy và chép ngược khi HALT
;   (cách host đưa con trỏ hàm FFI vào VM). n <= 256.
;   Trả >= 0: mã thoát từ OP_HALT. Trả < 0: AXP_ERR_*.
; -----------------------------------------------------------------------------
axp_vm_run:
    xor     edx, edx
    xor     ecx, ecx
axp_vm_run_ex.entry:
    push    rbx
    push    rbp
    push    r12
    push    r13
    push    r14
    push    r15

    mov     r12, rdi                        ; image
    mov     r13, rsi                        ; len
    xor     r15d, r15d                      ; chưa có arena
    mov     rax, AXP_ERR_FORMAT
    cmp     rcx, AXP_REG_COUNT
    ja      vm_leave

    push    rdx                             ; io
    push    rcx                             ; n
    call    axbc_verify                     ; rax = 0 hoặc AXP_ERR_*
    pop     r14                             ; n
    pop     rbp                             ; io
    test    rax, rax
    jnz     vm_leave

    ; arena gốc: ctx + constant pool
    mov     edi, dword [r12 + AXBC_H_CONST_COUNT]
    shl     rdi, ZVAL_SHIFT
    add     rdi, VM_ROOT_ARENA
    call    axp_arena_create
    test    rax, rax
    jz      vm_err_nomem
    mov     VM_ARENA, rax

    mov     rdi, VM_ARENA                   ; trang mới: ctx toàn 0
    mov     esi, CTX_SIZE
    call    axp_arena_alloc
    mov     VM_CTX, rax
    mov     [VM_CTX + CTX_IO], rbp
    mov     [VM_CTX + CTX_IO_COUNT], r14

    mov     ebp, dword [r12 + AXBC_H_CONST_COUNT]
    mov     rdi, VM_ARENA
    mov     rsi, rbp
    shl     rsi, ZVAL_SHIFT
    call    axp_arena_alloc
    mov     [VM_CTX + CTX_CONSTS], rax

    ; Chép constant pool, đổi offset chuỗi thành con trỏ thật
    mov     rdi, rax                        ; đích
    mov     esi, dword [r12 + AXBC_H_CONST_OFF]
    add     rsi, r12                        ; nguồn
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

    mov     edi, MAIN_FRAMES                ; mmap lười: chỉ tốn trang đã chạm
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
    shl     rcx, 1                          ; số qword
    rep     movsq

    mov     VM_IP, r12
    mov     eax, dword [r12 + AXBC_H_CODE_OFF]
    add     VM_IP, rax
    lea     VM_JT, [vm_jump_table]
    DISPATCH

; HALT: rax = mã thoát. Chép thanh ghi về cho host rồi dọn.
vm_finish:
    mov     rdi, [VM_CTX + CTX_IO]
    mov     rsi, VM_REGS
    mov     rcx, [VM_CTX + CTX_IO_COUNT]
    shl     rcx, 1
    rep     movsq

; Lối ra chung: rax = giá trị trả về. Hủy mọi arena VM sở hữu.
vm_leave:
    test    VM_ARENA, VM_ARENA
    jz      .restore
    mov     r13, rax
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
.restore:
    pop     r15
    pop     r14
    pop     r13
    pop     r12
    pop     rbp
    pop     rbx
    ret

axp_vm_run_ex:
    jmp     axp_vm_run_ex.entry

include 'verify.inc'
include 'ops_math.inc'
include 'ops_ctrl.inc'
include 'ops_mem.inc'
include 'fiber.inc'
include 'ffi.inc'
include 'codecache.inc'
include 'uring.inc'
include 'vm_loop.inc'

section '.note.GNU-stack'
