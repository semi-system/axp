; =============================================================================
; libaxp.so: AXP Runtime Kernel (Tầng 1), Linux x86-64, không libc
; =============================================================================
format ELF64

include '../../../spec/abi_layout.inc'
include '../../../spec/isa.inc'
include '../../../spec/sys_ids.inc'
include 'hal_regs.inc'

VM_ARENA_DEFAULT = 1 shl 20

public axp_vm_run
public axp_sys
public axp_arena_create
public axp_arena_alloc
public axp_arena_reset
public axp_arena_destroy

section '.text' executable align 16

include 'sys_linux.inc'
include 'mem_arena.inc'

; -----------------------------------------------------------------------------
; int64 axp_vm_run(const void* image, u64 len)
;   image phải căn 8 byte và còn sống trong suốt lúc chạy.
;   Trả >= 0: mã thoát từ OP_HALT. Trả < 0: AXP_ERR_*.
; -----------------------------------------------------------------------------
axp_vm_run:
    push    rbx
    push    rbp
    push    r12
    push    r13
    push    r14
    push    r15

    mov     r12, rdi                        ; image
    mov     r13, rsi                        ; len
    xor     r15d, r15d                      ; chưa có arena

    call    axbc_verify                     ; rax = 0 hoặc AXP_ERR_*
    test    rax, rax
    jnz     vm_leave

    ; arena = mặc định + chỗ cho constant pool
    mov     edi, dword [r12 + AXBC_H_CONST_COUNT]
    shl     rdi, ZVAL_SHIFT
    add     rdi, VM_ARENA_DEFAULT
    call    axp_arena_create
    test    rax, rax
    jz      .nomem
    mov     VM_ARENA, rax

    mov     rdi, VM_ARENA
    mov     esi, CTX_SIZE
    call    axp_arena_alloc
    mov     VM_CTX, rax

    mov     rdi, VM_ARENA                   ; mmap trả trang 0 -> mọi reg = NULL
    mov     esi, AXP_REG_COUNT * ZVAL_SIZE
    call    axp_arena_alloc
    mov     VM_REGS, rax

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

    mov     eax, dword [r12 + AXBC_H_CODE_OFF]
    add     rax, r12
    mov     [VM_CTX + CTX_CODE], rax
    mov     VM_IP, rax
    lea     VM_JT, [vm_jump_table]
    xor     ebp, ebp
    DISPATCH

.nomem:
    mov     rax, AXP_ERR_NOMEM
    ; rơi xuống vm_leave

; Lối ra chung: rax = giá trị trả về. Hủy arena nếu có.
vm_leave:
    test    VM_ARENA, VM_ARENA
    jz      .restore
    mov     rbx, rax
    mov     rdi, VM_ARENA
    call    axp_arena_destroy
    mov     rax, rbx
.restore:
    pop     r15
    pop     r14
    pop     r13
    pop     r12
    pop     rbp
    pop     rbx
    ret

; -----------------------------------------------------------------------------
; Verifier: vào r12 = image, r13 = len. Ra rax = 0 / AXP_ERR_*.
; Phá rcx, rdx, rsi, rdi, r8, r9. Mọi phép cộng biên làm trên 64 bit.
; -----------------------------------------------------------------------------
axbc_verify:
    cmp     r13, AXBC_HEADER_SIZE
    jb      .format
    test    r12, 7
    jnz     .format
    cmp     dword [r12 + AXBC_H_MAGIC], AXBC_MAGIC
    jne     .format
    cmp     word [r12 + AXBC_H_VERSION], AXBC_VERSION
    jne     .format

    ; constant pool
    mov     eax, dword [r12 + AXBC_H_CONST_OFF]
    test    eax, 7
    jnz     .format
    mov     edx, dword [r12 + AXBC_H_CONST_COUNT]
    shl     rdx, ZVAL_SHIFT
    add     rdx, rax
    cmp     rdx, r13
    ja      .format
    ; code
    mov     eax, dword [r12 + AXBC_H_CODE_OFF]
    test    eax, 7
    jnz     .format
    mov     edx, dword [r12 + AXBC_H_CODE_COUNT]
    test    edx, edx
    jz      .format
    lea     rdx, [rax + rdx*8]
    cmp     rdx, r13
    ja      .format
    ; data
    mov     eax, dword [r12 + AXBC_H_DATA_OFF]
    mov     edx, dword [r12 + AXBC_H_DATA_SIZE]
    add     rdx, rax
    cmp     rdx, r13
    ja      .format

    ; hằng: chỉ cho NULL/BOOL/INT/FLOAT/STR (file không được nhét con trỏ)
    mov     esi, dword [r12 + AXBC_H_CONST_OFF]
    add     rsi, r12
    mov     ecx, dword [r12 + AXBC_H_CONST_COUNT]
    mov     edi, dword [r12 + AXBC_H_DATA_SIZE]
.const_loop:
    test    ecx, ecx
    jz      .consts_ok
    mov     eax, dword [rsi + ZVAL_TYPE]
    cmp     eax, AXP_T_STR
    ja      .bad
    jne     .const_next
    mov     rax, [rsi + ZVAL_PAYLOAD]       ; offset
    cmp     rax, rdi
    ja      .bad
    mov     rdx, rdi
    sub     rdx, rax                        ; số byte còn lại
    mov     eax, dword [rsi + ZVAL_AUX]
    cmp     rax, rdx
    ja      .bad
.const_next:
    add     rsi, ZVAL_SIZE
    dec     ecx
    jmp     .const_loop

.consts_ok:
    mov     esi, dword [r12 + AXBC_H_CODE_OFF]
    add     rsi, r12
    mov     ecx, dword [r12 + AXBC_H_CODE_COUNT]
    mov     r8d, dword [r12 + AXBC_H_CONST_COUNT]
.code_loop:
    movzx   eax, byte [rsi]
    cmp     eax, AXP_OP_COUNT
    jae     .bad
    cmp     eax, OP_LOADK
    jne     .not_loadk
    cmp     dword [rsi + 4], r8d
    jae     .bad
.not_loadk:
    cmp     eax, OP_SYSCALL
    jne     .code_next
    cmp     dword [rsi + 4], AXP_SYS_COUNT
    jae     .bad
    movzx   edx, byte [rsi + 3]             ; C
    cmp     edx, AXP_SYS_MAX_ARGS
    ja      .bad
    movzx   r9d, byte [rsi + 2]             ; B
    add     edx, r9d
    cmp     edx, AXP_REG_COUNT
    ja      .bad
.code_next:
    add     rsi, AXP_INS_SIZE
    dec     ecx
    jnz     .code_loop

    ; lệnh cuối phải kết thúc luồng, để IP không chạy ra ngoài
    movzx   eax, byte [rsi - AXP_INS_SIZE]
    cmp     eax, OP_HALT
    je      .ok
    cmp     eax, OP_JMP                     ; M2 phải verify đích nhảy
    je      .ok
    cmp     eax, OP_RET
    jne     .bad
.ok:
    xor     eax, eax
    ret
.format:
    mov     rax, AXP_ERR_FORMAT
    ret
.bad:
    mov     rax, AXP_ERR_VERIFY
    ret

include 'vm_loop.inc'

section '.note.GNU-stack'
