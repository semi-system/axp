; =============================================================================
; axp_fiber_switch / axp_fiber_make (macOS x86-64): 1,000,000 rounds.
; =============================================================================
format ELF64                                ; converted to Mach-O by elf2macho.axp

extrn _exit
extrn axp_fiber_make
extrn axp_fiber_switch

ROUNDS      = 1000000
STACK_SIZE  = 65536

section '.text' executable align 16

public main
main:
    sub     rsp, 8
    lea     rdi, [co_stack + STACK_SIZE]
    lea     rsi, [co_entry]
    lea     rdx, [counter]
    call    axp_fiber_make
    mov     [co_sp], rax

    mov     r12, ROUNDS
    mov     rbx, 0x1122334455667788
.loop:
    lea     rdi, [main_sp]
    mov     rsi, [co_sp]
    call    axp_fiber_switch
    dec     r12
    jnz     .loop

    mov     edi, 1
    cmp     qword [counter], ROUNDS
    jne     .exit
    mov     rax, 0x1122334455667788
    cmp     rbx, rax
    jne     .exit
    xor     edi, edi
.exit:
    call    _exit

co_entry:                                   ; rdi = &counter
    sub     rsp, 8
    mov     r12, rdi
    xor     ebx, ebx
.again:
    inc     qword [r12]
    lea     rdi, [co_sp]
    mov     rsi, [main_sp]
    call    axp_fiber_switch
    jmp     .again

section '.data' writeable align 16

main_sp     dq 0
co_sp       dq 0
counter     dq 0
align 16
co_stack    rb STACK_SIZE
