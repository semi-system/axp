// =============================================================================
// libaxp.so: AXP Runtime Kernel (Layer 1), Linux ARM64, no libc
// The Makefile converts spec/*.inc to GNU syntax (single source of truth).
// =============================================================================

.include "abi_layout.inc"
.include "isa.inc"
.include "sys_ids.inc"
#include "hal_regs.inc"

.equ VM_ROOT_ARENA, 1 << 16
.equ VM_SAVE_FRAME, 112             // x29, x30, x19-x28, optional entry

.text

#if defined(__APPLE__)
#include "sys_macos.inc"
#elif defined(_WIN32)
#include "sys_windows.inc"
#include "spawn_win64.inc"
#else
#include "sys_linux.inc"
#endif
#include "mem_arena.inc"

// -----------------------------------------------------------------------------
// int64 axp_vm_run(const void* image, u64 len)
// int64 axp_vm_run_ex(const void* image, u64 len, zval* io, u64 n)
//   Same as the x86_64 version.
// -----------------------------------------------------------------------------
FUNC axp_vm_run
    mov     x2, #0
    mov     x3, #0
    mov     x4, #0
FUNC axp_vm_run_ex
    mov     x4, #0
FUNC axp_vm_run_at
    stp     x29, x30, [sp, #-VM_SAVE_FRAME]!
    mov     x29, sp
    stp     x19, x20, [sp, #16]
    stp     x21, x22, [sp, #32]
    stp     x23, x24, [sp, #48]
    stp     x25, x26, [sp, #64]
    stp     x27, x28, [sp, #80]
    str     x4, [sp, #96]

    mov     x25, x0                         // image
    mov     x26, x1                         // len
    mov     x27, x2                         // io
    mov     x28, x3                         // n
    mov     VARENA, #0                      // no arena yet
    mov     x0, #AXP_ERR_FORMAT
    cmp     x28, #AXP_REG_COUNT
    b.hi    vm_leave

    mov     x0, x25
    bl      axbc_verify                     // x0 = 0 or AXP_ERR_*
    cbnz    x0, vm_leave

    // root arena: ctx + constant pool
    ldr     w0, [x25, #AXBC_H_CONST_COUNT]
    lsl     x0, x0, #ZVAL_SHIFT
    add     x0, x0, #VM_ROOT_ARENA
    add     x0, x0, #(AXP_GLOBAL_COUNT * ZVAL_SIZE)
    bl      axp_arena_create
    cbz     x0, vm_err_nomem
    mov     VARENA, x0

    mov     x1, #CTX_SIZE                   // fresh pages: ctx is all zero
    bl      axp_arena_alloc
    mov     VCTX, x0
    str     x27, [VCTX, #CTX_IO]
    str     x28, [VCTX, #CTX_IO_COUNT]
    str     x25, [VCTX, #CTX_IMAGE]
    str     x26, [VCTX, #CTX_IMAGE_LEN]
    ldr     x9, [sp, #96]
    str     x9, [VCTX, #CTX_ENTRY]

    mov     x0, VARENA                      // fresh pages: all null
    mov     x1, #(AXP_GLOBAL_COUNT * ZVAL_SIZE)
    bl      axp_arena_alloc
    str     x0, [VCTX, #CTX_GLOBALS]

    mov     x0, VARENA
    ldr     w1, [x25, #AXBC_H_CONST_COUNT]
    lsl     x1, x1, #ZVAL_SHIFT
    bl      axp_arena_alloc
    str     x0, [VCTX, #CTX_CONSTS]

    // Copy the constant pool, turning string offsets into real pointers
    ldr     w1, [x25, #AXBC_H_CONST_OFF]
    add     x1, x25, x1                     // source
    ldr     w2, [x25, #AXBC_H_DATA_OFF]
    add     x2, x25, x2                     // data base
    ldr     w3, [x25, #AXBC_H_CONST_COUNT]
1:  cbz     w3, 3f
    ldp     x4, x5, [x1], #ZVAL_SIZE
    cmp     w5, #AXP_T_STR                  // low half of x5 = type
    b.ne    2f
    add     x4, x4, x2
2:  stp     x4, x5, [x0], #ZVAL_SIZE
    sub     w3, w3, #1
    b       1b
3:
    mov     x0, #MAIN_FRAMES                // lazy mmap: only touched pages cost memory
    mov     x1, #MAIN_REGS
    bl      vm_fiber_new
    cbz     x0, vm_err_nomem
    str     x0, [VCTX, #CTX_MAIN]
    str     x0, [VCTX, #CTX_CUR]
    ldr     VREGS, [x0, #FIB_REGS]
    ldr     VFP, [x0, #FIB_FP]

    mov     x0, VREGS                       // load registers from the host
    mov     x1, x27
    mov     x2, x28
    bl      vm_copy_zvals

    ldr     w0, [x25, #AXBC_H_CODE_OFF]
    add     VIP, x25, x0
    ldr     x9, [VCTX, #CTX_ENTRY]
    cbz     x9, .Lmain_entry
    ldr     w10, [x25, #AXBC_H_CODE_OFF]
    add     x10, x25, x10                   // code start
    cmp     x9, x10
    b.lo    vm_err_format
    ldr     w11, [x25, #AXBC_H_CODE_COUNT]
    lsl     x11, x11, #3
    add     x11, x10, x11                   // code end
    cmp     x9, x11
    b.hs    vm_err_format
    sub     x12, x9, x10
    tst     x12, #(AXP_INS_SIZE - 1)
    b.ne    vm_err_format
    mov     VIP, x9
.Lmain_entry:
    ADDR    VJT, vm_jump_table
    DISPATCH

// copy(x0 = destination, x1 = source, x2 = number of zvals)
vm_copy_zvals:
    cbz     x2, 2f
1:  ldp     x3, x4, [x1], #ZVAL_SIZE
    stp     x3, x4, [x0], #ZVAL_SIZE
    subs    x2, x2, #1
    b.ne    1b
2:  ret

// HALT: x0 = exit code. Copy registers back to the host, then clean up.
vm_finish:
    mov     x25, x0
    ldr     x0, [VCTX, #CTX_IO]
    mov     x1, VREGS
    ldr     x2, [VCTX, #CTX_IO_COUNT]
    bl      vm_copy_zvals
    mov     x0, x25

// Common exit: x0 = return value. Destroys every arena the VM owns.
vm_leave:
    cbz     VARENA, .Lleave_restore
    mov     x25, x0
.Lleave_free:
    ldr     x0, [VCTX, #CTX_ARENAS]
    cbz     x0, .Lleave_root
    bl      vm_arena_free
    b       .Lleave_free
.Lleave_root:
    mov     x0, VARENA
    bl      axp_arena_destroy
    mov     x0, x25
.Lleave_restore:
    ldp     x19, x20, [sp, #16]
    ldp     x21, x22, [sp, #32]
    ldp     x23, x24, [sp, #48]
    ldp     x25, x26, [sp, #64]
    ldp     x27, x28, [sp, #80]
    ldp     x29, x30, [sp], #VM_SAVE_FRAME
    ret

vm_err_format:
    mov     x0, #AXP_ERR_FORMAT
    b       vm_leave

#include "verify.inc"
#include "ops_math.inc"
#include "ops_ctrl.inc"
#include "ops_mem.inc"
#include "fiber.inc"
#include "ffi.inc"
#include "codecache.inc"
#if defined(__APPLE__)
#include "io_kqueue.inc"
#elif defined(_WIN32)
#include "io_iocp.inc"
#else
#include "uring.inc"
#endif
#include "vm_loop.inc"

#ifdef __ELF__
.section .note.GNU-stack, "", %progbits
#endif

#ifdef _WIN32
// Export list of libaxp.dll
.section .drectve,"yn"
.ascii " -export:axp_vm_run -export:axp_vm_run_ex -export:axp_vm_run_at -export:axp_sys"
.ascii " -export:axp_arena_create -export:axp_arena_alloc"
.ascii " -export:axp_arena_reset -export:axp_arena_destroy"
.ascii " -export:axp_fiber_switch -export:axp_fiber_make -export:__axp_ffi"
.ascii " -export:axp_code_alloc -export:axp_code_seal -export:axp_code_free"
.ascii " -export:axp_uring_init -export:axp_uring_submit"
.ascii " -export:axp_uring_wait -export:axp_uring_close"
#endif
