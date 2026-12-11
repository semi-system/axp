// =============================================================================
// AXP_SYS_SPAWN / AXP_SYS_WAIT on Windows ARM64. Same rules as
// x86_64/spawn_win64.inc: the process handle stays in spawn_table until WAIT.
//
// Frame: [sp+0..16) stack arguments 9-10 of CreateProcessW,
//        [sp+16..40) PROCESS_INFORMATION, [sp+40..144) STARTUPINFOW
// =============================================================================

.equ SP_INFO,    16
.equ SP_STARTUP, 40
.equ SP_ENV_PTR, 144
.equ SP_LOCALS,  160
.equ SP_ENV_BLOCK, (SPAWN_LINE_MAX * 3 + PATH_CHARS * 2)
.equ SP_ENV_CAPACITY, 32767
.equ CREATE_UNICODE_ENVIRONMENT, 0x400

.macro SPAWN_ENTER
    stp     x29, x30, [sp, #-80]!
    mov     x29, sp
    stp     x19, x20, [sp, #16]
    stp     x21, x22, [sp, #32]
    stp     x23, x24, [sp, #48]
    stp     x25, x26, [sp, #64]
    sub     sp, sp, #SP_LOCALS
.endm

.macro SPAWN_LEAVE
    add     sp, sp, #SP_LOCALS
    ldp     x19, x20, [sp, #16]
    ldp     x21, x22, [sp, #32]
    ldp     x23, x24, [sp, #48]
    ldp     x25, x26, [sp, #64]
    ldp     x29, x30, [sp], #80
    ret
.endm

// append byte w<reg> at x23, failing when the line is full (end in x24)
.macro LINE_PUT reg
    cmp     x23, x24
    b.hs    .Lsp_too_long
    strb    w\reg, [x23], #1
.endm

// win_spawn(x0 = path, x1 = argv) -> pid or -errno
win_spawn:
    SPAWN_ENTER
    mov     x19, x0                         // path
    mov     x20, x1                         // argv
    str     x2, [sp, #SP_ENV_PTR]
    ADDR    x21, spawn_table                // claim a free slot
    mov     w9, #SPAWN_SLOTS
    mov     x11, #-1
1:  ldaxr   x10, [x21]
    cbnz    x10, 2f
    stlxr   w12, x11, [x21]
    cbnz    w12, 1b
    b       3f
2:  clrex
    add     x21, x21, #16
    subs    w9, w9, #1
    b.ne    1b
    mov     x0, #-11                        // -EAGAIN: too many children
    b       .Lsp_leave
3:
    mov     x0, #0
    mov     x1, #SPAWN_MEMORY
    mov     w2, #MEM_COMMIT_RESERVE
    mov     w3, #4                          // PAGE_READWRITE
    bl      VirtualAlloc
    cbz     x0, .Lsp_no_memory
    mov     x22, x0

    // build the command line with the quoting rules of the Microsoft C runtime
    mov     x23, x0
    mov     x9, #(SPAWN_LINE_MAX - 2)
    add     x24, x0, x9
    mov     x25, x20
.Lsp_argument:
    ldr     x26, [x25]
    cbz     x26, .Lsp_line_done
    cmp     x25, x20
    b.eq    1f
    mov     w9, #' '
    LINE_PUT 9
1:  mov     w9, #'"'
    LINE_PUT 9
.Lsp_character:
    mov     w10, #0                         // backslashes in a row
2:  ldrb    w11, [x26]
    cmp     w11, #'\\'
    b.ne    3f
    add     x26, x26, #1
    add     w10, w10, #1
    b       2b
3:  cbnz    w11, 4f
    lsl     w10, w10, #1                    // double them before the quote
    b       5f
4:  cmp     w11, #'"'
    b.ne    5f                              // backslashes stay as they are
    lsl     w10, w10, #1
    add     w10, w10, #1
5:  cbz     w10, 6f
    mov     w9, #'\\'
    LINE_PUT 9
    sub     w10, w10, #1
    b       5b
6:  ldrb    w11, [x26]
    cbz     w11, 7f
    LINE_PUT 11
    add     x26, x26, #1
    b       .Lsp_character
7:  mov     w9, #'"'
    LINE_PUT 9
    add     x25, x25, #8
    b       .Lsp_argument
.Lsp_line_done:
    strb    wzr, [x23]

    // UTF-8 -> UTF-16 for the command line and the path
    mov     w0, #CP_UTF8
    mov     w1, #0
    mov     x2, x22
    mov     w3, #-1
    mov     x9, #SPAWN_LINE_MAX
    add     x4, x22, x9
    mov     w5, #SPAWN_LINE_MAX
    bl      MultiByteToWideChar
    cbz     w0, .Lsp_bad_text
    mov     w0, #CP_UTF8
    mov     w1, #0
    mov     x2, x19
    mov     w3, #-1
    mov     x9, #(SPAWN_LINE_MAX * 3)
    add     x4, x22, x9
    mov     w5, #PATH_CHARS
    bl      MultiByteToWideChar
    cbz     w0, .Lsp_bad_text

    ldr     x23, [sp, #SP_ENV_PTR]
    cbz     x23, .Lsp_inherit_environment
    mov     w25, #SP_ENV_CAPACITY
    mov     x9, #SP_ENV_BLOCK
    add     x24, x22, x9
.Lsp_environment_loop:
    ldr     x26, [x23]
    cbz     x26, .Lsp_environment_done
    mov     w0, #CP_UTF8
    mov     w1, #0
    mov     x2, x26
    mov     w3, #-1
    mov     x4, x24
    mov     w5, w25
    bl      MultiByteToWideChar
    cbz     w0, .Lsp_bad_text
    add     x24, x24, x0, lsl #1
    sub     w25, w25, w0
    add     x23, x23, #8
    b       .Lsp_environment_loop
.Lsp_environment_done:
    mov     x23, #1
    b       .Lsp_environment_ready
.Lsp_inherit_environment:
    mov     x23, #0
.Lsp_environment_ready:

    mov     x9, #0                          // zero the frame
8:  str     xzr, [sp, x9]
    add     x9, x9, #8
    cmp     x9, #SP_LOCALS
    b.lo    8b
    mov     w9, #104
    str     w9, [sp, #SP_STARTUP]
    add     x9, sp, #SP_STARTUP
    add     x10, sp, #SP_INFO
    stp     x9, x10, [sp]                   // arguments 9 and 10
    mov     x9, #(SPAWN_LINE_MAX * 3)
    add     x0, x22, x9                     // application name
    mov     x9, #SPAWN_LINE_MAX
    add     x1, x22, x9                     // command line
    mov     x2, #0
    mov     x3, #0
    mov     w4, #1                          // inherit handles
    mov     w5, #0
    mov     x6, #0                          // environment
    cbz     x23, .Lsp_environment_argument
    mov     w5, #CREATE_UNICODE_ENVIRONMENT
    mov     x9, #SP_ENV_BLOCK
    add     x6, x22, x9
.Lsp_environment_argument:
    mov     x7, #0                          // directory
    bl      CreateProcessW
    cbz     w0, .Lsp_create_failed
    ldr     x0, [sp, #(SP_INFO + 8)]        // thread handle: not needed
    bl      CloseHandle
    ldr     x9, [sp, #SP_INFO]
    str     x9, [x21, #8]                   // process handle
    ldr     w19, [sp, #(SP_INFO + 16)]      // pid
    str     x19, [x21]
    b       .Lsp_release

.Lsp_too_long:
    mov     x19, #-7                        // -E2BIG
    b       .Lsp_abort
.Lsp_bad_text:
    mov     x19, #-22
    b       .Lsp_abort
.Lsp_create_failed:
    bl      GetLastError
    bl      win_errno
    mov     x19, x0
.Lsp_abort:
    str     xzr, [x21]
.Lsp_release:
    mov     x0, x22
    mov     x1, #0
    mov     w2, #MEM_RELEASE
    bl      VirtualFree
    mov     x0, x19
    b       .Lsp_leave
.Lsp_no_memory:
    str     xzr, [x21]
    mov     x0, #-12
.Lsp_leave:
    SPAWN_LEAVE

// win_wait(x0 = pid, x1 = flags) -> exit code or -errno
win_wait:
    SPAWN_ENTER
    mov     x19, x1
    ADDR    x21, spawn_table
    mov     w9, #SPAWN_SLOTS
    cmp     x0, #0
    b.le    .Lwt_no_child
1:  ldr     x10, [x21]
    cmp     x10, x0
    b.eq    .Lwt_found
    add     x21, x21, #16
    subs    w9, w9, #1
    b.ne    1b
.Lwt_no_child:
    mov     x0, #-10                        // -ECHILD
    b       .Lwt_leave
.Lwt_found:                                 // claim: only one waiter owns the handle
    mov     x20, x0
    mov     x11, #-1
2:  ldaxr   x10, [x21]
    cmp     x10, x20
    b.ne    .Lwt_no_child
    stlxr   w12, x11, [x21]
    cbnz    w12, 2b
    ldr     x0, [x21, #8]
    mov     w1, #-1                         // INFINITE
    tst     x19, #1                         // no hang
    csel    w1, wzr, w1, ne
    bl      WaitForSingleObject
    cmp     w0, #258                        // WAIT_TIMEOUT
    b.eq    .Lwt_running
    cbnz    w0, .Lwt_failed
    ldr     x0, [x21, #8]
    add     x1, sp, #SP_INFO
    str     xzr, [x1]
    bl      GetExitCodeProcess
    cbz     w0, .Lwt_failed
    ldr     x0, [x21, #8]
    bl      CloseHandle
    str     xzr, [x21]
    ldrb    w0, [sp, #SP_INFO]
    b       .Lwt_leave
.Lwt_running:
    str     x20, [x21]
    mov     x0, #-11
    b       .Lwt_leave
.Lwt_failed:
    str     x20, [x21]
    bl      GetLastError
    bl      win_errno
.Lwt_leave:
    SPAWN_LEAVE
