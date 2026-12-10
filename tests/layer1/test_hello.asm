; =============================================================================
; hand-written hello.axbc. Build: fasm tests/layer1/test_hello.asm build/hello.axbc
; =============================================================================
format binary as 'axbc'

include '../../spec/abi_layout.inc'
include '../../spec/isa.inc'
include '../../spec/sys_ids.inc'

; --- Header ------------------------------------------------------------------
    dd AXBC_MAGIC
    dw AXBC_VERSION, 0
    dd (code_start - const_start) / ZVAL_SIZE
    dd (data_start - code_start) / AXP_INS_SIZE
    dd const_start
    dd code_start
    dd data_start
    dd data_end - data_start

; --- Constant pool -----------------------------------------------------------
const_start:
    dq msg - data_start                     ; K0: string
    dd AXP_T_STR, msg_len

; --- Code --------------------------------------------------------------------
code_start:
    axp_ins OP_LOADI,   0, 0, 0, 1                  ; r0 = 1 (stdout)
    axp_ins OP_LOADK,   1, 0, 0, 0                  ; r1 = K0
    axp_ins OP_LOADI,   2, 0, 0, msg_len            ; r2 = length
    axp_ins OP_SYSCALL, 3, 0, 3, AXP_SYS_WRITE      ; r3 = write(r0, r1, r2)
    axp_ins OP_LOADI,   4, 0, 0, 0                  ; r4 = 0
    axp_ins OP_SYSCALL, 5, 4, 1, AXP_SYS_EXIT       ; exit(r4)
    axp_ins OP_HALT,    4, 0, 0, 0                  ; never reached

; --- Data --------------------------------------------------------------------
data_start:
msg     db 'Hello from AXP!', 10
msg_len = $ - msg
data_end:
