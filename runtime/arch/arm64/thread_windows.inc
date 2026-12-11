FUNC axp_thread_start_native
    stp     x29, x30, [sp, #-32]!
    mov     x29, sp
    str     x19, [sp, #16]
    mov     x19, x0
    mov     x0, #0                          // default security attributes
    mov     x1, #0                          // default stack size
    ADDR    x2, axp_thread_entry
    mov     x3, x19
    mov     x4, #0                          // creation flags
    add     x5, x19, #THREAD_OS_ID
    bl      CreateThread
    cbz     x0, .Lthread_windows_start_failed
    str     x0, [x19, #THREAD_OS_HANDLE]
    mov     x0, #0
    b       .Lthread_windows_start_return
.Lthread_windows_start_failed:
    mov     x0, #-1
.Lthread_windows_start_return:
    ldr     x19, [sp, #16]
    ldp     x29, x30, [sp], #32
    ret

FUNC axp_thread_join_native
    stp     x29, x30, [sp, #-32]!
    mov     x29, sp
    str     x19, [sp, #16]
    mov     x19, x0
    ldr     x0, [x19, #THREAD_OS_HANDLE]
    mov     x1, #-1                         // INFINITE
    bl      WaitForSingleObject
    cbnz    w0, .Lthread_windows_join_failed
    ldr     x0, [x19, #THREAD_OS_HANDLE]
    bl      CloseHandle
    cbz     w0, .Lthread_windows_join_failed
    str     xzr, [x19, #THREAD_OS_HANDLE]
    mov     x0, #0
    b       .Lthread_windows_join_return
.Lthread_windows_join_failed:
    mov     x0, #-1
.Lthread_windows_join_return:
    ldr     x19, [sp, #16]
    ldp     x29, x30, [sp], #32
    ret
