; =============================================================================
; AXP ISA: 28 opcode, mỗi lệnh cố định 64 bit
;
;   byte 0   byte 1   byte 2   byte 3   byte 4..7
;   [ op ]   [ A  ]   [ B  ]   [ C  ]   [ imm32 (có dấu) ]
;
; R[x] = thanh ghi ảo (zval) trong cửa sổ hiện tại.
; Đích nhảy = chỉ số lệnh hiện tại + imm32.
; =============================================================================

OP_HALT             = 0     ; dừng VM, trả R[A] & 0xFF
OP_NOP              = 1
OP_LOADI            = 2     ; R[A] = int(sign_extend(imm32))
OP_LOADK            = 3     ; R[A] = K[imm32]
OP_MOV              = 4     ; R[A] = R[B]
OP_ADD_I64          = 5     ; R[A] = R[B] + R[C]   (unboxed, tràn thì wrap)
OP_SUB_I64          = 6
OP_MUL_I64          = 7
OP_DIV_I64          = 8     ; chia 0 -> AXP_ERR_DIV0
OP_ADD_F64          = 9
OP_SUB_F64          = 10
OP_MUL_F64          = 11
OP_DIV_F64          = 12    ; theo IEEE 754
OP_CMP_EQ           = 13    ; R[A] = bool; có FLOAT thì so theo f64
OP_CMP_LT           = 14
OP_CMP_LE           = 15
OP_JMP              = 16
OP_JMP_IF_FALSE     = 17    ; nhảy nếu R[A] sai (null, 0, 0.0, chuỗi rỗng)
OP_CALL             = 18    ; gọi tại đích; R0 của callee = R[A] của caller,
                            ; tham số nằm ở R[A], R[A+1], ...
OP_RET              = 19    ; trả R[A]; caller nhận ở thanh ghi A của OP_CALL
OP_ARENA_NEW        = 20    ; R[A] = arena mới R[B] byte (null nếu thất bại)
OP_ARENA_ALLOC      = 21    ; R[A] = cấp R[C] byte trong arena R[B] (null nếu hết)
OP_ARENA_RESET      = 22    ; B=0: reset arena R[A]; B=1: hủy, R[A] = null
OP_MEM_LOAD         = 23    ; R[A] = mem[R[B] + imm]; C = độ rộng (dưới)
OP_MEM_STORE        = 24    ; mem[R[A] + imm] = R[B]; C = độ rộng
OP_FIBER_SWITCH     = 25    ; C = chế độ AXP_FIBER_* (dưới)
OP_SYSCALL          = 26    ; R[A] = AXP_SYS_<imm32>(R[B] .. R[B+C-1])
OP_FFI_CALL         = 27    ; R[A] = (hàm tại R[A])(R[B] .. R[B+C-1])
                            ; imm = AXP_FFI_RET_*

AXP_OP_COUNT        = 28
AXP_INS_SIZE        = 8

; Độ rộng của MEM_LOAD / MEM_STORE
AXP_W8              = 1     ; load: zero-extend, kiểu INT
AXP_W16             = 2
AXP_W32             = 4
AXP_W64             = 8
AXP_WF64            = 9     ; chỉ LOAD: 8 byte, kiểu FLOAT
AXP_WZVAL           = 16    ; cả zval

; Chế độ của OP_FIBER_SWITCH
AXP_FIBER_SPAWN     = 0     ; R[A] = fiber mới chạy từ đích; R0 của nó = R[B]
AXP_FIBER_SWAP      = 1     ; chuyển sang fiber R[B], gửi R[A]; khi quay lại
                            ; R[A] = giá trị bên kia gửi
AXP_FIBER_SELF      = 2     ; R[A] = fiber hiện tại
AXP_FIBER_FREE      = 3     ; hủy fiber R[B], R[B] = null

; Mã hóa một lệnh (dùng khi viết bytecode bằng tay)
macro axp_ins op, a, b, c, imm
{
    db op, a, b, c
    dd imm
}

; Lệnh có đích là nhãn (JMP, JMP_IF_FALSE, CALL, FIBER spawn)
macro axp_jump op, a, b, c, target
{
    local here
here:
    db op, a, b, c
    dd (target - here) / AXP_INS_SIZE
}
