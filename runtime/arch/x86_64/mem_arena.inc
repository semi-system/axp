; =============================================================================
; Bump Arena Allocator trên AXP_SYS_MMAP. Header nằm ngay đầu mapping.
; =============================================================================

PROT_RW             = 3             ; PROT_READ | PROT_WRITE
PROT_RX             = 5             ; PROT_READ | PROT_EXEC
MAP_PRIVATE_ANON    = 0x22          ; MAP_PRIVATE | MAP_ANONYMOUS
PAGE_MASK           = 4095
ARENA_MAX_REQUEST   = 1 shl 40      ; chặn tràn số khi làm tròn

; arena* axp_arena_create(u64 bytes)   -> 0 nếu thất bại
axp_arena_create:
    mov     rax, ARENA_MAX_REQUEST
    cmp     rdi, rax
    ja      .fail
    lea     rsi, [rdi + ARENA_HEADER_SIZE + PAGE_MASK]
    and     rsi, -(PAGE_MASK + 1)           ; làm tròn lên trang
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
    cmp     rax, -4095
    jae     .fail
    lea     rdx, [rax + ARENA_HEADER_SIZE]
    mov     [rax + ARENA_BASE], rdx
    mov     [rax + ARENA_CUR], rdx
    lea     rdx, [rax + rsi]
    mov     [rax + ARENA_END], rdx
    mov     [rax + ARENA_MAP_LEN], rsi
    ret                                     ; NEXT/PREV = 0 (trang mới)
.fail:
    xor     eax, eax
    ret

; void* axp_arena_alloc(arena*, u64 bytes)   -> căn 16 byte, 0 nếu hết chỗ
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
    mov     rsi, rdi                        ; a1 = addr
    mov     rdx, [rdi + ARENA_MAP_LEN]      ; a2 = len
    mov     rdi, AXP_SYS_MUNMAP
    jmp     axp_sys

; --- Arena thuộc sở hữu của VM (tự hủy khi axp_vm_run trả về). RBX = ctx -----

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
