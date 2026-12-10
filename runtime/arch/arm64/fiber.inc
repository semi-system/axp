// =============================================================================
// Fiber
//   1. VM fibers: only swap IP / register window / FP (OP_FIBER_SWITCH).
//   2. Native fibers: swap callee-saved registers and the stack (for JIT code / hosts).
// =============================================================================

// fiber* vm_fiber_new(u64 frames, u64 regs)   -> 0 on failure
vm_fiber_new:
    stp     x29, x30, [sp, #-32]!
    lsl     x9, x0, #4                      // bytes for frames (FRAME_SIZE = 16)
    lsl     x10, x1, #ZVAL_SHIFT            // bytes for registers
    stp     x9, x10, [sp, #16]
    add     x0, x9, x10
    add     x0, x0, #FIB_SIZE
    bl      vm_arena_new
    ldp     x9, x10, [sp, #16]
    ldp     x29, x30, [sp], #32
    cbz     x0, 1f
    ldr     x0, [x0, #ARENA_BASE]           // the fiber struct sits at the start of the arena
    add     x11, x0, #FIB_SIZE
    str     x11, [x0, #FIB_FRAME_BASE]
    str     x11, [x0, #FIB_FP]
    add     x11, x11, x9
    str     x11, [x0, #FIB_FRAME_END]
    str     x11, [x0, #FIB_REGS]
    add     x11, x11, x10
    str     x11, [x0, #FIB_REG_END]
1:  ret

.balign 16
op_fiber_switch:
    ldrb    w0, [VIP, #3]                   // mode
    cmp     w0, #AXP_FIBER_SWAP
    b.eq    .Lfib_swap
    cmp     w0, #AXP_FIBER_SPAWN
    b.eq    .Lfib_spawn
    cmp     w0, #AXP_FIBER_SELF
    b.eq    .Lfib_self

    // AXP_FIBER_FREE
    RADDR   1, 2
    ldr     w2, [x1, #ZVAL_TYPE]
    cmp     w2, #AXP_T_FIBER
    b.ne    vm_err_type
    ldr     x0, [x1]
    ldr     x2, [VCTX, #CTX_CUR]
    cmp     x0, x2
    b.eq    vm_err_fiber
    ldr     x2, [VCTX, #CTX_MAIN]
    cmp     x0, x2
    b.eq    vm_err_fiber
    stp     xzr, xzr, [x1]
    sub     x0, x0, #ARENA_HEADER_SIZE
    bl      vm_arena_free
    NEXT

.Lfib_self:
    RADDR   0, 1
    ldr     x1, [VCTX, #CTX_CUR]
    str     x1, [x0]
    SETTYPE x0, AXP_T_FIBER
    NEXT

.Lfib_spawn:
    mov     x0, #FIBER_FRAMES
    mov     x1, #FIBER_REGS
    bl      vm_fiber_new
    cbz     x0, vm_err_nomem
    ldrsw   x1, [VIP, #4]
    add     x1, VIP, x1, lsl #3
    str     x1, [x0, #FIB_IP]
    RADDR   1, 2
    ldp     x2, x3, [x1]
    ldr     x4, [x0, #FIB_REGS]
    stp     x2, x3, [x4]                    // R0 of the new fiber
    RADDR   1, 1
    str     x0, [x1]
    SETTYPE x1, AXP_T_FIBER
    NEXT

.Lfib_swap:
    RADDR   0, 2
    ldr     w2, [x0, #ZVAL_TYPE]
    cmp     w2, #AXP_T_FIBER
    b.ne    vm_err_type
    ldr     x1, [x0]                        // target
    ldr     x2, [x1, #FIB_STATE]
    cbnz    x2, vm_err_fiber
    ldr     x4, [VCTX, #CTX_CUR]
    cmp     x1, x4
    b.eq    .Lfib_same
    RADDR   0, 1
    ldp     x2, x3, [x0]                    // value being sent
    str     x0, [x4, #FIB_RESUME]
    add     x0, VIP, #AXP_INS_SIZE
    stp     x0, VREGS, [x4, #FIB_IP]        // FIB_IP, FIB_REGS
    str     VFP, [x4, #FIB_FP]
    b       vm_resume
.Lfib_same:
    NEXT

// x1 = target fiber, x2:x3 = value being sent
vm_resume:
    str     x1, [VCTX, #CTX_CUR]
    ldp     VIP, VREGS, [x1, #FIB_IP]
    ldr     VFP, [x1, #FIB_FP]
    ldr     x0, [x1, #FIB_RESUME]
    cbz     x0, 1f
    stp     x2, x3, [x0]
1:  DISPATCH

// --- Fiber native ------------------------------------------------------------

#ifdef _WIN32
.equ NATIVE_FRAME, 192              // + StackBase, StackLimit, Dealloc
#else
.equ NATIVE_FRAME, 160              // x19-x30, d8-d15
#endif

// void axp_fiber_switch(void** save_sp, void* load_sp)
FUNC axp_fiber_switch
    sub     sp, sp, #NATIVE_FRAME
    stp     x19, x20, [sp, #0]
    stp     x21, x22, [sp, #16]
    stp     x23, x24, [sp, #32]
    stp     x25, x26, [sp, #48]
    stp     x27, x28, [sp, #64]
    stp     x29, x30, [sp, #80]
    stp     d8,  d9,  [sp, #96]
    stp     d10, d11, [sp, #112]
    stp     d12, d13, [sp, #128]
    stp     d14, d15, [sp, #144]
#ifdef _WIN32
    ldp     x9, x10, [x18, #8]
    ldr     x11, [x18, #0x1478]
    stp     x9, x10, [sp, #160]
    str     x11, [sp, #176]
#endif
    mov     x9, sp
    str     x9, [x0]
    mov     sp, x1
    ldp     x19, x20, [sp, #0]
    ldp     x21, x22, [sp, #16]
    ldp     x23, x24, [sp, #32]
    ldp     x25, x26, [sp, #48]
    ldp     x27, x28, [sp, #64]
    ldp     x29, x30, [sp, #80]
    ldp     d8,  d9,  [sp, #96]
    ldp     d10, d11, [sp, #112]
    ldp     d12, d13, [sp, #128]
    ldp     d14, d15, [sp, #144]
#ifdef _WIN32
    ldp     x9, x10, [sp, #160]
    ldr     x11, [sp, #176]
    stp     x9, x10, [x18, #8]
    str     x11, [x18, #0x1478]
#endif
    add     sp, sp, #NATIVE_FRAME
    ret

// void* axp_fiber_make(void* stack_top, void (*entry)(void*), void* arg)
//   Returns the sp to pass to axp_fiber_switch. entry must not return.
FUNC axp_fiber_make
    and     x0, x0, #-16
    mov     x10, x0                         // stack top
    sub     x0, x0, #NATIVE_FRAME
    mov     x9, #0
1:  str     xzr, [x0, x9]
    add     x9, x9, #8
    cmp     x9, #NATIVE_FRAME
    b.lo    1b
    str     x1, [x0, #0]                    // x19 = entry
    str     x2, [x0, #8]                    // x20 = arg
    ADDR    x9, axp_fiber_trampoline
    str     x9, [x0, #88]                   // x30
#ifdef _WIN32
    str     x10, [x0, #160]                 // StackBase; limit, dealloc = 0
#endif
    ret

axp_fiber_trampoline:
    mov     x0, x20
    blr     x19
    brk     #0
