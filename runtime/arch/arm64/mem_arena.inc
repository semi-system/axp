// =============================================================================
// Bump arena allocator on AXP_SYS_MMAP with lock-free Arena Pool.
// The 48-byte header sits at the start of the mapping.
// =============================================================================

.equ PROT_RW, 3                     // PROT_READ | PROT_WRITE
.equ PROT_RX, 5                     // PROT_READ | PROT_EXEC
.equ MAP_PRIVATE_ANON, 0x22         // MAP_PRIVATE | MAP_ANONYMOUS
.equ ARENA_MAX_REQUEST, 1 << 40     // prevents overflow while rounding
.equ ARENA_POOL_MAX_BYTES, 64 << 20 // 64 MiB max cached in user-space pool

// arena* axp_arena_create(u64 bytes)   -> 0 on failure
FUNC axp_arena_create
    mov     x9, #ARENA_MAX_REQUEST
    cmp     x0, x9
    b.hi    .Lcreate_fail
    mov     x2, #(ARENA_HEADER_SIZE + 4095)
    add     x2, x0, x2
    and     x2, x2, #-4096                  // round up to a page (x2 = req_len)

    // --- Try popping a matching chunk from lock-free pool ---
    ADDR    x10, arena_pool_head
    lsl     x11, x2, #1                     // max acceptable size = 2 * req_len
.Lpool_pop_retry:
    ldaxr   x0, [x10]
    cbz     x0, .Lpool_pop_miss
    ldr     x12, [x0, #ARENA_MAP_LEN]
    cmp     x12, x2
    b.lo    .Lpool_pop_miss_clrex
    cmp     x12, x11
    b.hi    .Lpool_pop_miss_clrex
    ldr     x13, [x0, #ARENA_NEXT]
    stlxr   w14, x13, [x10]
    cbnz    w14, .Lpool_pop_retry

    // Successfully popped x0 from pool; subtract x12 from arena_pool_bytes
    ADDR    x10, arena_pool_bytes
.Lpool_sub_retry:
    ldaxr   x13, [x10]
    sub     x13, x13, x12
    stlxr   w14, x13, [x10]
    cbnz    w14, .Lpool_sub_retry

    // Zero-fill the entire mapping to preserve fresh-mmap semantics
    mov     x9, x0
    add     x10, x0, x12
.Lpool_zero:
    stp     xzr, xzr, [x9], #16
    cmp     x9, x10
    b.lo    .Lpool_zero

    add     x9, x0, #ARENA_HEADER_SIZE
    str     x9, [x0, #ARENA_BASE]
    str     x9, [x0, #ARENA_CUR]
    str     x10, [x0, #ARENA_END]
    str     x12, [x0, #ARENA_MAP_LEN]
    ret

.Lpool_pop_miss_clrex:
    clrex
.Lpool_pop_miss:
    stp     x29, x30, [sp, #-32]!
    str     x2, [sp, #16]
    mov     x0, #AXP_SYS_MMAP
    mov     x1, #0
    mov     x3, #PROT_RW
    mov     x4, #MAP_PRIVATE_ANON
    mov     x5, #-1
    mov     x6, #0
    bl      axp_sys
    ldr     x2, [sp, #16]
    ldp     x29, x30, [sp], #32
    cmn     x0, #4095                       // x0 >= -4095 is an error
    b.hs    .Lcreate_fail
    add     x9, x0, #ARENA_HEADER_SIZE
    str     x9, [x0, #ARENA_BASE]
    str     x9, [x0, #ARENA_CUR]
    add     x9, x0, x2
    str     x9, [x0, #ARENA_END]
    str     x2, [x0, #ARENA_MAP_LEN]
    str     xzr, [x0, #ARENA_NEXT]
    str     xzr, [x0, #ARENA_PREV]
    ret
.Lcreate_fail:
    mov     x0, #0
    ret

// void* axp_arena_alloc(arena*, u64 bytes)   -> 16-byte aligned, 0 when full
FUNC axp_arena_alloc
    mov     x9, #ARENA_MAX_REQUEST
    cmp     x1, x9
    b.hi    .Lalloc_oom
    add     x1, x1, #(ARENA_ALIGN - 1)
    and     x1, x1, #-ARENA_ALIGN
    ldr     x9, [x0, #ARENA_CUR]            // fast path
    add     x1, x9, x1
    ldr     x10, [x0, #ARENA_END]
    cmp     x1, x10
    b.hi    .Lalloc_oom
    str     x1, [x0, #ARENA_CUR]
    mov     x0, x9
    ret
.Lalloc_oom:
    mov     x0, #0
    ret

// void axp_arena_reset(arena*)   O(1)
FUNC axp_arena_reset
    ldr     x9, [x0, #ARENA_BASE]
    str     x9, [x0, #ARENA_CUR]
    ret

// int64 axp_arena_destroy(arena*)
FUNC axp_arena_destroy
    ldr     x2, [x0, #ARENA_MAP_LEN]        // a2 = len
    ADDR    x10, arena_pool_bytes
    ldr     x11, [x10]
    add     x11, x11, x2
    mov     x12, #ARENA_POOL_MAX_BYTES
    cmp     x11, x12
    b.hi    .Lunmap_os

    // Atomically add x2 to arena_pool_bytes
.Lpool_add_retry:
    ldaxr   x11, [x10]
    add     x11, x11, x2
    stlxr   w13, x11, [x10]
    cbnz    w13, .Lpool_add_retry

    // Push x0 onto lock-free arena_pool_head
    str     xzr, [x0, #ARENA_PREV]
    ADDR    x10, arena_pool_head
.Lpool_push_retry:
    ldaxr   x11, [x10]
    str     x11, [x0, #ARENA_NEXT]
    stlxr   w13, x0, [x10]
    cbnz    w13, .Lpool_push_retry

    mov     x0, #0
    ret

.Lunmap_os:
    mov     x1, x0                          // a1 = addr
    mov     x0, #AXP_SYS_MUNMAP
    b       axp_sys

// --- VM-owned arenas (returned to pool when axp_vm_run returns) --------------

// arena* vm_arena_new(u64 bytes)
vm_arena_new:
    stp     x29, x30, [sp, #-16]!
    bl      axp_arena_create
    ldp     x29, x30, [sp], #16
    cbz     x0, 2f
    ldr     x9, [VCTX, #CTX_ARENAS]
    str     x9, [x0, #ARENA_NEXT]
    cbz     x9, 1f
    str     x0, [x9, #ARENA_PREV]
1:  str     x0, [VCTX, #CTX_ARENAS]
2:  ret

// void vm_arena_free(arena*)
vm_arena_free:
    ldr     x9, [x0, #ARENA_NEXT]
    ldr     x10, [x0, #ARENA_PREV]
    cbz     x10, 1f
    str     x9, [x10, #ARENA_NEXT]
    b       2f
1:  str     x9, [VCTX, #CTX_ARENAS]
2:  cbz     x9, 3f
    str     x10, [x9, #ARENA_PREV]
3:  b       axp_arena_destroy

.data
.balign 8
arena_pool_head:    .quad 0
arena_pool_bytes:   .quad 0
.text