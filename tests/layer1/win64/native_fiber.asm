; =============================================================================
; axp_fiber_switch / axp_fiber_make: 1,000,000 rounds between 2 native stacks.
; Exits 0 if all rounds were counted and RBX, RSI, XMM6 (callee-saved) survived.
; =============================================================================
format PE64 console
entry start

include '../../../runtime/arch/x86_64/pe.inc'

ROUNDS      = 1000000
STACK_SIZE  = 65536

section '.text' code readable executable

start:
    sub     rsp, 40
    lea     rcx, [co_stack + STACK_SIZE]
    lea     rdx, [co_entry]
    lea     r8, [counter]
    call    [axp_fiber_make]
    mov     [co_sp], rax

    mov     r12, ROUNDS
    mov     rbx, 0x1122334455667788
    mov     rsi, rbx
    movq    xmm6, rbx
.loop:
    lea     rcx, [main_sp]
    mov     rdx, [co_sp]
    call    [axp_fiber_switch]
    dec     r12
    jnz     .loop

    mov     ecx, 1
    mov     rax, 0x1122334455667788
    cmp     qword [counter], ROUNDS
    jne     .exit
    cmp     rbx, rax
    jne     .exit
    cmp     rsi, rax
    jne     .exit
    movq    rdx, xmm6
    cmp     rdx, rax
    jne     .exit
    xor     ecx, ecx
.exit:
    call    [ExitProcess]

co_entry:                                   ; rcx = &counter
    sub     rsp, 40
    mov     r12, rcx
    xor     ebx, ebx                        ; deliberately clobber main's registers
    xor     esi, esi
    pxor    xmm6, xmm6
.again:
    inc     qword [r12]
    lea     rcx, [co_sp]
    mov     rdx, [main_sp]
    call    [axp_fiber_switch]
    jmp     .again

section '.data' data readable writeable

main_sp     dq 0
co_sp       dq 0
counter     dq 0
align 16
co_stack    rb STACK_SIZE

section '.idata' import data readable writeable

    PE_IMPORT_ENTRY kernel32_name, kernel32_table
    PE_IMPORT_ENTRY axp_name, axp_table
    dd 0, 0, 0, 0, 0
    PE_IMPORT_TABLE kernel32_table, ExitProcess
    PE_IMPORT_TABLE axp_table, axp_fiber_make, axp_fiber_switch
kernel32_name   db 'KERNEL32.dll', 0
axp_name        db 'libaxp.dll', 0
