// =============================================================================
// axp-runner.exe (Windows ARM64): read an .axbc file and hand it to libaxp.dll
//   Exit code: 64 = bad usage; 66 = cannot read file; 70 = VM error
// =============================================================================
#include "../arm64/compat.h"

.text
.global main
main:                                       // entry point, no CRT
    stp     x29, x30, [sp, #-16]!
    sub     sp, sp, #16                     // [sp] = number of bytes read/written

    // argv[1] from the command line: skip the program name (may be quoted)
    bl      GetCommandLineA
    mov     x9, x0
    mov     w10, #' '
    ldrb    w11, [x9]
    cmp     w11, #'"'
    b.ne    1f
    add     x9, x9, #1
    mov     w10, #'"'
1:  ldrb    w11, [x9]
    cbz     w11, .Lusage
    add     x9, x9, #1
    cmp     w11, w10
    b.ne    1b
2:  ldrb    w11, [x9]
    cmp     w11, #' '
    b.ne    3f
    add     x9, x9, #1
    b       2b
3:  cbz     w11, .Lusage
    mov     w10, #' '
    cmp     w11, #'"'
    b.ne    4f
    add     x9, x9, #1
    mov     w10, #'"'
4:  ADDR    x12, path
    mov     w13, #1023
5:  ldrb    w11, [x9], #1
    cbz     w11, 6f
    cmp     w11, w10
    b.eq    6f
    strb    w11, [x12], #1
    subs    w13, w13, #1
    b.ne    5b
6:  strb    wzr, [x12]

    ADDR    x0, path
    mov     w1, #0x80000000                 // GENERIC_READ
    mov     w2, #1                          // FILE_SHARE_READ
    mov     x3, #0
    mov     w4, #3                          // OPEN_EXISTING
    mov     w5, #0x80
    mov     x6, #0
    bl      CreateFileA
    cmn     x0, #1
    b.eq    .Lnoinput
    mov     x19, x0

    ADDR    x1, size
    bl      GetFileSizeEx
    cbz     w0, .Lnoinput
    ADDR    x9, size
    ldr     x20, [x9]
    cbz     x20, .Lnoinput

    mov     x0, #0
    mov     x1, x20
    mov     w2, #0x3000
    mov     w3, #4
    bl      VirtualAlloc
    cbz     x0, .Lnoinput
    mov     x21, x0

    mov     x0, x19
    mov     x1, x21
    mov     x2, x20
    mov     x3, sp
    mov     x4, #0
    bl      ReadFile
    cbz     w0, .Lnoinput

    // the program gets argc = -1 and the command line as UTF-8
    bl      GetCommandLineW
    mov     x2, x0
    mov     w0, #65001                      // CP_UTF8
    mov     w1, #0
    mov     w3, #-1
    ADDR    x4, command
    mov     w5, #COMMAND_MAX
    mov     x6, #0
    mov     x7, #0
    bl      WideCharToMultiByte
    cbz     w0, .Lnoinput
    ADDR    x2, values
    mov     x9, #-1
    mov     x10, #2                         // INT
    stp     x9, x10, [x2]
    ADDR    x9, command
    stp     x9, x10, [x2, #16]
    mov     x0, x21
    mov     x1, x20
    mov     x3, #2
#ifdef TESTHOST
    ADDR    x9, host_table
    mov     x10, #2
    ADDR    x11, values
    stp     x9, x10, [x11, #32]
    mov     x3, #3
#endif
    bl      axp_vm_run_ex
    tbnz    x0, #63, .Lvmerr
    bl      ExitProcess

.Lusage:
    ADDR    x20, msg_usage
    mov     x21, #msg_usage_len
    mov     w19, #64
    b       .Ldie
.Lnoinput:
    ADDR    x20, msg_noinput
    mov     x21, #msg_noinput_len
    mov     w19, #66
    b       .Ldie
.Lvmerr:
    ADDR    x20, msg_vm
    mov     x21, #msg_vm_len
    mov     w19, #70
.Ldie:
    mov     x0, #-12                        // stderr
    bl      GetStdHandle
    mov     x1, x20
    mov     x2, x21
    mov     x3, sp
    mov     x4, #0
    bl      WriteFile
    mov     w0, w19
    bl      ExitProcess

.equ COMMAND_MAX, 32768

.data
msg_usage:
    .ascii  "usage: axp-runner <file.axbc>\n"
.equ msg_usage_len, . - msg_usage
msg_noinput:
    .ascii  "axp-runner: cannot read input file\n"
.equ msg_noinput_len, . - msg_noinput
msg_vm:
    .ascii  "axp-runner: invalid bytecode or VM error\n"
.equ msg_vm_len, . - msg_vm
.balign 8
size:   .quad 0
values: .quad 0, 0, 0, 0, 0, 0
path:   .skip 1024
command: .skip COMMAND_MAX

#ifdef TESTHOST
.data
.balign 8
host_table:
    .quad axp_vm_run_ex, axp_sys, axp_uring_init, axp_uring_submit, axp_uring_wait
    .quad axp_uring_close, axp_code_alloc, axp_code_seal, axp_code_free
    .quad axp_arena_create, axp_arena_alloc, axp_arena_reset, axp_arena_destroy
    .quad ffi_sum8, ffi_sum10, ffi_mix, ffi_neg32, ffi_aligned, 3, axp_vm_run_at, axp_vm_run_func
#endif
