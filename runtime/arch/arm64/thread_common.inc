// Platform includes provide axp_thread_start_native and axp_thread_join_native.

FUNC axp_thread_spawn_vm
    stp     x29, x30, [sp, #-96]!
    mov     x29, sp
    stp     x19, x20, [sp, #16]
    stp     x21, x22, [sp, #32]
    stp     x23, x24, [sp, #48]
    stp     x25, x26, [sp, #64]
    mov     x23, x0                         // VM context (= VCTX)
    mov     x19, x4                         // first argument register
    mov     x21, x2                         // register window
    mov     x22, x3                         // function entry
    mov     x24, x5                         // argument count

    ldr     x25, [x23, #CTX_THREADS]        // reuse a joined record
.Lthread_find_free:
    cbz     x25, .Lthread_new_record
    ldr     x9, [x25, #THREAD_JOINED]
    cbnz    x9, .Lthread_have_record
    ldr     x25, [x25, #THREAD_NEXT]
    b       .Lthread_find_free
.Lthread_new_record:
    mov     x0, #THREAD_RECORD_SIZE
    bl      vm_arena_new
    cbz     x0, .Lthread_spawn_nomem
    mov     x1, #THREAD_RECORD_SIZE
    bl      axp_arena_alloc
    mov     x25, x0
    ldr     x9, [x23, #CTX_THREADS]
    str     x9, [x25, #THREAD_NEXT]
    str     x25, [x23, #CTX_THREADS]
.Lthread_have_record:
    mov     x9, #1                          // stays free until the thread runs
    str     x9, [x25, #THREAD_JOINED]
    ldr     x9, [x23, #CTX_THREAD_SEQ]
    add     x9, x9, #1
    str     x9, [x23, #CTX_THREAD_SEQ]
    str     x9, [x25, #THREAD_SEQ]
    str     xzr, [x25, #THREAD_OS_HANDLE]
    str     xzr, [x25, #THREAD_OS_ID]
    str     xzr, [x25, #THREAD_OS_STACK]
    ldr     x9, [x23, #CTX_IMAGE]
    str     x9, [x25, #THREAD_IMAGE]
    ldr     x9, [x23, #CTX_IMAGE_LEN]
    str     x9, [x25, #THREAD_IMAGE_LEN]
    add     x12, x25, #THREAD_HEADER_SIZE
    str     x12, [x25, #THREAD_ARGS]
    str     x24, [x25, #THREAD_ARG_COUNT]
    str     x22, [x25, #THREAD_ENTRY]
    str     xzr, [x25, #THREAD_STATUS]
    stp     xzr, xzr, [x25, #THREAD_RESULT]

    add     x11, x21, x19, lsl #ZVAL_SHIFT
    mov     x13, x24
.Lthread_copy_args:
    cbz     x13, .Lthread_args_copied
    ldp     x14, x15, [x11], #ZVAL_SIZE
    stp     x14, x15, [x12], #ZVAL_SIZE
    sub     x13, x13, #1
    b       .Lthread_copy_args
.Lthread_args_copied:
    mov     x0, x25
    bl      axp_thread_start_native
    cbnz    x0, .Lthread_spawn_error
    str     xzr, [x25, #THREAD_JOINED]
    mov     x0, x25
    b       .Lthread_spawn_return
.Lthread_spawn_nomem:
    mov     x0, #AXP_ERR_NOMEM
    b       .Lthread_spawn_return
.Lthread_spawn_error:
    mov     x0, #AXP_ERR_THREAD
.Lthread_spawn_return:
    ldp     x25, x26, [sp, #64]
    ldp     x23, x24, [sp, #48]
    ldp     x21, x22, [sp, #32]
    ldp     x19, x20, [sp, #16]
    ldp     x29, x30, [sp], #96
    ret

// (context, handle record, output zval, handle sequence) -> 0 / AXP_ERR_THREAD
FUNC axp_thread_join_vm
    stp     x29, x30, [sp, #-80]!
    mov     x29, sp
    stp     x19, x20, [sp, #16]
    stp     x21, x22, [sp, #32]
    stp     x23, x24, [sp, #48]
    mov     x19, x0                         // VM context
    mov     x20, x1                         // requested handle
    mov     x21, x2                         // destination zval
    mov     x23, x3                         // handle sequence
    ldr     x22, [x19, #CTX_THREADS]
.Lthread_find:
    cbz     x22, .Lthread_join_error
    cmp     x22, x20
    b.eq    .Lthread_found
    ldr     x22, [x22, #THREAD_NEXT]
    b       .Lthread_find
.Lthread_found:
    ldr     x9, [x22, #THREAD_SEQ]
    cmp     x9, x23
    b.ne    .Lthread_join_error
    ldr     x9, [x22, #THREAD_JOINED]
    cbnz    x9, .Lthread_join_error
    mov     x0, x22
    bl      axp_thread_join_native
    cbnz    x0, .Lthread_join_error
    mov     x9, #1
    str     x9, [x22, #THREAD_JOINED]
    ldr     x9, [x22, #THREAD_STATUS]
    cbnz    x9, .Lthread_worker_error
    ldp     x10, x11, [x22, #THREAD_RESULT]
    stp     x10, x11, [x21]
    mov     x0, #0
    b       .Lthread_join_return
.Lthread_worker_error:
    str     x9, [x21, #ZVAL_PAYLOAD]
    mov     x10, #AXP_T_INT
    str     x10, [x21, #ZVAL_TYPE]
    mov     x0, #0
    b       .Lthread_join_return
.Lthread_join_error:
    mov     x0, #AXP_ERR_THREAD
.Lthread_join_return:
    ldp     x23, x24, [sp, #48]
    ldp     x21, x22, [sp, #32]
    ldp     x19, x20, [sp, #16]
    ldp     x29, x30, [sp], #80
    ret

FUNC axp_thread_join_all
    stp     x29, x30, [sp, #-48]!
    mov     x29, sp
    stp     x19, x20, [sp, #16]
    mov     x19, x0
.Lthread_join_all_restart:
    ldr     x20, [x19, #CTX_THREADS]
.Lthread_join_all_scan:
    cbz     x20, .Lthread_join_all_done
    ldr     x9, [x20, #THREAD_JOINED]
    cbnz    x9, .Lthread_join_all_next
    mov     x0, x20
    bl      axp_thread_join_native
    cbnz    x0, .Lthread_join_all_error
    mov     x9, #1
    str     x9, [x20, #THREAD_JOINED]
    b       .Lthread_join_all_restart
.Lthread_join_all_next:
    ldr     x20, [x20, #THREAD_NEXT]
    b       .Lthread_join_all_scan
.Lthread_join_all_done:
    mov     x0, #0
    b       .Lthread_join_all_return
.Lthread_join_all_error:
    mov     x0, #AXP_ERR_THREAD
.Lthread_join_all_return:
    ldp     x19, x20, [sp, #16]
    ldp     x29, x30, [sp], #48
    ret

FUNC axp_thread_entry
    stp     x29, x30, [sp, #-32]!
    mov     x29, sp
    str     x19, [sp, #16]
    mov     x19, x0
    ldr     x0, [x19, #THREAD_IMAGE]
    ldr     x1, [x19, #THREAD_IMAGE_LEN]
    ldr     x2, [x19, #THREAD_ARGS]
    ldr     x3, [x19, #THREAD_ARG_COUNT]
    ldr     x4, [x19, #THREAD_ENTRY]
    add     x5, x19, #THREAD_RESULT
    bl      axp_vm_run_func
    str     x0, [x19, #THREAD_STATUS]
    ldr     x19, [sp, #16]
    ldp     x29, x30, [sp], #32
    ret
