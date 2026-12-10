// =============================================================================
// axp_fiber_switch / axp_fiber_make (ARM64 on macOS, Windows): 1,000,000 rounds
// =============================================================================
#include "compat.h"

.equ ROUNDS,     1000000
.equ STACK_SIZE, 65536

#ifdef __APPLE__
#define EXIT __exit
#else
#define EXIT ExitProcess
#endif

.text
.global C(main)
C(main):
    stp     x29, x30, [sp, #-16]!
    ADDR    x0, co_stack
    add     x0, x0, #STACK_SIZE
    ADDR    x1, co_entry
    ADDR    x2, counter
    bl      C(axp_fiber_make)
    ADDR    x21, co_sp
    str     x0, [x21]

    MOV64   x19, ROUNDS
    MOV64   x20, 0x1122334455667788
    fmov    d8, x20
1:  ADDR    x0, main_sp
    ldr     x1, [x21]
    bl      C(axp_fiber_switch)
    subs    x19, x19, #1
    b.ne    1b

    mov     w0, #1
    ADDR    x9, counter
    ldr     x9, [x9]
    MOV64   x10, ROUNDS
    cmp     x9, x10
    b.ne    2f
    MOV64   x10, 0x1122334455667788
    cmp     x20, x10
    b.ne    2f
    fmov    x9, d8
    cmp     x9, x10
    b.ne    2f
    mov     w0, #0
2:  bl      EXIT

co_entry:                                   // x0 = &counter
    mov     x19, x0
    mov     x20, #0                         // deliberately clobber main's registers
    fmov    d8, xzr
3:  ldr     x9, [x19]
    add     x9, x9, #1
    str     x9, [x19]
    ADDR    x0, co_sp
    ADDR    x1, main_sp
    ldr     x1, [x1]
    bl      C(axp_fiber_switch)
    b       3b

.bss
.balign 16
co_stack:   .skip STACK_SIZE
main_sp:    .skip 8
co_sp:      .skip 8
counter:    .skip 8
