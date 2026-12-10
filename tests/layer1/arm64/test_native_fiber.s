// =============================================================================
// axp_fiber_switch / axp_fiber_make (ARM64): 1,000,000 rounds between 2 stacks.
// Exits 0 if the other fiber counted them all and callee-saved (x, d) survived.
// =============================================================================
.include "sys_ids.inc"

.equ ROUNDS,     1000000
.equ STACK_SIZE, 65536

.text
.global _start
_start:
    adrp    x0, co_stack
    add     x0, x0, :lo12:co_stack
    add     x0, x0, #STACK_SIZE
    adr     x1, co_entry
    adrp    x2, counter
    add     x2, x2, :lo12:counter
    bl      axp_fiber_make
    adrp    x21, co_sp
    add     x21, x21, :lo12:co_sp
    str     x0, [x21]

    ldr     x19, =ROUNDS
    ldr     x20, =0x1122334455667788
    fmov    d8, x20
1:  adrp    x0, main_sp
    add     x0, x0, :lo12:main_sp
    ldr     x1, [x21]
    bl      axp_fiber_switch
    subs    x19, x19, #1
    b.ne    1b

    mov     x1, #1
    adrp    x9, counter
    ldr     x9, [x9, :lo12:counter]
    ldr     x10, =ROUNDS
    cmp     x9, x10
    b.ne    2f
    ldr     x10, =0x1122334455667788
    cmp     x20, x10
    b.ne    2f
    fmov    x9, d8
    cmp     x9, x10
    b.ne    2f
    mov     x1, #0
2:  mov     x0, #AXP_SYS_EXIT
    bl      axp_sys

co_entry:                                   // x0 = &counter
    mov     x19, x0
    mov     x20, #0                         // deliberately clobber main's registers
    fmov    d8, xzr
3:  ldr     x9, [x19]
    add     x9, x9, #1
    str     x9, [x19]
    adrp    x0, co_sp
    add     x0, x0, :lo12:co_sp
    adrp    x1, main_sp
    ldr     x1, [x1, :lo12:main_sp]
    bl      axp_fiber_switch
    b       3b
.ltorg

.bss
.balign 16
co_stack:   .skip STACK_SIZE
main_sp:    .skip 8
co_sp:      .skip 8
counter:    .skip 8

.section .note.GNU-stack, "", %progbits
