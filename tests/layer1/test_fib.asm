; =============================================================================
; fib.axbc: fib(30) recursive (CALL/RET) and iterative, compared with 832040
; =============================================================================
format binary as 'axbc'

include '../../spec/abi_layout.inc'
include '../../spec/isa.inc'
include '../../spec/sys_ids.inc'

FIB_N       = 30
FIB_RESULT  = 832040

    dd AXBC_MAGIC
    dw AXBC_VERSION, 0
    dd (code_start - const_start) / ZVAL_SIZE
    dd (data_start - code_start) / AXP_INS_SIZE
    dd const_start, code_start, data_start, data_end - data_start

const_start:
    dq ok_msg - data_start
    dd AXP_T_STR, ok_len
    dq fail_msg - data_start
    dd AXP_T_STR, fail_len

code_start:
    axp_ins  OP_LOADI,        1, 0, 0, FIB_N
    axp_jump OP_CALL,         1, 0, 0, fib_rec          ; r1 = fib_rec(30)
    axp_ins  OP_LOADI,        2, 0, 0, FIB_N
    axp_jump OP_CALL,         2, 0, 0, fib_loop         ; r2 = fib_loop(30)
    axp_ins  OP_LOADI,        3, 0, 0, FIB_RESULT
    axp_ins  OP_CMP_EQ,       4, 1, 3, 0
    axp_jump OP_JMP_IF_FALSE, 4, 0, 0, failed
    axp_ins  OP_CMP_EQ,       4, 2, 3, 0
    axp_jump OP_JMP_IF_FALSE, 4, 0, 0, failed
    axp_ins  OP_LOADI,        5, 0, 0, 1
    axp_ins  OP_LOADK,        6, 0, 0, 0
    axp_ins  OP_LOADI,        7, 0, 0, ok_len
    axp_ins  OP_SYSCALL,      8, 5, 3, AXP_SYS_WRITE
    axp_ins  OP_LOADI,        9, 0, 0, 0
    axp_ins  OP_HALT,         9, 0, 0, 0
failed:
    axp_ins  OP_LOADI,        5, 0, 0, 1
    axp_ins  OP_LOADK,        6, 0, 0, 1
    axp_ins  OP_LOADI,        7, 0, 0, fail_len
    axp_ins  OP_SYSCALL,      8, 5, 3, AXP_SYS_WRITE
    axp_ins  OP_HALT,         5, 0, 0, 0

; fib_rec(r0 = n) -> n < 2 ? n : fib_rec(n-1) + fib_rec(n-2)
fib_rec:
    axp_ins  OP_LOADI,        1, 0, 0, 2
    axp_ins  OP_CMP_LT,       2, 0, 1, 0
    axp_jump OP_JMP_IF_FALSE, 2, 0, 0, recurse
    axp_ins  OP_RET,          0, 0, 0, 0
recurse:
    axp_ins  OP_LOADI,        1, 0, 0, 1
    axp_ins  OP_SUB_I64,      3, 0, 1, 0                ; r3 = n - 1
    axp_jump OP_CALL,         3, 0, 0, fib_rec
    axp_ins  OP_LOADI,        1, 0, 0, 2
    axp_ins  OP_SUB_I64,      4, 0, 1, 0                ; r4 = n - 2
    axp_jump OP_CALL,         4, 0, 0, fib_rec          ; window starts at r4, keeping r3
    axp_ins  OP_ADD_I64,      5, 3, 4, 0
    axp_ins  OP_RET,          5, 0, 0, 0

; fib_loop(r0 = n): a, b = 0, 1; iterate n times
fib_loop:
    axp_ins  OP_LOADI,        1, 0, 0, 0                ; a
    axp_ins  OP_LOADI,        2, 0, 0, 1                ; b
    axp_ins  OP_LOADI,        3, 0, 0, 1
next_term:
    axp_jump OP_JMP_IF_FALSE, 0, 0, 0, loop_done
    axp_ins  OP_ADD_I64,      4, 1, 2, 0
    axp_ins  OP_MOV,          1, 2, 0, 0
    axp_ins  OP_MOV,          2, 4, 0, 0
    axp_ins  OP_SUB_I64,      0, 0, 3, 0
    axp_jump OP_JMP,          0, 0, 0, next_term
loop_done:
    axp_ins  OP_RET,          1, 0, 0, 0

data_start:
ok_msg      db 'fib(30) = 832040 OK', 10
ok_len      = $ - ok_msg
fail_msg    db 'fib FAIL', 10
fail_len    = $ - fail_msg
data_end:
