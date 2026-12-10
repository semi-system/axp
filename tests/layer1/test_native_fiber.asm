; =============================================================================
; axp_fiber_switch / axp_fiber_make: 1,000,000 rounds between 2 native stacks.
; Exits 0 if the other fiber counted them all and callee-saved registers survived.
; =============================================================================
format ELF64

include '../../spec/sys_ids.inc'

extrn axp_sys
extrn axp_fiber_make
extrn axp_fiber_switch

ROUNDS      = 1000000
STACK_SIZE  = 65536

section '.text' executable align 16

public _start
_start:
    lea     rdi, [co_stack + STACK_SIZE]
    lea     rsi, [co_entry]
    lea     rdx, [counter]
    call    plt axp_fiber_make
    mov     [co_sp], rax

    mov     r12, ROUNDS
    mov     rbx, 0x1122334455667788
.loop:
    lea     rdi, [main_sp]
    mov     rsi, [co_sp]
    call    plt axp_fiber_switch
    dec     r12
    jnz     .loop

    mov     esi, 1
    cmp     qword [counter], ROUNDS
    jne     .exit
    mov     rax, 0x1122334455667788
    cmp     rbx, rax
    jne     .exit
    xor     esi, esi
.exit:
    mov     edi, AXP_SYS_EXIT
    call    plt axp_sys

co_entry:                                   ; rdi = &counter
    mov     r12, rdi
    xor     ebx, ebx                        ; deliberately clobber main's registers
.again:
    inc     qword [r12]
    lea     rdi, [co_sp]
    mov     rsi, [main_sp]
    call    plt axp_fiber_switch
    jmp     .again

section '.bss' writeable align 16
co_stack    rb STACK_SIZE
main_sp     rq 1
co_sp       rq 1
counter     rq 1

section '.note.GNU-stack'
