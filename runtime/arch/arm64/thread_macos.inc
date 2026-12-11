FUNC axp_thread_start_native
    stp     x29, x30, [sp, #-32]!
    mov     x29, sp
    str     x19, [sp, #16]
    mov     x19, x0
    add     x0, x19, #THREAD_OS_HANDLE
    mov     x1, #0                          // default attributes
    ADDR    x2, axp_thread_entry
    mov     x3, x19
    bl      _pthread_create
    cbnz    w0, .Lthread_macos_start_failed
    b       .Lthread_macos_start_return
.Lthread_macos_start_failed:
    mov     x0, #-1
.Lthread_macos_start_return:
    ldr     x19, [sp, #16]
    ldp     x29, x30, [sp], #32
    ret

FUNC axp_thread_join_native
    stp     x29, x30, [sp, #-32]!
    mov     x29, sp
    str     x19, [sp, #16]
    mov     x19, x0
    ldr     x0, [x19, #THREAD_OS_HANDLE]
    mov     x1, #0                          // discard pthread return value
    bl      _pthread_join
    cbnz    w0, .Lthread_macos_join_failed
    str     xzr, [x19, #THREAD_OS_HANDLE]
    mov     x0, #0
    b       .Lthread_macos_join_return
.Lthread_macos_join_failed:
    mov     x0, #-1
.Lthread_macos_join_return:
    ldr     x19, [sp, #16]
    ldp     x29, x30, [sp], #32
    ret
