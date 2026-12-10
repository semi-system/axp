// =============================================================================
// axp-runner (macOS ARM64): read an .axbc file and hand it to libaxp.dylib
//   Exit code: 64 = bad usage; 66 = cannot read file; 70 = VM error
// =============================================================================
#include "../arm64/compat.h"

.text
.global _main
_main:                                      // w0 = argc, x1 = argv
    stp     x29, x30, [sp, #-48]!
    stp     x19, x20, [sp, #16]
    str     x21, [sp, #32]
    sxtw    x22, w0                         // argc
    mov     x23, x1                         // argv
    cmp     w0, #2
    b.lt    .Lusage

    ldr     x0, [x1, #8]
    mov     w1, #0                          // O_RDONLY
    bl      _open
    tbnz    w0, #31, .Lnoinput
    mov     w19, w0

    mov     x1, #0
    mov     w2, #2                          // SEEK_END
    bl      _lseek
    cmp     x0, #0
    b.le    .Lnoinput
    mov     x20, x0                         // len

    mov     x0, #0
    mov     x1, x20
    mov     w2, #1                          // PROT_READ
    mov     w3, #2                          // MAP_PRIVATE
    mov     w4, w19
    mov     x5, #0
    bl      _mmap
    cmn     x0, #1
    b.eq    .Lnoinput

    mov     x1, x20
    sub     sp, sp, #32                     // two zvals
    mov     x11, #2                         // INT
    stp     x22, x11, [sp]
    stp     x23, x11, [sp, #16]
    mov     x2, sp
    mov     x3, #2
    bl      _axp_vm_run_ex
    tbnz    x0, #63, .Lvmerr
    bl      __exit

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
    mov     w0, #2
    mov     x1, x20
    mov     x2, x21
    bl      _write
    mov     w0, w19
    bl      __exit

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
