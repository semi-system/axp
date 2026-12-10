// =============================================================================
// W^X code cache: allocate RW pages, write the code, then switch to RX.
// The I-cache flush lives in axp_sys(MPROTECT), see sys_linux.inc.
// =============================================================================

// void* axp_code_alloc(u64 len)   -> RW pages, 0 on failure
FUNC axp_code_alloc
    stp     x29, x30, [sp, #-16]!
    mov     x2, x0                          // a2 = len
    mov     x0, #AXP_SYS_MMAP
    mov     x1, #0
    mov     x3, #PROT_RW
    mov     x4, #MAP_PRIVATE_ANON
    mov     x5, #-1
    mov     x6, #0
    bl      axp_sys
    ldp     x29, x30, [sp], #16
    cmn     x0, #4095
    csel    x0, x0, xzr, lo
    ret

// int64 axp_code_seal(void* p, u64 len)   RW -> RX
FUNC axp_code_seal
    mov     x2, x1
    mov     x1, x0
    mov     x0, #AXP_SYS_MPROTECT
    mov     x3, #PROT_RX
    b       axp_sys

// int64 axp_code_free(void* p, u64 len)
FUNC axp_code_free
    mov     x2, x1
    mov     x1, x0
    mov     x0, #AXP_SYS_MUNMAP
    b       axp_sys
