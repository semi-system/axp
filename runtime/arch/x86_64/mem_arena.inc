; =============================================================================
; Bump arena allocator on AXP_SYS_MMAP with thread-safe Arena Pool.
; The 48-byte header sits at the start of the mapping.
; =============================================================================

PROT_RW               = 3             ; PROT_READ | PROT_WRITE
PROT_RX               = 5             ; PROT_READ | PROT_EXEC
MAP_PRIVATE_ANON      = 0x22          ; MAP_PRIVATE | MAP_ANONYMOUS
PAGE_MASK             = 4095
ARENA_MAX_REQUEST     = 1 shl 40      ; prevents overflow while rounding
ARENA_POOL_MAX_BYTES  = 64 shl 20     ; 64 MiB max cached in user-space pool

; arena* axp_arena_create(u64 bytes)   -> 0 on failure
; Preserves RDI and RSI for Windows x64 / internal callers.
axp_arena_create:
    mov     rax, ARENA_MAX_REQUEST
    cmp     rdi, rax
    ja      .fail
    lea     rsi, [rdi + ARENA_HEADER_SIZE + PAGE_MASK]
    and     rsi, -(PAGE_MASK + 1)           ; round up to a page (rsi = req_len)

    ; --- Acquire spinlock to pop a matching chunk (immune to ABA) ---
    lea     r10, [rsi + rsi]                ; max acceptable size = 2 * req_len
.lock_create:
    mov     eax, 1
    xchg    rax, [rip + arena_pool_lock]
    test    rax, rax
    jz      .locked_create
    pause
    jmp     .lock_create

.locked_create:
    mov     rax, [rip + arena_pool_head]
    test    rax, rax
    jz      .unlock_alloc_os
    mov     rcx, [rax + ARENA_MAP_LEN]
    cmp     rcx, rsi
    jb      .unlock_alloc_os                ; head is too small
    cmp     rcx, r10
    ja      .unlock_alloc_os                ; head is too large (avoid bloat)

    ; Pop head
    mov     rdx, [rax + ARENA_NEXT]
    mov     [rip + arena_pool_head], rdx
    sub     [rip + arena_pool_bytes], rcx
    mov     qword [rip + arena_pool_lock], 0

    ; Zero-fill the entire mapping without clobbering RDI/RSI
    xor     edx, edx
.zero_loop:
    mov     qword [rax + rdx], 0
    add     rdx, 8
    cmp     rdx, rcx
    jb      .zero_loop

    lea     rdx, [rax + ARENA_HEADER_SIZE]
    mov     [rax + ARENA_BASE], rdx
    mov     [rax + ARENA_CUR], rdx
    lea     rdx, [rax + rcx]
    mov     [rax + ARENA_END], rdx
    mov     [rax + ARENA_MAP_LEN], rcx
    ret

.unlock_alloc_os:
    mov     qword [rip + arena_pool_lock], 0

.alloc_os:
    push    rdi
    push    rsi
    ; axp_sys(id, addr, len, prot, flags, fd, off)
    mov     rdi, AXP_SYS_MMAP
    mov     rdx, rsi                        ; a2 = len
    xor     esi, esi                        ; a1 = NULL
    mov     rcx, PROT_RW
    mov     r8, MAP_PRIVATE_ANON
    mov     r9, -1                          ; a5 = fd
    push    0                               ; a6 = offset
    call    axp_sys
    add     rsp, 8
    pop     rsi                             ; len
    pop     rdi
    cmp     rax, -4095
    jae     .fail
    lea     rdx, [rax + ARENA_HEADER_SIZE]
    mov     [rax + ARENA_BASE], rdx
    mov     [rax + ARENA_CUR], rdx
    lea     rdx, [rax + rsi]
    mov     [rax + ARENA_END], rdx
    mov     [rax + ARENA_MAP_LEN], rsi
    ret
.fail:
    xor     eax, eax
    ret

; void* axp_arena_alloc(arena*, u64 bytes)   -> 16-byte aligned, 0 when full
axp_arena_alloc:
    mov     rax, ARENA_MAX_REQUEST
    cmp     rsi, rax
    ja      .oom
    add     rsi, ARENA_ALIGN - 1
    and     rsi, -ARENA_ALIGN
    mov     rax, [rdi + ARENA_CUR]          ; fast path
    add     rsi, rax
    cmp     rsi, [rdi + ARENA_END]
    ja      .oom
    mov     [rdi + ARENA_CUR], rsi
    ret
.oom:
    xor     eax, eax
    ret

; void axp_arena_reset(arena*)   O(1)
axp_arena_reset:
    mov     rax, [rdi + ARENA_BASE]
    mov     [rdi + ARENA_CUR], rax
    ret

; int64 axp_arena_destroy(arena*)
axp_arena_destroy:
    mov     rcx, [rdi + ARENA_MAP_LEN]

.lock_destroy:
    mov     eax, 1
    xchg    rax, [rip + arena_pool_lock]
    test    rax, rax
    jz      .locked_destroy
    pause
    jmp     .lock_destroy

.locked_destroy:
    mov     rax, [rip + arena_pool_bytes]
    add     rax, rcx
    cmp     rax, ARENA_POOL_MAX_BYTES
    ja      .unlock_unmap_os

    mov     qword [rdi + ARENA_PREV], 0
    mov     rdx, [rip + arena_pool_head]
    mov     [rdi + ARENA_NEXT], rdx
    mov     [rip + arena_pool_head], rdi
    mov     [rip + arena_pool_bytes], rax
    mov     qword [rip + arena_pool_lock], 0
    xor     eax, eax
    ret

.unlock_unmap_os:
    mov     qword [rip + arena_pool_lock], 0
    mov     rsi, rdi                        ; a1 = addr
    mov     rdx, rcx                        ; a2 = len
    mov     rdi, AXP_SYS_MUNMAP
    jmp     axp_sys

; --- VM-owned arenas (returned to pool when axp_vm_run returns). RBX = ctx ---

; arena* vm_arena_new(u64 bytes)
vm_arena_new:
    call    axp_arena_create
    test    rax, rax
    jz      .done
    mov     rdx, [VM_CTX + CTX_ARENAS]
    mov     [rax + ARENA_NEXT], rdx
    test    rdx, rdx
    jz      .head
    mov     [rdx + ARENA_PREV], rax
.head:
    mov     [VM_CTX + CTX_ARENAS], rax
.done:
    ret

; void vm_arena_free(arena*)
vm_arena_free:
    mov     rax, [rdi + ARENA_NEXT]
    mov     rdx, [rdi + ARENA_PREV]
    test    rdx, rdx
    jz      .was_head
    mov     [rdx + ARENA_NEXT], rax
    jmp     .fix_next
.was_head:
    mov     [VM_CTX + CTX_ARENAS], rax
.fix_next:
    test    rax, rax
    jz      .unmap
    mov     [rax + ARENA_PREV], rdx
.unmap:
    jmp     axp_arena_destroy