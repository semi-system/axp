.equ THREAD_STACK_SIZE, 1048576
.equ THREAD_GUARD_SIZE, 65536              // covers every supported page size
.equ THREAD_MAP_SIZE, THREAD_STACK_SIZE + THREAD_GUARD_SIZE

FUNC axp_thread_start_native
    stp     x29, x30, [sp, #-32]!
    mov     x29, sp
    str     x19, [sp, #16]
    mov     x19, x0
    mov     x0, #0                          // addr
    mov     x1, #THREAD_MAP_SIZE
    mov     x2, #3                          // PROT_READ | PROT_WRITE
    mov     x3, #0x22                       // MAP_PRIVATE | MAP_ANONYMOUS
    mov     x4, #-1
    mov     x5, #0
    mov     x8, #222                        // mmap
    svc     #0
    tbnz    x0, #63, .Lthread_linux_start_failed
    str     x0, [x19, #THREAD_OS_STACK]
    mov     x1, #THREAD_GUARD_SIZE
    mov     x2, #0                          // PROT_NONE
    mov     x8, #226                        // mprotect
    svc     #0
    tbnz    x0, #63, .Lthread_linux_clone_failed
    ldr     x1, [x19, #THREAD_OS_STACK]
    mov     x9, #THREAD_MAP_SIZE
    add     x1, x1, x9
    movz    x0, #0x0F00
    movk    x0, #0x35, lsl #16              // VM|FS|FILES|SIGHAND|THREAD|SYSVSEM|tid flags
    add     x2, x19, #THREAD_OS_ID
    mov     x3, #0                          // arm64 order: tls (unused)
    mov     x4, x2                          // then child-cleared tid
    mov     x8, #220                        // clone
    svc     #0
    cbz     x0, .Lthread_linux_child
    tbnz    x0, #63, .Lthread_linux_clone_failed
    mov     x0, #0
    b       .Lthread_linux_start_return
.Lthread_linux_child:
    mov     x0, x19
    bl      axp_thread_entry
    mov     x0, #0
    mov     x8, #93                         // exit this thread
    svc     #0
    brk     #0
.Lthread_linux_clone_failed:
    ldr     x0, [x19, #THREAD_OS_STACK]
    mov     x1, #THREAD_MAP_SIZE
    mov     x8, #215                        // munmap
    svc     #0
    str     xzr, [x19, #THREAD_OS_STACK]
.Lthread_linux_start_failed:
    mov     x0, #-1
.Lthread_linux_start_return:
    ldr     x19, [sp, #16]
    ldp     x29, x30, [sp], #32
    ret

FUNC axp_thread_join_native
    stp     x29, x30, [sp, #-32]!
    mov     x29, sp
    str     x19, [sp, #16]
    mov     x19, x0
.Lthread_linux_futex_wait:
    ldr     w9, [x19, #THREAD_OS_ID]
    cbz     w9, .Lthread_linux_futex_done
    add     x0, x19, #THREAD_OS_ID
    mov     x1, #0                          // FUTEX_WAIT
    mov     x2, x9                          // wait while tid is unchanged
    mov     x3, #0
    mov     x4, #0
    mov     x5, #0
    mov     x8, #98                         // futex
    svc     #0
    cbz     x0, .Lthread_linux_futex_wait
    mov     x9, #-4                         // EINTR
    cmp     x0, x9
    b.eq    .Lthread_linux_futex_wait
    mov     x9, #-11                        // EAGAIN
    cmp     x0, x9
    b.eq    .Lthread_linux_futex_wait
    tbnz    x0, #63, .Lthread_linux_join_failed
    b       .Lthread_linux_futex_wait
.Lthread_linux_futex_done:
    ldr     x0, [x19, #THREAD_OS_STACK]
    cbz     x0, .Lthread_linux_join_ok
    mov     x1, #THREAD_MAP_SIZE
    mov     x8, #215                        // munmap
    svc     #0
    tbnz    x0, #63, .Lthread_linux_join_failed
    str     xzr, [x19, #THREAD_OS_STACK]
.Lthread_linux_join_ok:
    mov     x0, #0
    b       .Lthread_linux_join_return
.Lthread_linux_join_failed:
    mov     x0, #-1
.Lthread_linux_join_return:
    ldr     x19, [sp, #16]
    ldp     x29, x30, [sp], #32
    ret
