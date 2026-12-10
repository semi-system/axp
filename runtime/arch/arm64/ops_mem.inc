// =============================================================================
// Arena opcode và truy cập bộ nhớ thô
// =============================================================================

// R[A] = x0, type = tag (NULL nếu x0 = 0)
.macro STORE_HANDLE tag
    RADDR   1, 1
    str     x0, [x1]
    mov     x2, #\tag
    cmp     x0, #0
    csel    x2, x2, xzr, ne
    str     x2, [x1, #ZVAL_TYPE]
.endm

.balign 16
op_arena_new:
    RADDR   0, 2
    ldr     x0, [x0]
    bl      vm_arena_new
    STORE_HANDLE AXP_T_ARENA
    NEXT

.balign 16
op_arena_alloc:
    RADDR   0, 2
    RADDR   1, 3
    ldr     w2, [x0, #ZVAL_TYPE]
    cmp     w2, #AXP_T_ARENA
    b.ne    vm_err_type
    ldr     x0, [x0]
    ldr     x1, [x1]
    bl      axp_arena_alloc
    STORE_HANDLE AXP_T_PTR
    NEXT

.balign 16
op_arena_reset:
    RADDR   1, 1
    ldr     w2, [x1, #ZVAL_TYPE]
    cmp     w2, #AXP_T_ARENA
    b.ne    vm_err_type
    ldr     x0, [x1]
    ldrb    w2, [VIP, #2]
    cbnz    w2, .Lreset_destroy
    bl      axp_arena_reset
    NEXT
.Lreset_destroy:
    stp     xzr, xzr, [x1]                  // handle = null
    bl      vm_arena_free
    NEXT

.balign 16
op_mem_load:
    RADDR   0, 1
    RADDR   1, 2
    ldr     x1, [x1]
    ldrsw   x2, [VIP, #4]
    add     x1, x1, x2                      // địa chỉ
    ldrb    w3, [VIP, #3]                   // độ rộng
    mov     x4, #AXP_T_INT
    cmp     w3, #AXP_W64
    b.eq    .Lload64
    cmp     w3, #AXP_W32
    b.eq    .Lload32
    cmp     w3, #AXP_W8
    b.eq    .Lload8
    cmp     w3, #AXP_W16
    b.eq    .Lload16
    cmp     w3, #AXP_WF64
    b.eq    .Lloadf64
    ldp     x2, x3, [x1]                    // AXP_WZVAL
    stp     x2, x3, [x0]
    NEXT
.Lload8:
    ldrb    w2, [x1]
    b       .Lload_store
.Lload16:
    ldrh    w2, [x1]
    b       .Lload_store
.Lload32:
    ldr     w2, [x1]
    b       .Lload_store
.Lloadf64:
    mov     x4, #AXP_T_FLOAT
.Lload64:
    ldr     x2, [x1]
.Lload_store:
    stp     x2, x4, [x0]
    NEXT

.balign 16
op_mem_store:
    RADDR   0, 1
    RADDR   1, 2
    ldr     x0, [x0]
    ldrsw   x2, [VIP, #4]
    add     x0, x0, x2                      // địa chỉ
    ldrb    w3, [VIP, #3]
    ldr     x2, [x1]
    cmp     w3, #AXP_W64
    b.eq    .Lstore64
    cmp     w3, #AXP_W32
    b.eq    .Lstore32
    cmp     w3, #AXP_W8
    b.eq    .Lstore8
    cmp     w3, #AXP_W16
    b.eq    .Lstore16
    ldp     x2, x3, [x1]                    // AXP_WZVAL
    stp     x2, x3, [x0]
    NEXT
.Lstore8:
    strb    w2, [x0]
    NEXT
.Lstore16:
    strh    w2, [x0]
    NEXT
.Lstore32:
    str     w2, [x0]
    NEXT
.Lstore64:
    str     x2, [x0]
    NEXT
