// Standalone Linux ARM64 runner with the VM linked in and bytecode appended.
.text
.global _start
.extern axp_vm_run_ex

.equ SYS_READ, 63
.equ SYS_WRITE, 64
.equ SYS_CLOSE, 57
.equ SYS_LSEEK, 62
.equ SYS_MMAP, 222
.equ SYS_OPENAT, 56
.equ SYS_EXIT, 93
.equ AT_FDCWD, -100
.equ SEEK_SET, 0
.equ SEEK_END, 2
.equ PROT_READ, 1
.equ PROT_WRITE, 2
.equ MAP_PRIVATE, 2
.equ MAP_ANONYMOUS, 0x20

_start:
    mov     x24, sp

    mov     x0, #AT_FDCWD
    ldr     x1, =self_path
    mov     x2, #0
    mov     x3, #0
    mov     x8, #SYS_OPENAT
    svc     #0
    tbnz    x0, #63, .Lnoinput
    mov     x19, x0

    mov     x0, x19
    mov     x1, #0
    mov     x2, #SEEK_END
    mov     x8, #SYS_LSEEK
    svc     #0
    tbnz    x0, #63, .Lbad_payload
    cmp     x0, #16
    b.ls    .Lbad_payload
    mov     x20, x0
    sub     x20, x20, #16

    mov     x0, x19
    mov     x1, x20
    mov     x2, #SEEK_SET
    mov     x8, #SYS_LSEEK
    svc     #0
    tbnz    x0, #63, .Lbad_payload

    mov     x23, #0
.Lread_footer:
    mov     x0, x19
    ldr     x1, =footer
    add     x1, x1, x23
    mov     x2, #16
    sub     x2, x2, x23
    mov     x8, #SYS_READ
    svc     #0
    cmp     x0, #0
    b.le    .Lbad_payload
    add     x23, x23, x0
    cmp     x23, #16
    b.lo    .Lread_footer

    ldr     x9, =footer
    ldr     x10, =footer_magic
    mov     x11, #8
.Lcheck_magic:
    ldrb    w12, [x9], #1
    ldrb    w13, [x10], #1
    cmp     w12, w13
    b.ne    .Lbad_payload
    subs    x11, x11, #1
    b.ne    .Lcheck_magic

    ldr     x9, =footer
    ldr     x21, [x9, #8]
    cmp     x21, #0
    b.eq    .Lbad_payload
    sub     x10, x20, #16
    cmp     x21, x10
    b.hs    .Lbad_payload
    sub     x20, x10, x21

    mov     x0, x19
    mov     x1, x20
    mov     x2, #SEEK_SET
    mov     x8, #SYS_LSEEK
    svc     #0
    tbnz    x0, #63, .Lbad_payload

    mov     x0, #0
    mov     x1, x21
    mov     x2, #(PROT_READ | PROT_WRITE)
    mov     x3, #(MAP_PRIVATE | MAP_ANONYMOUS)
    mov     x4, #-1
    mov     x5, #0
    mov     x8, #SYS_MMAP
    svc     #0
    cmn     x0, #4095
    b.hs    .Lnoinput
    mov     x22, x0

    mov     x23, #0
.Lread_program:
    cmp     x23, x21
    b.hs    .Lprogram_loaded
    mov     x0, x19
    add     x1, x22, x23
    sub     x2, x21, x23
    mov     x8, #SYS_READ
    svc     #0
    cmp     x0, #0
    b.le    .Lnoinput
    add     x23, x23, x0
    b       .Lread_program

.Lprogram_loaded:
    mov     x0, x19
    mov     x8, #SYS_CLOSE
    svc     #0

    ldr     x25, [x24]
    add     x9, x25, #2
    lsl     x9, x9, #3
    add     x9, x9, #63
    and     x9, x9, #0xfffffffffffffff0
    sub     sp, sp, x9
    mov     x26, sp
    add     x27, sp, #48
    ldr     x0, =embedded_argv0
    str     x0, [x27]
    ldr     x0, =embedded_image
    str     x0, [x27, #8]
    mov     x9, #1
.Lcopy_arguments:
    cmp     x9, x25
    b.hs    .Larguments_done
    add     x10, x24, #8
    ldr     x11, [x10, x9, lsl #3]
    add     x12, x9, #1
    str     x11, [x27, x12, lsl #3]
    add     x9, x9, #1
    b       .Lcopy_arguments
.Larguments_done:
    add     x9, x25, #1
    str     xzr, [x27, x9, lsl #3]
    add     x9, x25, #1
    str     x9, [x26]
    mov     x10, #2
    str     x10, [x26, #8]
    str     x27, [x26, #16]
    str     x10, [x26, #24]

    mov     x0, x22
    mov     x1, x21
    mov     x2, x26
    mov     x3, #2
    bl      axp_vm_run_ex
    tbnz    x0, #63, .Lvm_error
    b       .Lexit

.Lnoinput:
    ldr     x1, =msg_noinput
    mov     x2, #msg_noinput_len
    mov     x19, #66
    b       .Ldie
.Lbad_payload:
    ldr     x1, =msg_payload
    mov     x2, #msg_payload_len
    mov     x19, #65
    b       .Ldie
.Lvm_error:
    ldr     x1, =msg_vm
    mov     x2, #msg_vm_len
    mov     x19, #70
.Ldie:
    mov     x0, #2
    mov     x8, #SYS_WRITE
    svc     #0
    mov     x0, x19
.Lexit:
    mov     x8, #SYS_EXIT
    svc     #0

.section .rodata
self_path:
    .asciz "/proc/self/exe"
embedded_argv0:
    .asciz "axp-single"
embedded_image:
    .asciz "embedded.axbc"
footer_magic:
    .ascii "AXPEMB01"
msg_noinput:
    .ascii "axp-single: cannot read embedded bytecode\n"
.equ msg_noinput_len, . - msg_noinput
msg_payload:
    .ascii "axp-single: invalid embedded payload\n"
.equ msg_payload_len, . - msg_payload
msg_vm:
    .ascii "axp-single: invalid bytecode or VM error\n"
.equ msg_vm_len, . - msg_vm

.bss
.balign 16
footer:
    .skip 16

.section .note.GNU-stack, "", %progbits
