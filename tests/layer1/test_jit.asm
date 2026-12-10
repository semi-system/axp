; =============================================================================
; jit.axbc: load raw machine code into the code cache (RW -> RX) and call it from the VM
;   x86-64: lea rax, [rdi + rsi] ; ret
;   ARM64:  add x0, x0, x1       ; ret     (build ra jit_arm64.axbc)
; =============================================================================
format binary as 'axbc'

include '../../spec/abi_layout.inc'
include '../../spec/isa.inc'
include '../../spec/sys_ids.inc'

PAGE = 4096

    dd AXBC_MAGIC
    dw AXBC_VERSION, 0
    dd (code_start - const_start) / ZVAL_SIZE
    dd (data_start - code_start) / AXP_INS_SIZE
    dd const_start, code_start, data_start, data_end - data_start

const_start:
    dq ok_msg - data_start
    dd AXP_T_STR, ok_len

code_start:
    ; r1 = mmap(0, PAGE, RW, PRIVATE|ANON, -1, 0)
    axp_ins  OP_LOADI,        10, 0, 0, 0
    axp_ins  OP_LOADI,        11, 0, 0, PAGE
    axp_ins  OP_LOADI,        12, 0, 0, 3
    axp_ins  OP_LOADI,        13, 0, 0, 0x22
    axp_ins  OP_LOADI,        14, 0, 0, -1
    axp_ins  OP_LOADI,        15, 0, 0, 0
    axp_ins  OP_SYSCALL,      1, 10, 6, AXP_SYS_MMAP
    axp_ins  OP_LOADI,        2, 0, 0, 0
    axp_ins  OP_CMP_LT,       3, 1, 2, 0                    ; error if < 0
    axp_jump OP_JMP_IF_FALSE, 3, 0, 0, mapped
    axp_jump OP_JMP,          0, 0, 0, failed
mapped:
if defined ARM64                                            ; fasm -d ARM64=1
    axp_ins  OP_LOADI,        4, 0, 0, 0x8B010000           ; add x0, x0, x1
    axp_ins  OP_MEM_STORE,    1, 4, AXP_W32, 0
    axp_ins  OP_LOADI,        4, 0, 0, 0xD65F03C0           ; ret
    axp_ins  OP_MEM_STORE,    1, 4, AXP_W32, 4
else if defined WIN64                                       ; Microsoft x64: rcx, rdx
    axp_ins  OP_LOADI,        4, 0, 0, 0x11048D48           ; lea rax, [rcx+rdx]
    axp_ins  OP_MEM_STORE,    1, 4, AXP_W32, 0
    axp_ins  OP_LOADI,        4, 0, 0, 0xC3
    axp_ins  OP_MEM_STORE,    1, 4, AXP_W8, 4
else
    axp_ins  OP_LOADI,        4, 0, 0, 0x37048D48
    axp_ins  OP_MEM_STORE,    1, 4, AXP_W32, 0
    axp_ins  OP_LOADI,        4, 0, 0, 0xC3
    axp_ins  OP_MEM_STORE,    1, 4, AXP_W8, 4
end if
    ; mprotect(r1, PAGE, RX)
    axp_ins  OP_MOV,          10, 1, 0, 0
    axp_ins  OP_LOADI,        12, 0, 0, 5
    axp_ins  OP_SYSCALL,      5, 10, 3, AXP_SYS_MPROTECT
    axp_jump OP_JMP_IF_FALSE, 5, 0, 0, sealed
    axp_jump OP_JMP,          0, 0, 0, failed
sealed:
    axp_ins  OP_MOV,          6, 1, 0, 0                    ; function address
    axp_ins  OP_LOADI,        7, 0, 0, 40
    axp_ins  OP_LOADI,        8, 0, 0, 2
    axp_ins  OP_FFI_CALL,     6, 7, 2, AXP_FFI_RET_I64      ; r6 = 40 + 2
    axp_ins  OP_LOADI,        9, 0, 0, 42
    axp_ins  OP_CMP_EQ,       3, 6, 9, 0
    axp_jump OP_JMP_IF_FALSE, 3, 0, 0, failed
    axp_ins  OP_SYSCALL,      5, 10, 2, AXP_SYS_MUNMAP
    axp_ins  OP_LOADI,        20, 0, 0, 1
    axp_ins  OP_LOADK,        21, 0, 0, 0
    axp_ins  OP_LOADI,        22, 0, 0, ok_len
    axp_ins  OP_SYSCALL,      23, 20, 3, AXP_SYS_WRITE
    axp_ins  OP_HALT,         2, 0, 0, 0                    ; r2 = 0
failed:
    axp_ins  OP_LOADI,        2, 0, 0, 1
    axp_ins  OP_HALT,         2, 0, 0, 0

data_start:
ok_msg      db 'JIT code cache OK', 10
ok_len      = $ - ok_msg
data_end:
