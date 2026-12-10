; =============================================================================
; fiber.axbc: 1,000,000 round trips between 2 fibers (2,000,000 switches)
; Exits 0 if the other fiber counted every round.
; =============================================================================
format binary as 'axbc'

include '../../spec/abi_layout.inc'
include '../../spec/isa.inc'
include '../../spec/sys_ids.inc'

ROUNDS = 1000000

    dd AXBC_MAGIC
    dw AXBC_VERSION, 0
    dd 0
    dd (code_end - code_start) / AXP_INS_SIZE
    dd code_start, code_start, code_end, 0

code_start:
    axp_ins  OP_FIBER_SWITCH, 0, 0, AXP_FIBER_SELF, 0       ; r0 = main
    axp_jump OP_FIBER_SWITCH, 1, 0, AXP_FIBER_SPAWN, pong   ; r1 = fiber
    axp_ins  OP_LOADI,        2, 0, 0, ROUNDS
    axp_ins  OP_LOADI,        3, 0, 0, 1
ping:
    axp_ins  OP_FIBER_SWITCH, 4, 1, AXP_FIBER_SWAP, 0       ; r4 = counter
    axp_ins  OP_SUB_I64,      2, 2, 3, 0
    axp_jump OP_JMP_IF_FALSE, 2, 0, 0, finished
    axp_jump OP_JMP,          0, 0, 0, ping
finished:
    axp_ins  OP_LOADI,        5, 0, 0, ROUNDS
    axp_ins  OP_CMP_EQ,       6, 4, 5, 0
    axp_jump OP_JMP_IF_FALSE, 6, 0, 0, failed
    axp_ins  OP_FIBER_SWITCH, 0, 1, AXP_FIBER_FREE, 0
    axp_ins  OP_HALT,         2, 0, 0, 0                    ; r2 = 0
failed:
    axp_ins  OP_HALT,         3, 0, 0, 0                    ; r3 = 1

pong:                                                       ; r0 = main
    axp_ins  OP_LOADI,        1, 0, 0, 0
    axp_ins  OP_LOADI,        2, 0, 0, 1
pong_loop:
    axp_ins  OP_ADD_I64,      1, 1, 2, 0
    axp_ins  OP_MOV,          3, 1, 0, 0
    axp_ins  OP_FIBER_SWITCH, 3, 0, AXP_FIBER_SWAP, 0       ; send the counter
    axp_jump OP_JMP,          0, 0, 0, pong_loop
code_end:
