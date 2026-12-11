; =============================================================================
; Verifier: rejects malformed bytecode before running it. NOT a sandbox: MEM_*,
; SYSCALL and FFI_CALL still give bytecode full control of the process.
;
; In: r12 = image, r13 = len. Out: rax = 0 / AXP_ERR_*.
; Clobbers rcx, rdx, rsi, rdi, r8..r11. All bounds arithmetic is 64-bit.
; =============================================================================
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

    ; constants: only NULL/BOOL/INT/FLOAT/STR (a file must not smuggle pointers)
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
    sub     rdx, rax                        ; remaining bytes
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
    mov     r8d, dword [r12 + AXBC_H_CONST_COUNT]
    mov     r10d, dword [r12 + AXBC_H_CODE_COUNT]
    xor     r11d, r11d                      ; instruction index
.code_loop:
    movzx   eax, byte [rsi]
    movzx   ecx, byte [rsi + 3]             ; C
    cmp     eax, AXP_OP_COUNT
    jae     .bad
    cmp     eax, OP_TAG
    je      .tag
    cmp     eax, OP_GLOBAL
    je      .global
    cmp     eax, OP_LOADK
    je      .loadk
    cmp     eax, OP_JMP
    je      .target
    cmp     eax, OP_JMP_IF_FALSE
    je      .target
    cmp     eax, OP_CALL
    je      .target
    cmp     eax, OP_MAKE_FUNC
    je      .target
    cmp     eax, OP_ARENA_RESET
    je      .reset
    cmp     eax, OP_MEM_LOAD
    je      .load
    cmp     eax, OP_MEM_STORE
    je      .store
    cmp     eax, OP_FIBER_SWITCH
    je      .fiber
    cmp     eax, OP_SYSCALL
    je      .syscall
    cmp     eax, OP_FFI_CALL
    je      .ffi
    cmp     eax, OP_THREAD_START
    je      .thread_start
    cmp     eax, OP_THREAD_JOIN
    je      .thread_join
    jmp     .next

.tag:
    cmp     ecx, 1
    ja      .bad
    jmp     .next
.global:
    cmp     ecx, 1
    ja      .bad
    cmp     dword [rsi + 4], AXP_GLOBAL_COUNT
    jae     .bad
    jmp     .next
.loadk:
    cmp     dword [rsi + 4], r8d
    jae     .bad
    jmp     .next
.fiber:
    cmp     ecx, AXP_FIBER_FREE
    ja      .bad
    cmp     ecx, AXP_FIBER_SPAWN
    jne     .next
.target:                                    ; 0 <= i + imm < count
    movsxd  rdx, dword [rsi + 4]
    add     rdx, r11
    cmp     rdx, r10                        ; unsigned compare: also catches negatives
    jae     .bad
    jmp     .next
.reset:
    cmp     byte [rsi + 2], 1
    ja      .bad
    jmp     .next
.load:
    cmp     ecx, AXP_WF64
    je      .next
.store:
    cmp     ecx, AXP_W8
    je      .next
    cmp     ecx, AXP_W16
    je      .next
    cmp     ecx, AXP_W32
    je      .next
    cmp     ecx, AXP_W64
    je      .next
    cmp     ecx, AXP_WZVAL
    je      .next
    jmp     .bad
.syscall:
    cmp     dword [rsi + 4], AXP_SYS_COUNT
    jae     .bad
    cmp     ecx, AXP_SYS_MAX_ARGS
    ja      .bad
    jmp     .arg_range
.ffi:
    cmp     dword [rsi + 4], AXP_FFI_RET_I32
    ja      .bad
    cmp     ecx, AXP_FFI_MAX_ARGS
    ja      .bad
.arg_range:                                 ; B + C <= 256
    movzx   edx, byte [rsi + 2]
    add     edx, ecx
    cmp     edx, AXP_REG_COUNT
    ja      .bad
    jmp     .next
.thread_start:
    movsxd  rdx, dword [rsi + 4]
    test    rdx, rdx
    js      .bad
    movzx   ecx, byte [rsi + 3]             ; C = first argument register
    add     rcx, rdx
    cmp     rcx, AXP_REG_COUNT
    ja      .bad
    jmp     .next
.thread_join:
    cmp     byte [rsi + 3], 0
    jne     .bad
    cmp     dword [rsi + 4], 0
    jne     .bad
.next:
    add     rsi, AXP_INS_SIZE
    inc     r11
    cmp     r11, r10
    jb      .code_loop

    ; the last instruction must end control flow so IP cannot run off the end
    movzx   eax, byte [rsi - AXP_INS_SIZE]
    cmp     eax, OP_HALT
    je      .ok
    cmp     eax, OP_JMP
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
