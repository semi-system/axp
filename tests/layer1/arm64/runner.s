// =============================================================================
// axp-runner (ARM64): mmap an .axbc file and hand it to libaxp.so
//   Exit code: chosen by the bytecode; 64 = bad usage; 66 = cannot open file;
//             70 = rejected by the VM / VM error
// =============================================================================
.include "sys_ids.inc"

.equ O_RDONLY,    0
.equ AT_FDCWD,    -100
.equ SEEK_END,    2
.equ PROT_READ,   1
.equ MAP_PRIVATE, 2
.equ SYS_LSEEK,   62            // only the runner needs this, not part of AXP_SYS_*

.text
.global _start
_start:
    ldr     x9, [sp]                        // argc
    cmp     x9, #2
    b.lo    .Lusage

    mov     x0, #AXP_SYS_OPENAT
    mov     x1, #AT_FDCWD
    ldr     x2, [sp, #16]                   // argv[1]
    mov     x3, #O_RDONLY
    mov     x4, #0
    bl      axp_sys
    tbnz    x0, #63, .Lnoinput
    mov     x19, x0                         // fd

    mov     x1, #0
    mov     x2, #SEEK_END
    mov     x8, #SYS_LSEEK
    svc     #0
    cmp     x0, #0
    b.le    .Lnoinput                       // error or empty file
    mov     x20, x0                         // len

    mov     x0, #AXP_SYS_MMAP
    mov     x1, #0
    mov     x2, x20
    mov     x3, #PROT_READ
    mov     x4, #MAP_PRIVATE
    mov     x5, x19
    mov     x6, #0
    bl      axp_sys
    cmn     x0, #4095
    b.hs    .Lnoinput

    mov     x1, x20
    ldr     x9, [sp]                        // argc
    add     x10, sp, #8                     // argv
    sub     sp, sp, #32                     // two zvals
    mov     x11, #2                         // INT
    stp     x9, x11, [sp]
    stp     x10, x11, [sp, #16]
    mov     x2, sp
    mov     x3, #2
    bl      axp_vm_run_ex
    tbnz    x0, #63, .Lvmerr
    mov     x1, x0
    b       .Lexit

.Lusage:
    adr     x2, msg_usage
    mov     x3, #msg_usage_len
    mov     x19, #64
    b       .Ldie
.Lnoinput:
    adr     x2, msg_noinput
    mov     x3, #msg_noinput_len
    mov     x19, #66
    b       .Ldie
.Lvmerr:
    adr     x2, msg_vm
    mov     x3, #msg_vm_len
    mov     x19, #70
.Ldie:                                      // x2 = msg, x3 = len, x19 = code
    mov     x0, #AXP_SYS_WRITE
    mov     x1, #2                          // stderr
    bl      axp_sys
    mov     x1, x19
.Lexit:
    mov     x0, #AXP_SYS_EXIT
    bl      axp_sys

msg_usage:
    .ascii  "usage: axp-runner <file.axbc>\n"
.equ msg_usage_len, . - msg_usage
msg_noinput:
    .ascii  "axp-runner: cannot read input file\n"
.equ msg_noinput_len, . - msg_noinput
msg_vm:
    .ascii  "axp-runner: invalid bytecode or VM error\n"
.equ msg_vm_len, . - msg_vm

.section .note.GNU-stack, "", %progbits
