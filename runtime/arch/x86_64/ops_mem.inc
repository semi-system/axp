; =============================================================================
; Arena opcodes and raw memory access
; =============================================================================

align 16
op_arena_new:
    OPERAND eax, 2
    mov     rdi, [VM_REGS + rax]
    call    vm_arena_new
    OPERAND edx, 1
    mov     [VM_REGS + rdx], rax
    mov     ecx, AXP_T_ARENA
    test    rax, rax
    jnz     .tag
    xor     ecx, ecx                        ; AXP_T_NULL
.tag:
    mov     [VM_REGS + rdx + ZVAL_TYPE], rcx
    NEXT

align 16
op_arena_alloc:
    OPERANDS3
    cmp     dword [VM_REGS + r8 + ZVAL_TYPE], AXP_T_ARENA
    jne     vm_err_type
    mov     rdi, [VM_REGS + r8]
    mov     rsi, [VM_REGS + r9]
    call    axp_arena_alloc
    OPERAND edx, 1
    mov     [VM_REGS + rdx], rax
    mov     ecx, AXP_T_PTR
    test    rax, rax
    jnz     .tag
    xor     ecx, ecx
.tag:
    mov     [VM_REGS + rdx + ZVAL_TYPE], rcx
    NEXT

align 16
op_arena_reset:
    OPERAND eax, 1
    cmp     dword [VM_REGS + rax + ZVAL_TYPE], AXP_T_ARENA
    jne     vm_err_type
    mov     rdi, [VM_REGS + rax]
    cmp     byte [VM_IP + 2], 0
    jne     .destroy
    call    axp_arena_reset
    NEXT
.destroy:
    mov     qword [VM_REGS + rax], 0
    mov     qword [VM_REGS + rax + ZVAL_TYPE], AXP_T_NULL
    call    vm_arena_free
    NEXT

align 16
op_mem_load:
    OPERAND eax, 1
    OPERAND edx, 2
    mov     rdx, [VM_REGS + rdx]
    movsxd  rsi, dword [VM_IP + 4]
    add     rdx, rsi                        ; address
    movzx   ecx, byte [VM_IP + 3]           ; width
    mov     edi, AXP_T_INT
    cmp     ecx, AXP_W64
    je      .w64
    cmp     ecx, AXP_W32
    je      .w32
    cmp     ecx, AXP_W8
    je      .w8
    cmp     ecx, AXP_W16
    je      .w16
    cmp     ecx, AXP_WF64
    je      .f64
    movups  xmm0, [rdx]                     ; AXP_WZVAL
    movups  [VM_REGS + rax], xmm0
    NEXT
.w8:
    movzx   esi, byte [rdx]
    jmp     .store
.w16:
    movzx   esi, word [rdx]
    jmp     .store
.w32:
    mov     esi, dword [rdx]
    jmp     .store
.f64:
    mov     edi, AXP_T_FLOAT
.w64:
    mov     rsi, [rdx]
.store:
    mov     [VM_REGS + rax], rsi
    mov     [VM_REGS + rax + ZVAL_TYPE], rdi
    NEXT

align 16
op_mem_store:
    OPERAND eax, 1
    OPERAND edx, 2
    mov     rax, [VM_REGS + rax]
    movsxd  rsi, dword [VM_IP + 4]
    add     rax, rsi                        ; address
    movzx   ecx, byte [VM_IP + 3]
    mov     rsi, [VM_REGS + rdx]
    cmp     ecx, AXP_W64
    je      .w64
    cmp     ecx, AXP_W32
    je      .w32
    cmp     ecx, AXP_W8
    je      .w8
    cmp     ecx, AXP_W16
    je      .w16
    movups  xmm0, [VM_REGS + rdx]           ; AXP_WZVAL
    movups  [rax], xmm0
    NEXT
.w8:
    mov     [rax], sil
    NEXT
.w16:
    mov     [rax], si
    NEXT
.w32:
    mov     [rax], esi
    NEXT
.w64:
    mov     [rax], rsi
    NEXT

; reg = R[operand].payload + imm32, trapping if not 8-byte aligned
macro ATOMIC_ADDRESS reg, pos
{
    OPERAND ecx, pos
    mov     reg, [VM_REGS + rcx]
    movsxd  rcx, dword [VM_IP + 4]
    add     reg, rcx
    test    reg, 7
    jnz     vm_err_align
}

align 16
op_atomic_load:
    ATOMIC_ADDRESS rdx, 2
    OPERAND eax, 1
    mov     rdx, [rdx]                      ; x86 loads are already acquire
    mov     [VM_REGS + rax], rdx
    mov     qword [VM_REGS + rax + ZVAL_TYPE], AXP_T_INT
    NEXT

align 16
op_atomic_store:
    ATOMIC_ADDRESS rdx, 1
    OPERAND eax, 2
    mov     rax, [VM_REGS + rax]
    xchg    [rdx], rax                      ; locked: sequentially consistent
    NEXT

align 16
op_atomic_cas:
    ATOMIC_ADDRESS rdx, 2
    OPERAND ecx, 3
    mov     rcx, [VM_REGS + rcx]            ; new value
    OPERAND r8d, 1
    mov     rax, [VM_REGS + r8]             ; expected
    lock cmpxchg [rdx], rcx
    mov     [VM_REGS + r8], rax             ; old value
    mov     qword [VM_REGS + r8 + ZVAL_TYPE], AXP_T_INT
    NEXT

align 16
op_tag:
    OPERAND eax, 1
    OPERAND edx, 2
    movzx   ecx, byte [VM_IP + 3]           ; 0 = type, 1 = aux
    add     rdx, VM_REGS
    mov     edx, dword [rdx + rcx*4 + ZVAL_TYPE]
    mov     [VM_REGS + rax], rdx
    mov     qword [VM_REGS + rax + ZVAL_TYPE], AXP_T_INT
    NEXT

align 16
op_global:
    mov     edx, dword [VM_IP + 4]
    shl     rdx, ZVAL_SHIFT
    add     rdx, [VM_CTX + CTX_GLOBALS]
    cmp     byte [VM_IP + 3], 0
    jne     .set
    OPERAND eax, 1
    movups  xmm0, [rdx]
    movups  [VM_REGS + rax], xmm0
    NEXT
.set:
    OPERAND eax, 2
    movups  xmm0, [VM_REGS + rax]
    movups  [rdx], xmm0
    NEXT
