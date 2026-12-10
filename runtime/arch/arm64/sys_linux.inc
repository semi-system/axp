// =============================================================================
// Logical syscall dispatcher for Linux ARM64
//
// ARM64 does not keep the I-cache coherent with the D-cache. When a region is
// made executable through AXP_SYS_MPROTECT the dispatcher flushes it, so the
// same JIT bytecode works on every architecture.
// =============================================================================

.equ LINUX_ENOSYS, 38

// int64 axp_sys(u64 id, a1, a2, a3, a4, a5, a6)   (AAPCS64)
// Returns the kernel result; errors are -errno.
FUNC axp_sys
    cmp     x0, #AXP_SYS_COUNT
    b.hs    .Lsys_nosys
    ADDR    x8, axp_sys_table
    ldr     w8, [x8, x0, lsl #2]            // native syscall number
    mov     x9, x0                          // id
    mov     x0, x1
    mov     x1, x2
    mov     x2, x3
    mov     x3, x4
    mov     x4, x5
    mov     x5, x6
    cmp     x9, #AXP_SYS_MPROTECT
    b.eq    .Lsys_mprotect
    svc     #0
    ret
.Lsys_nosys:
    mov     x0, #-LINUX_ENOSYS
    ret

.Lsys_mprotect:                             // the kernel preserves x2, x10, x11
    mov     x10, x0                         // addr
    mov     x11, x1                         // len
    svc     #0
    cbnz    x0, .Lsys_done
    tbz     w2, #2, .Lsys_done              // no PROT_EXEC
    tbz     w2, #0, .Lsys_done              // cannot flush what cannot be read
    add     x11, x10, x11                   // end of the region
    mrs     x12, ctr_el0
    mov     x13, #4
    ubfx    x14, x12, #16, #4
    lsl     x14, x13, x14                   // D-cache line
    and     x15, x12, #15
    lsl     x15, x13, x15                   // I-cache line
    mov     x16, x10
.Lsys_clean:
    cmp     x16, x11
    b.hs    .Lsys_clean_done
    dc      cvau, x16
    add     x16, x16, x14
    b       .Lsys_clean
.Lsys_clean_done:
    dsb     ish
    mov     x16, x10
.Lsys_inval:
    cmp     x16, x11
    b.hs    .Lsys_inval_done
    ic      ivau, x16
    add     x16, x16, x15
    b       .Lsys_inval
.Lsys_inval_done:
    dsb     ish
    isb
.Lsys_done:
    ret

// Order MUST match spec/sys_ids.inc
.balign 4
axp_sys_table:
    .word 63        // READ
    .word 64        // WRITE
    .word 56        // OPENAT
    .word 57        // CLOSE
    .word 222       // MMAP
    .word 215       // MUNMAP
    .word 226       // MPROTECT
    .word 94        // EXIT -> exit_group
    .word 198       // SOCKET
    .word 425       // URING_SETUP
    .word 426       // URING_ENTER
    .word 435       // CLONE3
    .word 95        // WAITID
    .word 129       // KILL
.if (. - axp_sys_table) / 4 != AXP_SYS_COUNT
    .error "syscall table does not match spec/sys_ids.inc"
.endif
.balign 4
