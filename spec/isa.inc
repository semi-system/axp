; =============================================================================
; AXP ISA: 28 opcode, mỗi lệnh cố định 64 bit
;
;   byte 0   byte 1   byte 2   byte 3   byte 4..7
;   [ op ]   [ A  ]   [ B  ]   [ C  ]   [ imm32 ]
;
; R[x] = thanh ghi ảo (zval). M1 = đã cài ở Milestone 1.
; =============================================================================

OP_HALT             = 0     ; M1  trả R[A] & 0xFF cho host
OP_NOP              = 1     ; M1
OP_LOADI            = 2     ; M1  R[A] = int(sign_extend(imm32))
OP_LOADK            = 3     ; M1  R[A] = K[imm32]
OP_MOV              = 4     ; M1  R[A] = R[B]
OP_ADD_I64          = 5     ; M2  R[A] = R[B] + R[C]
OP_SUB_I64          = 6     ; M2
OP_MUL_I64          = 7     ; M2
OP_DIV_I64          = 8     ; M2
OP_ADD_F64          = 9     ; M2
OP_SUB_F64          = 10    ; M2
OP_MUL_F64          = 11    ; M2
OP_DIV_F64          = 12    ; M2
OP_CMP_EQ           = 13    ; M2  R[A] = bool(R[B] == R[C])
OP_CMP_LT           = 14    ; M2
OP_CMP_LE           = 15    ; M2
OP_JMP              = 16    ; M2  ip += imm32 (tính theo lệnh)
OP_JMP_IF_FALSE     = 17    ; M2  nếu !R[A] thì ip += imm32
OP_CALL             = 18    ; M2
OP_RET              = 19    ; M2
OP_ARENA_NEW        = 20    ; M3
OP_ARENA_ALLOC      = 21    ; M3
OP_ARENA_RESET      = 22    ; M3
OP_MEM_LOAD         = 23    ; M3
OP_MEM_STORE        = 24    ; M3
OP_FIBER_SWITCH     = 25    ; M3
OP_SYSCALL          = 26    ; M1  R[A] = AXP_SYS_<imm32>(R[B] .. R[B+C-1])
OP_FFI_CALL         = 27    ; M4

AXP_OP_COUNT        = 28
AXP_INS_SIZE        = 8

; Mã hóa một lệnh (dùng khi viết bytecode bằng tay)
macro axp_ins op, a, b, c, imm
{
    db op, a, b, c
    dd imm
}
